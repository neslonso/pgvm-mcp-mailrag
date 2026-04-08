"""Unit tests for the login flow (LOGIN-01 through LOGIN-05)."""

from __future__ import annotations

import hashlib
import json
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

    # Register a test client
    client_info = OAuthClientInformationFull(
        client_id="placeholder",
        client_name="Test App",
        redirect_uris=["https://example.com/callback"],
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


def test_get_unknown_client_shows_client_id(login_app):
    """LOGIN-02 fallback: unknown client_id shown as-is."""
    params = _oauth_params(login_app["registered_client"])
    params["client_id"] = "unknown-id-xyz"
    resp = login_app["client"].get("/login", params=params)
    assert "unknown-id-xyz" in resp.text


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
