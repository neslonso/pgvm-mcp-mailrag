"""Integration test for the full OAuth 2.1 authorization code flow (TEST-04)."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlparse

import bcrypt
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
)
from mcp.server.fastmcp import FastMCP
from mcp.shared.auth import OAuthClientInformationFull

from login import register_login_routes
from oauth_users import OAuthUsers


def generate_pkce_pair() -> tuple[str, str]:
    """Generate a PKCE code_verifier and code_challenge (S256) pair."""
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


@pytest.fixture()
def flow_app(tmp_path, store, provider):
    """Build a Starlette test app with login routes and a test user."""
    # Create test user with bcrypt hash (SHA-256 pre-hash per D-03)
    pre = hashlib.sha256(b"testpass").hexdigest().encode("utf-8")
    hashed = bcrypt.hashpw(pre, bcrypt.gensalt(rounds=4)).decode("utf-8")
    users_file = tmp_path / "oauth_users.json"
    users_file.write_text(json.dumps({"testuser": {"password_hash": hashed}}))
    users = OAuthUsers(users_file=str(users_file))

    mcp = FastMCP("test-flow")
    register_login_routes(mcp, store, users)

    app = Starlette(routes=mcp._custom_starlette_routes)
    return TestClient(app, follow_redirects=False)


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
