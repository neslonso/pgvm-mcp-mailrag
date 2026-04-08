"""Shared fixtures for mcp_server tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Add app/mcp_server to sys.path so "from oauth_store import ..." works
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from auth import SharedSecretVerifier
from oauth_provider import OAuthProvider
from oauth_store import OAuthStore
from oauth_users import OAuthUsers


@pytest.fixture()
def store() -> OAuthStore:
    """Return a fresh OAuthStore instance."""
    return OAuthStore()


@pytest.fixture()
def sample_redirect_uri() -> str:
    """Return a sample redirect URI for auth code tests."""
    return "https://example.com/callback"


@pytest.fixture()
def oauth_users(tmp_path: Path) -> OAuthUsers:
    """Return an OAuthUsers instance pointing to a temp file."""
    return OAuthUsers(users_file=str(tmp_path / "oauth_users.json"))


@pytest.fixture()
def shared_secret_verifier(monkeypatch: pytest.MonkeyPatch) -> SharedSecretVerifier:
    """Return a SharedSecretVerifier with a known test secret."""
    monkeypatch.setenv("MCP_API_KEY", "test-secret")
    return SharedSecretVerifier()


@pytest.fixture()
def provider(
    store: OAuthStore,
    shared_secret_verifier: SharedSecretVerifier,
) -> OAuthProvider:
    """Return an OAuthProvider wired to test store and verifier."""
    return OAuthProvider(
        store=store,
        shared_secret_verifier=shared_secret_verifier,
        server_url="https://mcp.example.com",
    )
