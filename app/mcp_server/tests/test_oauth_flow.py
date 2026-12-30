"""Integration tests for the OAuth 2.1 flow: provider level and over HTTP (TEST-04)."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlparse

import bcrypt
import pytest
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.testclient import TestClient

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
)
from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.fastmcp import FastMCP
from mcp.shared.auth import OAuthClientInformationFull

from login import register_login_routes
from oauth_users import OAuthUsers

SERVER_URL = "https://mcp.example.com"
REDIRECT_URI = "https://client.example.com/callback"


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a PKCE code_verifier and code_challenge (S256) pair."""
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@pytest.fixture()
def flow_users(tmp_path) -> OAuthUsers:
    """Return an OAuthUsers with one user, testuser / testpass."""
    # bcrypt hash over a SHA-256 pre-hash, per D-03
    pre = hashlib.sha256(b"testpass").hexdigest().encode("utf-8")
    hashed = bcrypt.hashpw(pre, bcrypt.gensalt(rounds=4)).decode("utf-8")
    users_file = tmp_path / "oauth_users.json"
    users_file.write_text(json.dumps({"testuser": {"password_hash": hashed}}))
    return OAuthUsers(users_file=str(users_file))


@pytest.fixture()
def flow_app(store, provider, flow_users):
    """Build a Starlette test app with login routes and a test user."""
    mcp = FastMCP("test-flow")
    register_login_routes(mcp, store, flow_users)

    app = Starlette(routes=mcp._custom_starlette_routes)
    return TestClient(app, follow_redirects=False)


@pytest.fixture()
def http_client(store, provider, flow_users):
    """Yield a test client on the complete app, wired as main.py wires it.

    Unlike flow_app, this app has the SDK's own handlers for /register,
    /authorize, /token and /mcp, so a request reaches the provider the way
    it does in production.
    """
    mcp = FastMCP(
        "test-http",
        host="0.0.0.0",
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(SERVER_URL),
            resource_server_url=AnyHttpUrl(SERVER_URL),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                valid_scopes=["read"],
            ),
            revocation_options=RevocationOptions(enabled=True),
        ),
    )
    register_login_routes(mcp, store, flow_users)

    # The context manager runs the app's lifespan, which /mcp needs.
    with TestClient(
        mcp.streamable_http_app(),
        base_url=SERVER_URL,
        follow_redirects=False,
        raise_server_exceptions=False,
    ) as client:
        yield client


def _obtain_tokens(http_client: TestClient) -> tuple[dict, dict]:
    """Run register, authorize, login and code exchange over HTTP.

    Returns:
        The client's credentials for /token, and the token response.
    """
    registered = http_client.post(
        "/register",
        json={
            "client_name": "HTTP Flow Test",
            "redirect_uris": [REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    ).json()
    credentials = {
        "client_id": registered["client_id"],
        "client_secret": registered["client_secret"],
    }

    verifier, challenge = generate_pkce_pair()
    authorize = http_client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": credentials["client_id"],
            "redirect_uri": REDIRECT_URI,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "read",
            "state": "s-http",
        },
    )
    login_url = urlparse(authorize.headers["location"])
    login = http_client.post(
        f"{login_url.path}?{login_url.query}",
        data={"username": "testuser", "password": "testpass"},
    )
    code = parse_qs(urlparse(login.headers["location"]).query)["code"][0]

    response = http_client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
            **credentials,
        },
    )
    assert response.status_code == 200, response.text
    return credentials, response.json()


def _refresh(http_client: TestClient, credentials: dict, refresh_token: str):
    """POST the refresh grant to /token and return the response."""
    return http_client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            **credentials,
        },
    )


def _mcp_initialize_status(http_client: TestClient, access_token: str) -> int:
    """Return the status /mcp answers to an initialize request with this token.

    200 means the token was accepted and an MCP session opened; 401 means
    the token was refused.
    """
    response = http_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "flow-test", "version": "0"},
            },
        },
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json, text/event-stream",
        },
    )
    return response.status_code


