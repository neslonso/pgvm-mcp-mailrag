"""Unit tests for the login flow (LOGIN-01 through LOGIN-06)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import bcrypt
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from mcp.server.fastmcp import FastMCP
from mcp.shared.auth import OAuthClientInformationFull
from oauth_store import OAuthStore
from oauth_users import OAuthUsers


@pytest.fixture()
def login_app(tmp_path, store):
    """Build a Starlette app with login routes and a test user."""
    # Create test user with bcrypt hash (SHA-256 pre-hash per D-03)
    pre = hashlib.sha256(b"testpass").hexdigest().encode("utf-8")
    hashed = bcrypt.hashpw(pre, bcrypt.gensalt(rounds=4)).decode("utf-8")
    users_file = tmp_path / "oauth_users.json"
    users_file.write_text(json.dumps({"testuser": {"password_hash": hashed}}))
    users = OAuthUsers(users_file=str(users_file))

    # Register a test client. The provider gives every registered client
    # the scope "read" (PROV-03); the store alone does not, so set it here.
    client_info = OAuthClientInformationFull(
        client_id="placeholder",
        client_name="Test App",
        redirect_uris=["https://example.com/callback"],
        scope="read",
    )
    client = store.register_client(client_info)

    # Import here so test collection works even before login.py exists
    from login import register_login_routes

    # Create a minimal FastMCP to capture custom_route registrations
    mcp = FastMCP("test")
    register_login_routes(mcp, store, users)

    # Build a Starlette app from the captured routes for testing
    app = Starlette(routes=mcp._custom_starlette_routes)

    return {
        "client": TestClient(app, follow_redirects=False),
        "store": store,
        "registered_client": client,
    }


def _oauth_params(client):
    """Standard OAuth query params for test requests."""
    return {
        "client_id": client.client_id,
        "redirect_uri": "https://example.com/callback",
        "code_challenge": "test-challenge-value",
        "state": "test-state-123",
        "scope": "read",
        "redirect_uri_provided_explicitly": "true",
    }


def test_get_renders_form(login_app):
    """LOGIN-01: GET /login returns HTML form with username/password fields."""
    params = _oauth_params(login_app["registered_client"])
    resp = login_app["client"].get("/login", params=params)
    assert resp.status_code == 200
    body = resp.text
    assert 'name="username"' in body
    assert 'name="password"' in body


def test_get_shows_client_name_and_scopes(login_app):
    """LOGIN-02: GET /login shows client_name and scopes."""
    params = _oauth_params(login_app["registered_client"])
    resp = login_app["client"].get("/login", params=params)
    body = resp.text
    assert "Test App" in body
    assert "read" in body


def test_get_shows_error_message(login_app):
    """LOGIN-03: GET /login?error=invalid_credentials shows error banner."""
    params = _oauth_params(login_app["registered_client"])
    params["error"] = "invalid_credentials"
    resp = login_app["client"].get("/login", params=params)
    assert resp.status_code == 200
    assert "Invalid credentials" in resp.text


def test_post_success_redirects_with_code(login_app):
    """LOGIN-04: POST with valid credentials redirects with code and state."""
    params = _oauth_params(login_app["registered_client"])
    resp = login_app["client"].post(
        "/login",
        params=params,
        data={"username": "testuser", "password": "testpass"},
    )
    assert resp.status_code == 302
    location = resp.headers["location"]
    assert "code=" in location
    assert "state=test-state-123" in location


def test_post_failure_redirects_with_error(login_app):
    """LOGIN-05a: POST with invalid credentials redirects to /login with error."""
    params = _oauth_params(login_app["registered_client"])
    resp = login_app["client"].post(
        "/login",
        params=params,
        data={"username": "testuser", "password": "wrong"},
    )
    assert resp.status_code == 303
    location = resp.headers["location"]
    assert location.startswith("/login?")
    assert "error=invalid_credentials" in location


def test_post_failure_preserves_oauth_params(login_app):
    """LOGIN-05b: error redirect preserves all OAuth query params."""
    params = _oauth_params(login_app["registered_client"])
    resp = login_app["client"].post(
        "/login",
        params=params,
        data={"username": "testuser", "password": "wrong"},
    )
    location = resp.headers["location"]
    assert "client_id=" in location
    assert "state=test-state-123" in location
    assert "code_challenge=" in location
    assert "redirect_uri=" in location
    assert "scope=read" in location


def test_post_parses_redirect_uri_provided_explicitly(login_app):
    """Boolean string 'false' is parsed to Python False for auth code."""
    params = _oauth_params(login_app["registered_client"])
    params["redirect_uri_provided_explicitly"] = "false"
    resp = login_app["client"].post(
        "/login",
        params=params,
        data={"username": "testuser", "password": "testpass"},
    )
    assert resp.status_code == 302
    location = resp.headers["location"]
    parsed = urlparse(location)
    qs = parse_qs(parsed.query)
    code = qs["code"][0]
    # Look up the auth code in the store
    auth_code = login_app["store"].get_authorization_code(code)
    assert auth_code is not None
    assert auth_code.redirect_uri_provided_explicitly is False


class TestLoginRequestValidation:
    """/login checks its OAuth parameters as /authorize does (LOGIN-06).

    The parameters arrive in the query string and /login can be requested
    directly, so each test sends a request that /authorize would refuse.
    """

    CREDENTIALS = {"username": "testuser", "password": "testpass"}

    def _assert_rejected(self, login_app, resp, heading="Sign-in link not valid"):
        """A refused request gets the 400 page and creates no code."""
        assert resp.status_code == 400
        assert heading in resp.text
        assert "<form" not in resp.text
        assert "location" not in resp.headers
        assert login_app["store"]._auth_codes == {}

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_unregistered_client_is_refused(self, login_app, method):
        """A client_id that was never registered gets no form and no code.

        Its page says to delete the connector and create it again, because
        starting again would bring the same client ID back.
        """
        params = _oauth_params(login_app["registered_client"])
        params["client_id"] = "unknown-id-xyz"
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        self._assert_rejected(login_app, resp, heading="Connection no longer valid")
        assert "delete the connector" in resp.text
        assert "Sign-in link not valid" not in resp.text
        assert resp.headers["cache-control"] == "no-store"

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("client_id", ["", None])
    def test_request_without_client_id_is_refused(self, login_app, method, client_id):
        """A request that names no client gets the general 400 page."""
        params = _oauth_params(login_app["registered_client"])
        if client_id is None:
            del params["client_id"]
        else:
            params["client_id"] = client_id
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        self._assert_rejected(login_app, resp)
        assert "Connection no longer valid" not in resp.text

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("client_id", ["unknown-id-xyz", None])
    def test_refusal_page_repeats_nothing_from_the_request(
        self, login_app, method, client_id,
    ):
        """Neither 400 page shows a value taken from the query string."""
        params = _oauth_params(login_app["registered_client"])
        if client_id is not None:
            params["client_id"] = client_id
        params["scope"] = "marker-scope"
        params["state"] = "marker-state"
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        assert resp.status_code == 400
        for marker in ("unknown-id-xyz", "marker-scope", "marker-state"):
            assert marker not in resp.text

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "https://other.example.net/callback",
            "https://example.com/callback/extra",
            "https://example.com/callback?next=1",
            "https://example.com.other.example.net/callback",
            "http://example.com/callback",
            "not a url",
            "",
        ],
    )
    def test_redirect_uri_not_registered_is_refused(
        self, login_app, method, redirect_uri,
    ):
        """A redirect URI the client did not register gets no code."""
        params = _oauth_params(login_app["registered_client"])
        params["redirect_uri"] = redirect_uri
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        self._assert_rejected(login_app, resp)

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_missing_redirect_uri_is_refused(self, login_app, method):
        """authorize() always sends redirect_uri, so its absence is an error."""
        params = _oauth_params(login_app["registered_client"])
        del params["redirect_uri"]
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        self._assert_rejected(login_app, resp)

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("scope", ["admin", "read admin", "read  read", "READ"])
    def test_scope_not_registered_is_refused(self, login_app, method, scope):
        """A scope the client was not registered with gets no code."""
        params = _oauth_params(login_app["registered_client"])
        params["scope"] = scope
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        self._assert_rejected(login_app, resp)

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_missing_code_challenge_is_refused(self, login_app, method):
        """Without a PKCE challenge the code could never be exchanged."""
        params = _oauth_params(login_app["registered_client"])
        del params["code_challenge"]
        resp = login_app["client"].request(
            method, "/login", params=params, data=self.CREDENTIALS,
        )
        self._assert_rejected(login_app, resp)

    def test_invalid_request_is_refused_before_the_password_check(self, login_app):
        """A wrong password on an invalid request gets 400, not the retry redirect."""
        params = _oauth_params(login_app["registered_client"])
        params["redirect_uri"] = "https://other.example.net/callback"
        resp = login_app["client"].post(
            "/login",
            params=params,
            data={"username": "testuser", "password": "wrong"},
        )
        self._assert_rejected(login_app, resp)

    def test_code_keeps_the_validated_values(self, login_app):
        """The code carries the registered client, redirect URI and scopes."""
        registered = login_app["registered_client"]
        resp = login_app["client"].post(
            "/login", params=_oauth_params(registered), data=self.CREDENTIALS,
        )
        assert resp.status_code == 302
        location = urlparse(resp.headers["location"])
        assert f"{location.scheme}://{location.netloc}{location.path}" == (
            "https://example.com/callback"
        )
        auth_code = login_app["store"].get_authorization_code(
            parse_qs(location.query)["code"][0],
        )
        assert auth_code.client_id == registered.client_id
        assert str(auth_code.redirect_uri) == "https://example.com/callback"
        assert auth_code.scopes == ["read"]
        assert auth_code.code_challenge == "test-challenge-value"

    def test_request_without_scope_gets_a_code_with_no_scopes(self, login_app):
        """/authorize accepts a request without scope, and so does /login."""
        params = _oauth_params(login_app["registered_client"])
        del params["scope"]
        resp = login_app["client"].post(
            "/login", params=params, data=self.CREDENTIALS,
        )
        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        assert login_app["store"].get_authorization_code(code).scopes == []

    def test_redirect_uses_the_registered_spelling_of_the_uri(self, login_app):
        """An equivalent spelling is accepted; the redirect uses the registered one."""
        params = _oauth_params(login_app["registered_client"])
        params["redirect_uri"] = "HTTPS://EXAMPLE.COM:443/callback"
        resp = login_app["client"].post(
            "/login", params=params, data=self.CREDENTIALS,
        )
        assert resp.status_code == 302
        assert resp.headers["location"].startswith("https://example.com/callback?code=")

    def test_empty_scope_counts_as_no_scope(self, login_app):
        """An empty scope parameter gives a code with no scopes, like none at all."""
        params = _oauth_params(login_app["registered_client"])
        params["scope"] = ""
        resp = login_app["client"].post(
            "/login", params=params, data=self.CREDENTIALS,
        )
        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        assert login_app["store"].get_authorization_code(code).scopes == []

    @pytest.mark.parametrize("scope", ["read ", " read", "read\n"])
    def test_stray_whitespace_never_becomes_a_scope(self, login_app, scope):
        """A client registered with untidy scope text still gets clean scopes."""
        untidy = login_app["store"].register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                redirect_uris=["https://example.com/callback"],
                scope=scope,
            ),
        )
        params = _oauth_params(untidy)
        params["scope"] = scope
        resp = login_app["client"].post(
            "/login", params=params, data=self.CREDENTIALS,
        )
        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        assert login_app["store"].get_authorization_code(code).scopes == ["read"]

    def test_client_without_a_name_is_shown_by_its_id(self, login_app):
        """LOGIN-02 fallback: a registered client with no name shows its ID."""
        unnamed = login_app["store"].register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                redirect_uris=["https://example.com/callback"],
                scope="read",
            ),
        )
        resp = login_app["client"].get("/login", params=_oauth_params(unnamed))
        assert resp.status_code == 200
        assert f"{unnamed.client_id} is requesting access" in resp.text


class TestLoginSavesClient:
    """A client is kept across restarts from its first correct password (ADR-029).

    The store writes a client to its file when record_sign_in() is called,
    so each test looks at what a new store on the same file knows.
    """

    CREDENTIALS = {"username": "testuser", "password": "testpass"}

    @pytest.fixture()
    def store(self, file_store: OAuthStore) -> OAuthStore:
        """Give login_app a store that keeps signed-in clients in a file."""
        return file_store

    def _assert_not_saved(self, clients_file: Path) -> None:
        """Nothing was written: neither the file nor its directory exists."""
        assert not clients_file.exists()
        assert not clients_file.parent.exists()

    def test_correct_password_saves_the_client(
        self, login_app: dict, clients_file: Path,
    ) -> None:
        """After a successful login a new store knows the client as registered."""
        registered = login_app["registered_client"]

        resp = login_app["client"].post(
            "/login", params=_oauth_params(registered), data=self.CREDENTIALS,
        )

        assert resp.status_code == 302
        restarted = OAuthStore(clients_file=str(clients_file))
        assert restarted.get_client(registered.client_id) == registered

    def test_client_is_saved_before_its_code_is_exchanged(
        self, login_app: dict, clients_file: Path,
    ) -> None:
        """The login alone saves the client; the code stays in memory."""
        registered = login_app["registered_client"]

        resp = login_app["client"].post(
            "/login", params=_oauth_params(registered), data=self.CREDENTIALS,
        )

        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        assert login_app["store"].get_authorization_code(code) is not None
        assert code not in clients_file.read_text(encoding="utf-8")
        restarted = OAuthStore(clients_file=str(clients_file))
        assert restarted.get_authorization_code(code) is None

    def test_only_the_client_of_the_login_is_saved(
        self, login_app: dict, clients_file: Path,
    ) -> None:
        """Another registered client stays in memory when one signs in."""
        registered = login_app["registered_client"]
        other = login_app["store"].register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                redirect_uris=["https://example.com/callback"],
                scope="read",
            ),
        )

        login_app["client"].post(
            "/login", params=_oauth_params(registered), data=self.CREDENTIALS,
        )

        restarted = OAuthStore(clients_file=str(clients_file))
        assert restarted.get_client(registered.client_id) is not None
        assert restarted.get_client(other.client_id) is None

    @pytest.mark.parametrize(
        "credentials",
        [
            {"username": "testuser", "password": "wrong"},
            {"username": "nobody", "password": "testpass"},
            {"username": "testuser", "password": ""},
            {},
        ],
    )
    def test_wrong_password_does_not_save_the_client(
        self, login_app: dict, clients_file: Path, credentials: dict,
    ) -> None:
        """A login that fails writes nothing."""
        params = _oauth_params(login_app["registered_client"])

        resp = login_app["client"].post("/login", params=params, data=credentials)

        assert resp.status_code == 303
        self._assert_not_saved(clients_file)

    @pytest.mark.parametrize(
        "change",
        [
            {"client_id": "unknown-id-xyz"},
            {"redirect_uri": "https://other.example.net/callback"},
            {"code_challenge": ""},
            {"scope": "admin"},
        ],
    )
    def test_rejected_request_does_not_save_the_client(
        self, login_app: dict, clients_file: Path, change: dict,
    ) -> None:
        """A request /login refuses writes nothing, even with the right password."""
        params = {**_oauth_params(login_app["registered_client"]), **change}

        resp = login_app["client"].post(
            "/login", params=params, data=self.CREDENTIALS,
        )

        assert resp.status_code == 400
        self._assert_not_saved(clients_file)

    @pytest.mark.parametrize("extra", [{}, {"error": "invalid_credentials"}])
    def test_get_does_not_save_the_client(
        self, login_app: dict, clients_file: Path, extra: dict,
    ) -> None:
        """Showing the form writes nothing."""
        params = {**_oauth_params(login_app["registered_client"]), **extra}

        resp = login_app["client"].get("/login", params=params)

        assert resp.status_code == 200
        self._assert_not_saved(clients_file)

    def test_correct_password_after_a_wrong_one_saves_the_client(
        self, login_app: dict, clients_file: Path,
    ) -> None:
        """The retry that follows a failed login saves the client."""
        registered = login_app["registered_client"]
        failed = login_app["client"].post(
            "/login",
            params=_oauth_params(registered),
            data={"username": "testuser", "password": "wrong"},
        )
        self._assert_not_saved(clients_file)

        resp = login_app["client"].post(
            failed.headers["location"], data=self.CREDENTIALS,
        )

        assert resp.status_code == 302
        restarted = OAuthStore(clients_file=str(clients_file))
        assert restarted.get_client(registered.client_id) == registered

    def test_second_login_leaves_the_file_as_it_is(
        self, login_app: dict, clients_file: Path,
    ) -> None:
        """Signing in again through a saved client changes nothing on disk."""
        params = _oauth_params(login_app["registered_client"])
        login_app["client"].post("/login", params=params, data=self.CREDENTIALS)
        saved = clients_file.read_text(encoding="utf-8")

        resp = login_app["client"].post(
            "/login", params=params, data=self.CREDENTIALS,
        )

        assert resp.status_code == 302
        assert clients_file.read_text(encoding="utf-8") == saved

    def test_login_succeeds_when_the_file_cannot_be_written(
        self, login_app: dict, clients_file: Path,
    ) -> None:
        """A failed write does not cost the user the login."""
        clients_file.parent.write_text("not a directory")

        resp = login_app["client"].post(
            "/login",
            params=_oauth_params(login_app["registered_client"]),
            data=self.CREDENTIALS,
        )

        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        assert login_app["store"].get_authorization_code(code) is not None
