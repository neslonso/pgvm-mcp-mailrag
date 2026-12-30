"""Shared fixtures for mcp_server tests."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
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
def clients_file(tmp_path: Path) -> Path:
    """Return where a store keeps signed-in clients, in a directory not yet made."""
    return tmp_path / "state" / "oauth_clients.json"


@pytest.fixture()
def file_store(clients_file: Path) -> OAuthStore:
    """Return a fresh OAuthStore that keeps signed-in clients in clients_file."""
    return OAuthStore(clients_file=str(clients_file))


@pytest.fixture()
def at_day(monkeypatch: pytest.MonkeyPatch) -> Callable[..., date]:
    """Return a function that sets the store's clock to a day counted from day 0.

    The store reads the time through time.time(), for the dates it saves and
    for its TTLs alike.  Calling at_day(366) makes it 366 days after day 0,
    at noon UTC unless an hour is given, and returns that UTC date.
    """
    day_zero = datetime(2030, 1, 15, tzinfo=timezone.utc)

    def _at_day(day: int, hour: int = 12) -> date:
        moment = day_zero + timedelta(days=day, hours=hour)
        monkeypatch.setattr("oauth_store.time.time", moment.timestamp)
        return moment.date()

    return _at_day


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