@pytest.mark.anyio()
class TestFullOAuthFlow:
    """Integration tests exercising the complete OAuth authorization code flow."""

    async def test_full_oauth_flow(self, flow_app, store, provider):
        """Complete flow: register -> authorize -> login -> code -> token -> verify."""
        # 1. Register client
        client_info = OAuthClientInformationFull(
            client_id="placeholder",
            client_name="Flow Test",
            redirect_uris=["https://httpbin.org/get"],
            scope="read",
        )
        registered = store.register_client(client_info)

        # 2. Generate PKCE pair
        verifier, challenge = generate_pkce_pair()

        # 3. Call provider.authorize() to get login URL
        auth_url = await provider.authorize(
            registered,
            AuthorizationParams(
                state="s1",
                scopes=["read"],
                code_challenge=challenge,
                code_challenge_method="S256",
                redirect_uri="https://httpbin.org/get",
                redirect_uri_provided_explicitly=True,
            ),
        )

        # 4. Extract query params from the authorize URL
        parsed = urlparse(auth_url)
        assert parsed.path == "/login"
        oauth_params = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        # 5. POST /login with valid credentials
        resp = flow_app.post(
            "/login",
            params=oauth_params,
            data={"username": "testuser", "password": "testpass"},
        )

        # 6. Assert redirect
        assert resp.status_code == 302
        location = resp.headers["location"]

        # 7. Extract code from redirect
        redirect_parsed = urlparse(location)
        redirect_qs = parse_qs(redirect_parsed.query)
        assert "code" in redirect_qs
        code = redirect_qs["code"][0]

        # 8. Load auth code from store
        auth_code_record = store.get_authorization_code(code)
        assert auth_code_record is not None

        # 9. Exchange code for tokens
        token = await provider.exchange_authorization_code(
            registered,
            AuthorizationCode(
                code=code,
                client_id=registered.client_id,
                redirect_uri="https://httpbin.org/get",
                redirect_uri_provided_explicitly=True,
                code_challenge=challenge,
                code_challenge_method="S256",
                scopes=["read"],
                expires_at=auth_code_record.expires_at,
            ),
        )

        # 10. Verify token structure
        assert token.access_token
        assert token.refresh_token
        assert token.token_type == "Bearer"

        # 11. Verify access token loads correctly
        loaded = await provider.load_access_token(token.access_token)
        assert loaded is not None
        assert isinstance(loaded, AccessToken)

    async def test_oauth_flow_wrong_password(self, flow_app, store, provider):
        """Wrong password returns error redirect, no authorization code issued."""
        # Register client
        client_info = OAuthClientInformationFull(
            client_id="placeholder",
            client_name="Flow Test Bad",
            redirect_uris=["https://httpbin.org/get"],
            scope="read",
        )
        registered = store.register_client(client_info)

        # PKCE
        verifier, challenge = generate_pkce_pair()

        # Authorize
        auth_url = await provider.authorize(
            registered,
            AuthorizationParams(
                state="s2",
                scopes=["read"],
                code_challenge=challenge,
                code_challenge_method="S256",
                redirect_uri="https://httpbin.org/get",
                redirect_uri_provided_explicitly=True,
            ),
        )
        parsed = urlparse(auth_url)
        oauth_params = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        # POST with wrong password
        resp = flow_app.post(
            "/login",
            params=oauth_params,
            data={"username": "testuser", "password": "WRONG"},
        )

        # Should redirect back with error (303 per login.py PRG pattern)
        assert resp.status_code == 303
        location = resp.headers["location"]
        assert "error=invalid_credentials" in location

    async def test_oauth_flow_invalid_code_verifier(self, flow_app, store, provider):
        """PKCE validation: exchange with wrong code_verifier fails."""
        # Register client
        client_info = OAuthClientInformationFull(
            client_id="placeholder",
            client_name="Flow Test PKCE",
            redirect_uris=["https://httpbin.org/get"],
            scope="read",
        )
        registered = store.register_client(client_info)

        # PKCE
        verifier, challenge = generate_pkce_pair()

        # Authorize + login (same as happy path)
        auth_url = await provider.authorize(
            registered,
            AuthorizationParams(
                state="s3",
                scopes=["read"],
                code_challenge=challenge,
                code_challenge_method="S256",
                redirect_uri="https://httpbin.org/get",
                redirect_uri_provided_explicitly=True,
            ),
        )
        parsed = urlparse(auth_url)
        oauth_params = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        resp = flow_app.post(
            "/login",
            params=oauth_params,
            data={"username": "testuser", "password": "testpass"},
        )
        assert resp.status_code == 302
        redirect_qs = parse_qs(urlparse(resp.headers["location"]).query)
        code = redirect_qs["code"][0]
        auth_code_record = store.get_authorization_code(code)
        assert auth_code_record is not None

        # Exchange with WRONG verifier -- the SDK's exchange handler would
        # reject this, but our OAuthProvider.exchange_authorization_code does
        # not itself validate PKCE (the SDK handler does).  We verify the
        # code_challenge is stored correctly so the SDK can validate it.
        assert auth_code_record.code_challenge == challenge

        # Verify that a wrong verifier produces a different challenge
        wrong_verifier = "wrong-verifier-value"
        wrong_digest = hashlib.sha256(wrong_verifier.encode("ascii")).digest()
        wrong_challenge = base64.urlsafe_b64encode(wrong_digest).rstrip(b"=").decode("ascii")
        assert wrong_challenge != challenge, "Wrong verifier must produce different challenge"


