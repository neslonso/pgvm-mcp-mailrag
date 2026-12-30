"""Tests for the page shown at /authorize to a client the server does not know."""

from __future__ import annotations

import logging

import pytest
import uvicorn
from pydantic import AnyHttpUrl
from starlette.testclient import TestClient

from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)

from login import register_login_routes
from unknown_client import MailragFastMCP

SERVER_URL = "https://mcp.example.com"
REDIRECT_URI = "https://client.example.com/callback"
UNKNOWN_CLIENT_ID = "unknown-client-marker"

# What a browser sends when the user follows a link, and what programs send
BROWSER = {"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
PROGRAM = {"accept": "*/*"}

PAGE_HEADING = "Connection no longer valid"



def _make_server(store, provider, users) -> MailragFastMCP:
    """Build the server as main.py builds it."""
    mcp = MailragFastMCP(
        "test-unknown-client",
        client_store=store,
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
    register_login_routes(mcp, store, users)
    return mcp


def _authorize_params(client_id: str, **overrides) -> dict:
    """Return the query a client sends to /authorize; None drops a parameter."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": "challenge-marker",
        "code_challenge_method": "S256",
        "scope": "read",
        "state": "state-marker",
        "resource": "https://resource-marker.example.com/",
    }
    params.update(overrides)
    return {key: value for key, value in params.items() if value is not None}


def _assert_page(response) -> None:
    """The answer is the page: still 400, HTML, not stored, no redirect."""
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    assert "location" not in response.headers
    assert PAGE_HEADING in response.text
    assert "delete the connector" in response.text
    assert "<form" not in response.text


def _assert_sdk_error(response) -> None:
    """The answer is the SDK's own: 400 with a JSON error, not the page."""
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/json"
    assert response.json()["error"] in ("invalid_request", "unsupported_response_type")
    assert PAGE_HEADING not in response.text


@pytest.fixture()
def http_client(store, provider, oauth_users):
    """Yield a test client on the complete app, wired as main.py wires it."""
    mcp = _make_server(store, provider, oauth_users)
    with TestClient(
        mcp.streamable_http_app(),
        base_url=SERVER_URL,
        follow_redirects=False,
        raise_server_exceptions=False,
    ) as client:
        yield client


@pytest.fixture()
def registered(http_client) -> dict:
    """Register a client through /register and return the response."""
    response = http_client.post(
        "/register",
        json={
            "client_name": "Known Client",
            "redirect_uris": [REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


class TestUnknownClientPage:
    """A browser that brings an unknown client ID to /authorize gets the page."""

    def test_browser_gets_the_page(self, http_client):
        """The SDK's JSON is replaced by a page that says what to do."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=BROWSER,
        )
        _assert_page(response)

    def test_page_repeats_nothing_from_the_request(self, http_client):
        """No value of the query string appears in the page."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(
                UNKNOWN_CLIENT_ID,
                redirect_uri="https://redirect-marker.example.com/callback",
                scope="scope-marker",
            ),
            headers=BROWSER,
        )
        _assert_page(response)
        for marker in (
            UNKNOWN_CLIENT_ID,
            "redirect-marker",
            "scope-marker",
            "challenge-marker",
            "state-marker",
            "resource-marker",
        ):
            assert marker not in response.text

    def test_page_repeats_nothing_from_the_headers(self, http_client):
        """No header of the request changes a byte of the page."""
        params = _authorize_params(UNKNOWN_CLIENT_ID)
        plain = http_client.get("/authorize", params=params, headers=BROWSER)
        marked = http_client.get(
            "/authorize",
            params=params,
            headers={
                **BROWSER,
                "user-agent": "agent-marker",
                "referer": "https://referer-marker.example.com/",
                "cookie": "cookie-marker=1",
                "x-forwarded-for": "forwarded-marker",
            },
        )
        _assert_page(marked)
        assert marked.content == plain.content
        assert "marker" not in marked.text

    def test_client_id_is_not_logged(self, http_client, caplog):
        """The refusal is logged once, without the text the outsider chose."""
        with caplog.at_level(logging.WARNING, logger="unknown_client"):
            response = http_client.get(
                "/authorize",
                params=_authorize_params(UNKNOWN_CLIENT_ID),
                headers=BROWSER,
            )
        _assert_page(response)
        messages = [r.getMessage() for r in caplog.records if r.name == "unknown_client"]
        assert messages == ["Authorize request rejected invalid=client_id"]

    def test_page_has_its_own_title(self, http_client):
        """The browser tab does not say "Sign In" on a page that says not to."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=BROWSER,
        )
        assert f"<title>{PAGE_HEADING}</title>" in response.text

    def test_page_is_the_same_for_every_request(self, http_client):
        """Nothing in the request changes a byte of the page."""
        first = http_client.get(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=BROWSER,
        )
        second = http_client.get(
            "/authorize",
            params=_authorize_params(
                "another-unknown-client",
                redirect_uri="https://other-app.example.net/connector/oauth/abc",
                state="another-state",
            ),
            headers=BROWSER,
        )
        assert first.content == second.content

    @pytest.mark.parametrize(
        "overrides",
        [
            {"code_challenge": None},
            {"response_type": "token"},
            {"redirect_uri": "not a url"},
            {"scope": "admin"},
        ],
    )
    def test_page_only_replaces_an_answer_that_was_400(self, http_client, overrides):
        """Whatever else is wrong, the SDK answers an unknown client with 400."""
        params = _authorize_params(UNKNOWN_CLIENT_ID, **overrides)
        _assert_sdk_error(http_client.get("/authorize", params=params, headers=PROGRAM))
        _assert_page(http_client.get("/authorize", params=params, headers=BROWSER))

    def test_last_of_a_repeated_client_id_decides(self, http_client, registered):
        """The page reads a repeated client_id as the SDK's handler does."""
        known = _authorize_params(registered["client_id"])
        del known["client_id"]

        unknown_last = http_client.get(
            "/authorize",
            params=[
                ("client_id", registered["client_id"]),
                *known.items(),
                ("client_id", UNKNOWN_CLIENT_ID),
            ],
            headers=BROWSER,
        )
        _assert_page(unknown_last)

        known_last = http_client.get(
            "/authorize",
            params=[
                ("client_id", UNKNOWN_CLIENT_ID),
                *known.items(),
                ("client_id", registered["client_id"]),
            ],
            headers=BROWSER,
        )
        assert known_last.status_code == 302
        assert known_last.headers["location"].startswith(f"{SERVER_URL}/login?")

    def test_client_removed_from_the_store_gets_the_page(
        self, http_client, store, registered,
    ):
        """A client the store had and no longer has is unknown again."""
        params = _authorize_params(registered["client_id"])
        assert http_client.get("/authorize", params=params, headers=BROWSER).status_code == 302

        store.delete_client(registered["client_id"])

        _assert_page(http_client.get("/authorize", params=params, headers=BROWSER))


class TestRequestsLeftToTheSdk:
    """Every request but that one reaches the SDK and gets its answer."""

    @pytest.mark.parametrize(
        "headers",
        [PROGRAM, {"accept": "application/json"}, {"accept": "TEXT/HTML"}],
    )
    def test_program_gets_the_sdk_error(self, http_client, headers):
        """A request that does not ask for HTML keeps the JSON error."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=headers,
        )
        _assert_sdk_error(response)
        assert "not found" in response.json()["error_description"]

    def test_request_without_accept_gets_the_sdk_error(self, http_client):
        """A request with no Accept header at all keeps the JSON error."""
        # The test client adds "Accept: */*" to a request that sets none
        del http_client.headers["accept"]
        response = http_client.get(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
        )
        assert "accept" not in response.request.headers
        _assert_sdk_error(response)

    def test_head_gets_the_sdk_answer(self, http_client):
        """Only a GET is answered with the page; HEAD keeps the SDK's headers."""
        response = http_client.head(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=BROWSER,
        )
        assert response.status_code == 400
        assert response.headers["content-type"] == "application/json"

    def test_post_gets_the_sdk_error(self, http_client):
        """Only a GET is answered with the page, even if a POST has a query."""
        response = http_client.post(
            "/authorize",
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            data=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=BROWSER,
        )
        _assert_sdk_error(response)

    @pytest.mark.parametrize("client_id", [None, ""])
    def test_missing_client_id_gets_the_sdk_error(self, http_client, client_id):
        """A request that names no client is not a lost connection."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(client_id),
            headers=BROWSER,
        )
        _assert_sdk_error(response)

    def test_known_client_is_sent_to_the_login_form(self, http_client, registered):
        """A registered client goes on to /login as before."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(registered["client_id"]),
            headers=BROWSER,
        )
        assert response.status_code == 302
        assert response.headers["location"].startswith(f"{SERVER_URL}/login?")

    def test_known_client_with_wrong_redirect_uri_gets_the_sdk_error(
        self, http_client, registered,
    ):
        """The page is for an unknown client, not for every 400."""
        response = http_client.get(
            "/authorize",
            params=_authorize_params(
                registered["client_id"],
                redirect_uri="https://other.example.net/callback",
            ),
            headers=BROWSER,
        )
        _assert_sdk_error(response)

    @pytest.mark.parametrize(
        "path",
        [
            "/AUTHORIZE",
            "/Authorize",
            "/authorize/",
            "/authorize/more",
            "/token",
            "/register",
            "/revoke",
            "/mcp",
            "/.well-known/oauth-authorization-server",
            "/.well-known/oauth-protected-resource",
            "/",
        ],
    )
    def test_other_paths_never_get_the_page(self, http_client, path):
        """An unknown client_id in the query of another path changes nothing."""
        response = http_client.get(
            path,
            params=_authorize_params(UNKNOWN_CLIENT_ID),
            headers=BROWSER,
        )
        assert PAGE_HEADING not in response.text


class TestMailragFastMCP:
    """The page is in the app that the SDK runs, not only in the one tests build."""

    def test_run_serves_the_app_with_the_page(
        self, store, provider, oauth_users, monkeypatch,
    ):
        """mcp.run() hands uvicorn an app built by streamable_http_app()."""
        served = []

        async def _serve(server: uvicorn.Server) -> None:
            served.append(server.config.app)

        monkeypatch.setattr(uvicorn.Server, "serve", _serve)
        mcp = _make_server(store, provider, oauth_users)

        mcp.run(transport="streamable-http")

        assert len(served) == 1
        with TestClient(served[0], base_url=SERVER_URL) as client:
            response = client.get(
                "/authorize",
                params=_authorize_params(UNKNOWN_CLIENT_ID),
                headers=BROWSER,
            )
        _assert_page(response)