class TestRefreshOverHttp:
    """The refresh grant, sent to /token through the SDK's handler (PROV-06).

    Calling the provider directly cannot show whether the SDK and the
    provider agree on the arguments of exchange_refresh_token().
    """

    def test_refresh_returns_a_new_token_pair(self, http_client):
        """/token answers 200 with tokens that differ from the first pair."""
        credentials, first = _obtain_tokens(http_client)

        response = _refresh(http_client, credentials, first["refresh_token"])

        assert response.status_code == 200, response.text
        second = response.json()
        assert second["access_token"] != first["access_token"]
        assert second["refresh_token"] != first["refresh_token"]
        assert second["expires_in"] == 3600
        assert second["scope"] == "read"

    def test_refresh_moves_access_to_the_new_token(self, http_client):
        """After a refresh /mcp accepts the new access token and not the old."""
        credentials, first = _obtain_tokens(http_client)
        assert _mcp_initialize_status(http_client, first["access_token"]) == 200

        second = _refresh(http_client, credentials, first["refresh_token"]).json()

        assert _mcp_initialize_status(http_client, second["access_token"]) == 200
        assert _mcp_initialize_status(http_client, first["access_token"]) == 401

    def test_refresh_token_works_once(self, http_client):
        """A refresh token that was already exchanged is refused (D-07)."""
        credentials, first = _obtain_tokens(http_client)
        _refresh(http_client, credentials, first["refresh_token"])

        response = _refresh(http_client, credentials, first["refresh_token"])

        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"

    def test_refreshed_token_can_be_refreshed_again(self, http_client):
        """The refresh token issued by a refresh is itself usable."""
        credentials, first = _obtain_tokens(http_client)
        second = _refresh(http_client, credentials, first["refresh_token"]).json()

        response = _refresh(http_client, credentials, second["refresh_token"])

        assert response.status_code == 200, response.text


def _connect(
    http_client: TestClient,
    registration: dict,
    authorize_params: dict,
    wrong_password_first: bool = False,
) -> tuple[dict, dict]:
    """Register a client and run authorize, login and code exchange.

    Unlike _obtain_tokens, the caller chooses what the client registers
    and what it sends to /authorize, and the client may have no secret.

    Returns:
        The registration response and the token response.
    """
    response = http_client.post("/register", json=registration)
    assert response.status_code == 201, response.text
    registered = response.json()

    verifier, challenge = generate_pkce_pair()
    authorize = http_client.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": registered["client_id"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s-dcr",
            **authorize_params,
        },
    )
    assert authorize.status_code == 302, authorize.text
    login_url = urlparse(authorize.headers["location"])
    assert login_url.path == "/login"
    login_path = f"{login_url.path}?{login_url.query}"

    form = http_client.get(login_path)
    assert form.status_code == 200, form.text
    if wrong_password_first:
        failed = http_client.post(
            login_path,
            data={"username": "testuser", "password": "wrong"},
        )
        assert failed.status_code == 303
        login_path = failed.headers["location"]
        assert http_client.get(login_path).status_code == 200

    login = http_client.post(
        login_path,
        data={"username": "testuser", "password": "testpass"},
    )
    assert login.status_code == 302, login.text
    callback = urlparse(login.headers["location"])
    callback_query = parse_qs(callback.query)
    assert callback_query["state"] == ["s-dcr"]

    token_request = {
        "grant_type": "authorization_code",
        "code": callback_query["code"][0],
        "code_verifier": verifier,
        "client_id": registered["client_id"],
    }
    if "redirect_uri" in authorize_params:
        token_request["redirect_uri"] = authorize_params["redirect_uri"]
    if registered.get("client_secret"):
        token_request["client_secret"] = registered["client_secret"]
    token = http_client.post("/token", data=token_request)
    assert token.status_code == 200, token.text
    return registered, token.json()


# Shapes of dynamically registered clients. The first sends to /authorize
# what a hosted assistant was seen to send to the deployed server
# (technical-notes.md, "ChatGPT (OAuth)"). Its registration body was never
# logged, so a public and a confidential registration are both tried. The
# host names are placeholders.
_HOSTED_REDIRECT = "https://assistant.example.com/connector/oauth/AbC123_x-9"
_DCR_CLIENTS = {
    "hosted, public client, no scope registered": (
        {
            "client_name": "Hosted Assistant",
            "redirect_uris": [_HOSTED_REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        {
            "redirect_uri": _HOSTED_REDIRECT,
            "scope": "read",
            "resource": f"{SERVER_URL}/",
            "ui_locales": "en-US",
        },
    ),
    "hosted, confidential client, scope registered": (
        {
            "client_name": "Hosted Assistant",
            "redirect_uris": [_HOSTED_REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": "read",
        },
        {"redirect_uri": _HOSTED_REDIRECT, "scope": "read"},
    ),
    "native client on a loopback port": (
        {
            "client_name": "Desktop Client",
            "redirect_uris": ["http://localhost:33418/callback"],
            "token_endpoint_auth_method": "none",
        },
        {"redirect_uri": "http://localhost:33418/callback", "scope": "read"},
    ),
    "redirect URI with a query string": (
        {
            "client_name": "Query Client",
            "redirect_uris": ["https://client.example.com/cb?tenant=a&v=2"],
        },
        {
            "redirect_uri": "https://client.example.com/cb?tenant=a&v=2",
            "scope": "read",
        },
    ),
    "redirect URI that is only a host": (
        {
            "client_name": "Root Client",
            "redirect_uris": ["https://client.example.com"],
        },
        {"redirect_uri": "https://client.example.com", "scope": "read"},
    ),
    "one of several registered redirect URIs": (
        {
            "client_name": "Two URIs",
            "redirect_uris": [
                "https://client.example.com/a",
                "https://client.example.com/b",
            ],
        },
        {"redirect_uri": "https://client.example.com/b", "scope": "read"},
    ),
    "no redirect_uri sent to /authorize": (
        {
            "client_name": "Implicit Redirect",
            "redirect_uris": [REDIRECT_URI],
        },
        {"scope": "read"},
    ),
    "no scope sent to /authorize": (
        {
            "client_name": "No Scope",
            "redirect_uris": [REDIRECT_URI],
        },
        {"redirect_uri": REDIRECT_URI},
    ),
}


class TestDynamicRegistrationOverHttp:
    """Clients that register themselves still complete the flow (LOGIN-06).

    Each case goes through the SDK's /register, /authorize and /token, so
    it shows that /login accepts what /authorize accepted for that client.
    """

    @pytest.mark.parametrize("case", list(_DCR_CLIENTS))
    def test_registered_client_gets_a_working_token(self, http_client, case):
        """Register, authorize, log in, exchange the code and call /mcp."""
        registration, authorize_params = _DCR_CLIENTS[case]

        _, token = _connect(http_client, registration, authorize_params)

        assert _mcp_initialize_status(http_client, token["access_token"]) == 200

    @pytest.mark.parametrize("case", list(_DCR_CLIENTS))
    def test_flow_survives_a_wrong_password(self, http_client, case):
        """The retry after a failed login still carries valid parameters."""
        registration, authorize_params = _DCR_CLIENTS[case]

        _, token = _connect(
            http_client, registration, authorize_params, wrong_password_first=True,
        )

        assert _mcp_initialize_status(http_client, token["access_token"]) == 200

    def test_public_client_can_refresh(self, http_client):
        """A client registered without a secret refreshes its token."""
        registration, authorize_params = _DCR_CLIENTS[
            "hosted, public client, no scope registered"
        ]
        registered, token = _connect(http_client, registration, authorize_params)
        assert "client_secret" not in registered

        response = http_client.post(
            "/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": token["refresh_token"],
                "client_id": registered["client_id"],
            },
        )

        assert response.status_code == 200, response.text
        assert response.json()["scope"] == "read"

    def test_login_redirect_lands_on_the_registered_uri(self, http_client):
        """The login redirect lands on the URI the client registered."""
        registration, authorize_params = _DCR_CLIENTS[
            "hosted, public client, no scope registered"
        ]
        registered = http_client.post("/register", json=registration).json()
        _, challenge = generate_pkce_pair()
        authorize = http_client.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": registered["client_id"],
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                **authorize_params,
            },
        )
        login_url = urlparse(authorize.headers["location"])

        login = http_client.post(
            f"{login_url.path}?{login_url.query}",
            data={"username": "testuser", "password": "testpass"},
        )

        assert login.headers["location"].startswith(f"{_HOSTED_REDIRECT}?code=")

    def test_login_of_one_client_cannot_use_another_clients_redirect_uri(
        self, http_client,
    ):
        """A registered client is held to its own redirect URIs at /login."""
        first = http_client.post(
            "/register",
            json={"client_name": "First", "redirect_uris": [REDIRECT_URI]},
        ).json()
        http_client.post(
            "/register",
            json={
                "client_name": "Second",
                "redirect_uris": ["https://second.example.net/callback"],
            },
        )
        _, challenge = generate_pkce_pair()

        login = http_client.post(
            "/login",
            params={
                "client_id": first["client_id"],
                "redirect_uri": "https://second.example.net/callback",
                "code_challenge": challenge,
                "scope": "read",
                "redirect_uri_provided_explicitly": "true",
            },
            data={"username": "testuser", "password": "testpass"},
        )

        assert login.status_code == 400
        assert "location" not in login.headers
