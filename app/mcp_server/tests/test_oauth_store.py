"""Unit tests for OAuthStore: CRUD, TTL expiry and clients kept on disk."""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import stat
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from mcp.shared.auth import OAuthClientInformationFull
from oauth_store import CLIENT_IDLE_DAYS, OAuthStore


# ---------------------------------------------------------------------------
# STORE-01: Client CRUD
# ---------------------------------------------------------------------------


class TestClientStore:
    """Tests for client registration, retrieval, and deletion."""

    def test_register_client(self, store: OAuthStore) -> None:
        """register_client() returns OAuthClientInformationFull with generated IDs."""
        from mcp.shared.auth import OAuthClientInformationFull

        client = store.register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                client_secret="placeholder",
                client_id_issued_at=0,
                redirect_uris=["https://example.com/callback"],
            )
        )
        assert client.client_id != "placeholder"
        assert client.client_secret != "placeholder"
        assert client.client_id_issued_at > 0
        assert isinstance(client, OAuthClientInformationFull)

    def test_register_client_generates_unique_ids(self, store: OAuthStore) -> None:
        """Two register_client() calls produce different client_ids."""
        from mcp.shared.auth import OAuthClientInformationFull

        template = OAuthClientInformationFull(
            client_id="placeholder",
            client_secret="placeholder",
            client_id_issued_at=0,
            redirect_uris=["https://example.com/callback"],
        )
        c1 = store.register_client(template)
        c2 = store.register_client(template)
        assert c1.client_id != c2.client_id
        assert c1.client_secret != c2.client_secret

    def test_get_client(self, store: OAuthStore) -> None:
        """get_client(client_id) returns the registered client."""
        from mcp.shared.auth import OAuthClientInformationFull

        client = store.register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                client_secret="placeholder",
                client_id_issued_at=0,
                redirect_uris=["https://example.com/callback"],
            )
        )
        retrieved = store.get_client(client.client_id)
        assert retrieved is not None
        assert retrieved.client_id == client.client_id

    def test_get_client_not_found(self, store: OAuthStore) -> None:
        """get_client('nonexistent') returns None."""
        assert store.get_client("nonexistent") is None

    def test_delete_client(self, store: OAuthStore) -> None:
        """delete_client(client_id) removes it; subsequent get_client returns None."""
        from mcp.shared.auth import OAuthClientInformationFull

        client = store.register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                client_secret="placeholder",
                client_id_issued_at=0,
                redirect_uris=["https://example.com/callback"],
            )
        )
        store.delete_client(client.client_id)
        assert store.get_client(client.client_id) is None


# ---------------------------------------------------------------------------
# STORE-02: Authorization Code Store
# ---------------------------------------------------------------------------


class TestAuthorizationCodeStore:
    """Tests for authorization code creation, retrieval, expiry, and deletion."""

    def test_create_auth_code(
        self, store: OAuthStore, sample_redirect_uri: str
    ) -> None:
        """create_authorization_code() returns AuthorizationCode with generated code."""
        from mcp.server.auth.provider import AuthorizationCode

        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge123",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
            resource=None,
        )
        assert isinstance(auth_code, AuthorizationCode)
        assert len(auth_code.code) > 0
        assert auth_code.client_id == "test-client"

    def test_get_auth_code(
        self, store: OAuthStore, sample_redirect_uri: str
    ) -> None:
        """get_authorization_code(code) returns the stored AuthorizationCode."""
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge123",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
            resource=None,
        )
        retrieved = store.get_authorization_code(auth_code.code)
        assert retrieved is not None
        assert retrieved.code == auth_code.code

    def test_get_auth_code_not_found(self, store: OAuthStore) -> None:
        """get_authorization_code('nonexistent') returns None."""
        assert store.get_authorization_code("nonexistent") is None

    def test_auth_code_expired(
        self, store: OAuthStore, sample_redirect_uri: str
    ) -> None:
        """Auth code with TTL=0 is expired on next read (lazy expiry)."""
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge123",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
            resource=None,
            ttl_seconds=0,
        )
        # Code created at now+0 is already expired on next read
        assert store.get_authorization_code(auth_code.code) is None

    def test_delete_auth_code(
        self, store: OAuthStore, sample_redirect_uri: str
    ) -> None:
        """delete_authorization_code(code) removes it from store."""
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge123",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
            resource=None,
        )
        store.delete_authorization_code(auth_code.code)
        assert store.get_authorization_code(auth_code.code) is None


# ---------------------------------------------------------------------------
# STORE-03: Access Token Store
# ---------------------------------------------------------------------------


class TestAccessTokenStore:
    """Tests for access token creation, retrieval, expiry, and revocation."""

    def test_create_access_token(self, store: OAuthStore) -> None:
        """create_access_token() returns AccessToken with generated token and expires_at."""
        from mcp.server.auth.provider import AccessToken

        token = store.create_access_token(
            client_id="test-client",
            scopes=["read"],
        )
        assert isinstance(token, AccessToken)
        assert len(token.token) > 0
        assert token.client_id == "test-client"
        assert token.expires_at is not None
        # Default TTL is 3600 seconds
        assert token.expires_at >= int(time.time()) + 3500

    def test_get_access_token(self, store: OAuthStore) -> None:
        """get_access_token(token) returns stored AccessToken."""
        token = store.create_access_token(
            client_id="test-client",
            scopes=["read"],
        )
        retrieved = store.get_access_token(token.token)
        assert retrieved is not None
        assert retrieved.token == token.token

    def test_get_access_token_not_found(self, store: OAuthStore) -> None:
        """get_access_token('nonexistent') returns None."""
        assert store.get_access_token("nonexistent") is None

    def test_access_token_expired(self, store: OAuthStore) -> None:
        """Access token with TTL=0 is expired on next read (lazy expiry)."""
        token = store.create_access_token(
            client_id="test-client",
            scopes=["read"],
            ttl_seconds=0,
        )
        assert store.get_access_token(token.token) is None

    def test_revoke_access_token(self, store: OAuthStore) -> None:
        """revoke_access_token(token) removes it from store."""
        token = store.create_access_token(
            client_id="test-client",
            scopes=["read"],
        )
        store.revoke_access_token(token.token)
        assert store.get_access_token(token.token) is None


# ---------------------------------------------------------------------------
# STORE-04: Refresh Token Store
# ---------------------------------------------------------------------------


class TestRefreshTokenStore:
    """Tests for refresh token creation, retrieval, expiry, and revocation."""

    def test_create_refresh_token(self, store: OAuthStore) -> None:
        """create_refresh_token() returns RefreshToken with generated token and expires_at."""
        from mcp.server.auth.provider import RefreshToken

        token = store.create_refresh_token(
            client_id="test-client",
            scopes=["read"],
        )
        assert isinstance(token, RefreshToken)
        assert len(token.token) > 0
        assert token.client_id == "test-client"
        assert token.expires_at is not None
        # Default TTL is 86400 seconds (24h)
        assert token.expires_at >= int(time.time()) + 86300

    def test_get_refresh_token(self, store: OAuthStore) -> None:
        """get_refresh_token(token) returns stored RefreshToken."""
        token = store.create_refresh_token(
            client_id="test-client",
            scopes=["read"],
        )
        retrieved = store.get_refresh_token(token.token)
        assert retrieved is not None
        assert retrieved.token == token.token

    def test_get_refresh_token_not_found(self, store: OAuthStore) -> None:
        """get_refresh_token('nonexistent') returns None."""
        assert store.get_refresh_token("nonexistent") is None

    def test_refresh_token_expired(self, store: OAuthStore) -> None:
        """Refresh token with TTL=0 is expired on next read (lazy expiry)."""
        token = store.create_refresh_token(
            client_id="test-client",
            scopes=["read"],
            ttl_seconds=0,
        )
        assert store.get_refresh_token(token.token) is None

    def test_revoke_refresh_token(self, store: OAuthStore) -> None:
        """revoke_refresh_token(token) removes it from store."""
        token = store.create_refresh_token(
            client_id="test-client",
            scopes=["read"],
        )
        store.revoke_refresh_token(token.token)
        assert store.get_refresh_token(token.token) is None


# ---------------------------------------------------------------------------
# STORE-05: Token Generation (cryptographic randomness)
# ---------------------------------------------------------------------------


class TestTokenGeneration:
    """Tests for cryptographically random, URL-safe token generation."""

    URLSAFE_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

    def test_access_token_is_urlsafe(self, store: OAuthStore) -> None:
        """Generated access token matches URL-safe pattern."""
        token = store.create_access_token(
            client_id="test-client", scopes=["read"]
        )
        assert self.URLSAFE_PATTERN.match(token.token)

    def test_refresh_token_is_urlsafe(self, store: OAuthStore) -> None:
        """Generated refresh token matches URL-safe pattern."""
        token = store.create_refresh_token(
            client_id="test-client", scopes=["read"]
        )
        assert self.URLSAFE_PATTERN.match(token.token)

    def test_auth_code_is_urlsafe(
        self, store: OAuthStore, sample_redirect_uri: str
    ) -> None:
        """Generated auth code matches URL-safe pattern."""
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge123",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        assert self.URLSAFE_PATTERN.match(auth_code.code)

    def test_client_secret_is_urlsafe(self, store: OAuthStore) -> None:
        """Generated client_secret matches URL-safe pattern."""
        from mcp.shared.auth import OAuthClientInformationFull

        client = store.register_client(
            OAuthClientInformationFull(
                client_id="placeholder",
                client_secret="placeholder",
                client_id_issued_at=0,
                redirect_uris=["https://example.com/callback"],
            )
        )
        assert self.URLSAFE_PATTERN.match(client.client_secret)

    def test_tokens_are_unique(self, store: OAuthStore) -> None:
        """100 generated access tokens are all distinct."""
        tokens = set()
        for _ in range(100):
            token = store.create_access_token(
                client_id="test-client", scopes=["read"]
            )
            tokens.add(token.token)
        assert len(tokens) == 100


# ---------------------------------------------------------------------------
# ADR-029: clients kept across restarts
# ---------------------------------------------------------------------------

# A modification time, in nanoseconds, that only a rewrite of the file changes
_MARK_NS = 1_000_000_000 * 10**9


def _make_client(**overrides: object) -> OAuthClientInformationFull:
    """Build a client as the SDK's /register handler hands it to the provider."""
    fields: dict[str, object] = {
        "client_id": "client-a",
        "client_secret": "secret-of-client-a",
        "client_id_issued_at": 1_900_000_000,
        "client_name": "Assistant",
        "redirect_uris": ["https://client.example.com/callback"],
        "token_endpoint_auth_method": "client_secret_post",
        "scope": "read",
    }
    fields.update(overrides)
    return OAuthClientInformationFull(**fields)


def _sign_in(store: OAuthStore, **overrides: object) -> OAuthClientInformationFull:
    """Save a client in the store and sign in through it."""
    client = _make_client(**overrides)
    store.save_client(client)
    store.record_sign_in(client.client_id)
    return client


def _reopen(clients_file: Path) -> OAuthStore:
    """Return a new store on the same file, as after a restart."""
    return OAuthStore(clients_file=str(clients_file))


def _entries(clients_file: Path) -> dict[str, dict]:
    """Return the entries of the clients file, keyed by client_id."""
    content = json.loads(clients_file.read_text(encoding="utf-8"))
    assert list(content) == ["clients"]
    return {entry["client"]["client_id"]: entry for entry in content["clients"]}


def _put_file(clients_file: Path, content: str | bytes) -> None:
    """Create the clients file with this content before a store reads it."""
    clients_file.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    clients_file.write_bytes(content)


def _mark(clients_file: Path) -> None:
    """Give the file a modification time that only a rewrite would change."""
    os.utime(clients_file, ns=(_MARK_NS, _MARK_NS))


def _rewritten(clients_file: Path) -> bool:
    """Tell whether the file was written again since _mark()."""
    return clients_file.stat().st_mtime_ns != _MARK_NS


_CLIENT_SHAPES: dict[str, dict[str, object]] = {
    "confidential client": {},
    "public client without a secret": {
        "client_secret": None,
        "token_endpoint_auth_method": "none",
    },
    "several redirect URIs": {
        "redirect_uris": [
            "https://client.example.com/a",
            "https://client.example.com/b",
            "http://localhost:33418/callback",
        ],
    },
    "no scope and no name": {"scope": None, "client_name": None},
    "redirect URI with a query string": {
        "redirect_uris": ["https://client.example.com/cb?tenant=a&v=2"],
    },
    "redirect URI that is only a host": {
        "redirect_uris": ["https://client.example.com"],
    },
    "redirect URI with an application scheme": {
        "redirect_uris": ["com.example.app:/oauth/callback"],
    },
    "name outside ASCII": {"client_name": "Asistente ñ 日本語"},
    "every optional field": {
        "client_secret_expires_at": 2_000_000_000,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_uri": "https://client.example.com/",
        "logo_uri": "https://client.example.com/logo.png",
        "contacts": ["admin@example.com"],
        "tos_uri": "https://client.example.com/tos",
        "policy_uri": "https://client.example.com/policy",
        "jwks_uri": "https://client.example.com/jwks.json",
        "jwks": {"keys": [{"kty": "RSA", "n": "abc", "e": "AQAB"}]},
        "software_id": "assistant",
        "software_version": "1.2.3",
    },
}


class TestSavedClients:
    """A client is written to disk from its first sign-in, not before (ADR-029)."""

    def test_register_client_writes_no_file(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A client the store registers stays in memory."""
        client = file_store.register_client(_make_client())

        assert file_store.get_client(client.client_id) is not None
        assert not clients_file.parent.exists()

    def test_save_client_writes_no_file(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A client the SDK registered stays in memory, however many there are."""
        for number in range(20):
            file_store.save_client(_make_client(client_id=f"client-{number}"))

        assert file_store.get_client("client-19") is not None
        assert not clients_file.parent.exists()

    def test_using_a_client_that_never_signed_in_writes_no_file(
        self, file_store: OAuthStore, clients_file: Path, sample_redirect_uri: str,
    ) -> None:
        """Codes, tokens and deletion of an unsaved client leave the disk alone."""
        client = _make_client()
        file_store.save_client(client)

        file_store.create_authorization_code(
            client_id=client.client_id,
            code_challenge="challenge123",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        file_store.create_access_token(client_id=client.client_id, scopes=["read"])
        file_store.create_refresh_token(client_id=client.client_id, scopes=["read"])
        file_store.get_client(client.client_id)
        file_store.delete_client(client.client_id)

        assert not clients_file.parent.exists()

    def test_sign_in_writes_the_client(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """The first sign-in puts the client, and only it, in the file."""
        file_store.save_client(_make_client(client_id="client-b"))

        client = _sign_in(file_store)

        entries = _entries(clients_file)
        assert list(entries) == ["client-a"]
        assert set(entries["client-a"]) == {"client", "signed_in", "last_token"}
        assert entries["client-a"]["client"]["client_secret"] == client.client_secret

    def test_sign_in_through_a_store_registered_client_writes_it(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A client with IDs generated by the store is saved the same way."""
        client = file_store.register_client(_make_client())

        file_store.record_sign_in(client.client_id)

        assert _reopen(clients_file).get_client(client.client_id) == client

    @pytest.mark.parametrize("shape", list(_CLIENT_SHAPES))
    def test_saved_client_is_the_same_in_a_new_store(
        self, file_store: OAuthStore, clients_file: Path, shape: str,
    ) -> None:
        """A new store on the same file returns a client equal to the saved one."""
        client = _sign_in(file_store, **_CLIENT_SHAPES[shape])

        loaded = _reopen(clients_file).get_client(client.client_id)

        assert loaded == client
        assert loaded.client_secret == client.client_secret
        for redirect_uri in client.redirect_uris:
            assert loaded.validate_redirect_uri(redirect_uri) == redirect_uri

    def test_client_that_never_signed_in_is_not_in_a_new_store(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Only the client someone signed in through survives a restart."""
        file_store.save_client(_make_client(client_id="client-b"))
        _sign_in(file_store)

        reopened = _reopen(clients_file)

        assert reopened.get_client("client-a") is not None
        assert reopened.get_client("client-b") is None

    def test_sign_in_through_an_unknown_client_is_a_no_op(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A sign-in for a client_id the store does not know saves nothing."""
        file_store.record_sign_in("unknown-id")

        assert file_store.get_client("unknown-id") is None
        assert not clients_file.parent.exists()

    def test_sign_in_through_an_unknown_client_leaves_the_file_alone(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """An unknown client_id does not rewrite a file that already exists."""
        _sign_in(file_store)
        _mark(clients_file)

        file_store.record_sign_in("unknown-id")

        assert not _rewritten(clients_file)
        assert list(_entries(clients_file)) == ["client-a"]

    def test_second_sign_in_is_a_no_op(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Signing in again through a saved client does not rewrite the file."""
        _sign_in(file_store)
        before = clients_file.read_text(encoding="utf-8")
        _mark(clients_file)

        file_store.record_sign_in("client-a")

        assert not _rewritten(clients_file)
        assert clients_file.read_text(encoding="utf-8") == before

    def test_every_signed_in_client_is_saved(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Each sign-in adds its client and keeps the ones already saved."""
        clients = [
            _sign_in(file_store, client_id=f"client-{number}", client_secret=None)
            for number in range(5)
        ]

        reopened = _reopen(clients_file)

        assert len(_entries(clients_file)) == 5
        for client in clients:
            assert reopened.get_client(client.client_id) == client

    def test_saved_client_survives_two_restarts(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A file written by a store that loaded it still holds the client."""
        client = _sign_in(file_store)
        second = _reopen(clients_file)
        _sign_in(second, client_id="client-b")

        third = _reopen(clients_file)

        assert third.get_client("client-a") == client
        assert third.get_client("client-b") is not None

    def test_sign_in_after_a_restart_does_not_save_the_client_twice(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A loaded client counts as saved: its next sign-in changes nothing."""
        _sign_in(file_store)
        reopened = _reopen(clients_file)
        _mark(clients_file)

        reopened.record_sign_in("client-a")

        assert not _rewritten(clients_file)
        assert list(_entries(clients_file)) == ["client-a"]

    def test_delete_client_removes_it_from_the_file(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A deleted client is gone from the file and from a new store."""
        _sign_in(file_store)
        _sign_in(file_store, client_id="client-b")

        file_store.delete_client("client-a")

        assert list(_entries(clients_file)) == ["client-b"]
        reopened = _reopen(clients_file)
        assert reopened.get_client("client-a") is None
        assert reopened.get_client("client-b") is not None

    def test_delete_of_an_unsaved_client_leaves_the_file_alone(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Deleting a client that is not in the file does not rewrite it."""
        _sign_in(file_store)
        file_store.save_client(_make_client(client_id="client-b"))
        _mark(clients_file)

        file_store.delete_client("client-b")
        file_store.delete_client("unknown-id")

        assert not _rewritten(clients_file)


class TestSavedClientDates:
    """The file keeps the day of the sign-in and of the last token (ADR-029)."""

    def test_sign_in_records_its_date_and_no_token(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A client just saved has signed_in set and last_token null."""
        day_zero = at_day(0)

        _sign_in(file_store)

        entry = _entries(clients_file)["client-a"]
        assert entry["signed_in"] == day_zero.isoformat()
        assert entry["last_token"] is None

    def test_access_token_records_its_date(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """Issuing an access token sets last_token and keeps signed_in."""
        day_zero = at_day(0)
        _sign_in(file_store)
        day_three = at_day(3)

        file_store.create_access_token(client_id="client-a", scopes=["read"])

        entry = _entries(clients_file)["client-a"]
        assert entry["signed_in"] == day_zero.isoformat()
        assert entry["last_token"] == day_three.isoformat()

    def test_token_on_the_day_of_the_sign_in_is_recorded(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """The token that follows the sign-in is written the same day."""
        day_zero = at_day(0)
        _sign_in(file_store)

        file_store.create_access_token(client_id="client-a", scopes=["read"])

        assert _entries(clients_file)["client-a"]["last_token"] == day_zero.isoformat()

    def test_more_tokens_on_the_same_day_do_not_rewrite_the_file(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """After the first token of a day the file is left alone until the next."""
        at_day(0)
        _sign_in(file_store)
        at_day(3, hour=0)
        file_store.create_access_token(client_id="client-a", scopes=["read"])
        _mark(clients_file)

        for hour in (0, 8, 16, 23):
            at_day(3, hour=hour)
            file_store.create_access_token(client_id="client-a", scopes=["read"])

        assert not _rewritten(clients_file)

    def test_token_on_the_next_day_updates_the_date(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """The first token after midnight UTC rewrites the file with the new day."""
        at_day(0)
        _sign_in(file_store)
        at_day(3, hour=23)
        file_store.create_access_token(client_id="client-a", scopes=["read"])
        _mark(clients_file)
        day_four = at_day(4, hour=0)

        file_store.create_access_token(client_id="client-a", scopes=["read"])

        assert _rewritten(clients_file)
        assert _entries(clients_file)["client-a"]["last_token"] == day_four.isoformat()

    def test_clock_set_back_does_not_move_the_token_date_back(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A token issued under an earlier date leaves the later one in place."""
        at_day(0)
        _sign_in(file_store)
        latest = at_day(500)
        file_store.create_access_token(client_id="client-a", scopes=["read"])
        _mark(clients_file)

        at_day(3)
        file_store.create_access_token(client_id="client-a", scopes=["read"])

        assert _entries(clients_file)["client-a"]["last_token"] == latest.isoformat()
        assert not _rewritten(clients_file)
        at_day(600)
        assert file_store.get_client("client-a") is not None

    def test_dates_are_utc_whatever_the_time_zone(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The saved dates are UTC days, also where local time is another day."""
        monkeypatch.setenv("TZ", "XXX-14")  # fourteen hours ahead of UTC
        time.tzset()
        try:
            today = at_day(0)
            _sign_in(file_store)
            saved = _entries(clients_file)["client-a"]["signed_in"]
        finally:
            monkeypatch.delenv("TZ")
            time.tzset()

        assert saved == today.isoformat()

    def test_second_sign_in_keeps_the_first_date(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """signed_in is the day the client was saved, not the latest sign-in."""
        day_zero = at_day(0)
        _sign_in(file_store)
        at_day(40)

        file_store.record_sign_in("client-a")

        assert _entries(clients_file)["client-a"]["signed_in"] == day_zero.isoformat()

    def test_dates_survive_a_restart(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A new store knows both dates: a same-day token does not rewrite them."""
        day_zero = at_day(0)
        _sign_in(file_store)
        day_three = at_day(3)
        file_store.create_access_token(client_id="client-a", scopes=["read"])
        reopened = _reopen(clients_file)
        _mark(clients_file)

        reopened.create_access_token(client_id="client-a", scopes=["read"])

        assert not _rewritten(clients_file)
        entry = _entries(clients_file)["client-a"]
        assert entry["signed_in"] == day_zero.isoformat()
        assert entry["last_token"] == day_three.isoformat()

    def test_token_after_a_restart_updates_the_date(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A token issued by a new store moves last_token and keeps signed_in."""
        day_zero = at_day(0)
        _sign_in(file_store)
        reopened = _reopen(clients_file)
        day_nine = at_day(9)

        reopened.create_access_token(client_id="client-a", scopes=["read"])

        entry = _entries(clients_file)["client-a"]
        assert entry["signed_in"] == day_zero.isoformat()
        assert entry["last_token"] == day_nine.isoformat()

    def test_token_dates_are_kept_per_client(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A token for one client does not touch the date of another."""
        at_day(0)
        _sign_in(file_store)
        _sign_in(file_store, client_id="client-b")
        day_two = at_day(2)

        file_store.create_access_token(client_id="client-b", scopes=["read"])

        entries = _entries(clients_file)
        assert entries["client-a"]["last_token"] is None
        assert entries["client-b"]["last_token"] == day_two.isoformat()

    def test_token_for_a_client_that_is_not_saved_adds_no_entry(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """Tokens for unsaved or unknown clients leave the file as it was."""
        at_day(0)
        _sign_in(file_store)
        file_store.save_client(_make_client(client_id="client-b"))
        _mark(clients_file)
        at_day(1)

        file_store.create_access_token(client_id="client-b", scopes=["read"])
        file_store.create_access_token(client_id="unknown-id", scopes=["read"])

        assert not _rewritten(clients_file)
        assert list(_entries(clients_file)) == ["client-a"]


class TestIdleClients:
    """A saved client is dropped after 365 days without a token (ADR-029)."""

    def test_idle_limit_is_365_days(self) -> None:
        """The limit the owner set on 2026-12-30."""
        assert CLIENT_IDLE_DAYS == 365

    def test_client_is_still_known_on_day_365(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """Exactly 365 days after its sign-in the client is kept."""
        at_day(0)
        client = _sign_in(file_store)
        at_day(365)

        assert file_store.get_client("client-a") == client
        assert list(_entries(clients_file)) == ["client-a"]
        assert _reopen(clients_file).get_client("client-a") == client

    def test_client_is_dropped_after_day_365(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """On day 366 the client is gone from memory and from the file."""
        at_day(0)
        _sign_in(file_store)
        at_day(366)

        assert file_store.get_client("client-a") is None
        assert _entries(clients_file) == {}
        assert _reopen(clients_file).get_client("client-a") is None

    def test_idle_client_is_dropped_at_load(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A store that starts after the limit rewrites the file without it."""
        at_day(0)
        _sign_in(file_store)
        at_day(366)

        reopened = _reopen(clients_file)

        assert _entries(clients_file) == {}
        assert reopened.get_client("client-a") is None

    def test_token_within_the_year_keeps_the_client(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """The 365 days count from the last token, not from the sign-in."""
        at_day(0)
        client = _sign_in(file_store)
        at_day(200)
        file_store.create_access_token(client_id="client-a", scopes=["read"])

        at_day(565)
        assert file_store.get_client("client-a") == client
        assert _reopen(clients_file).get_client("client-a") == client

        at_day(566)
        assert file_store.get_client("client-a") is None
        assert _entries(clients_file) == {}

    def test_client_without_a_token_is_dropped_by_its_sign_in_date(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """With last_token null the sign-in date decides, also at load."""
        at_day(0)
        _sign_in(file_store)
        assert _entries(clients_file)["client-a"]["last_token"] is None

        at_day(365)
        assert _reopen(clients_file).get_client("client-a") is not None
        at_day(366)
        assert _reopen(clients_file).get_client("client-a") is None

    def test_only_the_idle_client_is_dropped(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """Clients used within the year stay when an idle one is dropped."""
        at_day(0)
        _sign_in(file_store)
        at_day(100)
        recent = _sign_in(file_store, client_id="client-b")
        at_day(366)

        assert file_store.get_client("client-a") is None
        assert file_store.get_client("client-b") == recent
        assert list(_entries(clients_file)) == ["client-b"]

    def test_idle_client_is_dropped_when_another_is_written(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """A write for one client leaves out the ones that became idle."""
        at_day(0)
        _sign_in(file_store)
        at_day(366)

        _sign_in(file_store, client_id="client-b")

        assert list(_entries(clients_file)) == ["client-b"]
        assert file_store.get_client("client-a") is None

    def test_dropped_client_cannot_be_saved_again(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """After the drop the client_id is unknown, so a sign-in saves nothing."""
        at_day(0)
        _sign_in(file_store)
        at_day(366)
        assert file_store.get_client("client-a") is None

        file_store.record_sign_in("client-a")

        assert _entries(clients_file) == {}

    def test_client_that_never_signed_in_is_not_dropped(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """The limit is for saved clients; an unsaved one lives while the server does."""
        at_day(0)
        file_store.save_client(_make_client())
        at_day(366)

        assert file_store.get_client("client-a") is not None
        assert not clients_file.parent.exists()


_EMPTY_FILES: dict[str, str | bytes] = {
    "empty": "",
    "only whitespace": " \n",
    "only a byte order mark": b"\xef\xbb\xbf",
}
_BAD_FILES: dict[str, str | bytes] = {
    "truncated JSON": '{"clients": [{"client": {"client_id": "client-a"',
    "not JSON": "client-a\n",
    "bytes that are not UTF-8": b"\xff\xfe\x00{",
    "a list": "[]",
    "a string": '"clients"',
    "a number": "42",
    "null": "null",
    "an object without clients": "{}",
    "clients as an object": '{"clients": {}}',
    "clients as null": '{"clients": null}',
    "clients as a string": '{"clients": "client-a"}',
    "nested too deep": "[" * 100_000,
}


# Day 0 of the at_day fixture, and a client that would load with that date
_DAY_ZERO = "2030-01-15"
_LOADABLE_CLIENT: dict[str, object] = {
    "client_id": "client-bad",
    "redirect_uris": ["https://client.example.com/callback"],
}
_BAD_ENTRIES: dict[str, object] = {
    "a number": 42,
    "null": None,
    "a string": "client-bad",
    "a list": [],
    "an empty object": {},
    "no client": {"signed_in": _DAY_ZERO},
    "no sign-in date": {"client": _LOADABLE_CLIENT},
    "a sign-in date that is null": {"client": _LOADABLE_CLIENT, "signed_in": None},
    "a sign-in date that is no date": {
        "client": _LOADABLE_CLIENT,
        "signed_in": "soon",
    },
    "a token date that is no date": {
        "client": _LOADABLE_CLIENT,
        "signed_in": _DAY_ZERO,
        "last_token": "soon",
    },
    "a client that is a string": {"client": "client-bad", "signed_in": _DAY_ZERO},
    "a client without redirect URIs": {
        "client": {"client_id": "client-bad"},
        "signed_in": _DAY_ZERO,
    },
    "a client with an empty list of redirect URIs": {
        "client": {**_LOADABLE_CLIENT, "redirect_uris": []},
        "signed_in": _DAY_ZERO,
    },
    "a client with a redirect URI that is no URL": {
        "client": {**_LOADABLE_CLIENT, "redirect_uris": ["not a url"]},
        "signed_in": _DAY_ZERO,
    },
    "a client_id that is a number": {
        "client": {**_LOADABLE_CLIENT, "client_id": 7},
        "signed_in": _DAY_ZERO,
    },
}


class TestClientsFileTolerance:
    """A missing, bad or unwritable clients file never stops the store (ADR-029)."""

    def test_missing_file_starts_empty(self, clients_file: Path) -> None:
        """Without a file the store starts with no clients and creates nothing."""
        store = _reopen(clients_file)

        assert store.get_client("client-a") is None
        assert not clients_file.parent.exists()

    @pytest.mark.parametrize("content", list(_BAD_FILES))
    def test_bad_file_starts_empty_and_is_left_as_it_is(
        self, clients_file: Path, content: str,
    ) -> None:
        """A file that cannot be used is never written over, whatever follows."""
        _put_file(clients_file, _BAD_FILES[content])
        original = clients_file.read_bytes()

        store = _reopen(clients_file)

        assert store.get_client("client-a") is None
        client = _sign_in(store)
        store.create_access_token(client_id="client-a", scopes=["read"])
        store.delete_client("client-z")
        assert store.get_client("client-a") == client
        assert clients_file.read_bytes() == original
        assert [path.name for path in clients_file.parent.iterdir()] == [
            clients_file.name,
        ]

    @pytest.mark.parametrize("content", list(_EMPTY_FILES))
    def test_empty_file_starts_empty_and_saves(
        self, clients_file: Path, content: str,
    ) -> None:
        """A file with nothing in it holds no clients; it is not a bad file."""
        _put_file(clients_file, _EMPTY_FILES[content])

        store = _reopen(clients_file)
        client = _sign_in(store)

        assert _reopen(clients_file).get_client("client-a") == client

    def test_bad_file_is_logged_once_and_each_sign_in_as_not_kept(
        self, clients_file: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The start says the file is left alone; a sign-in says it is not kept."""
        _put_file(clients_file, "not JSON\n")

        with caplog.at_level(logging.INFO, logger="oauth_store"):
            store = _reopen(clients_file)
            _sign_in(store)
            store.create_access_token(client_id="client-a", scopes=["read"])

        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1
        assert str(clients_file) in errors[0].getMessage()
        assert "Client not kept across restarts client=client-a" in caplog.text
        assert "Client kept across restarts" not in caplog.text

    def test_repaired_file_is_used_again_at_the_next_start(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Once the file is put right, a start loads it and saves to it again."""
        client = _sign_in(file_store)
        good = clients_file.read_bytes()
        clients_file.write_bytes(good + b",")
        assert _reopen(clients_file).get_client("client-a") is None

        clients_file.write_bytes(good)
        repaired = _reopen(clients_file)
        second = _sign_in(repaired, client_id="client-b")

        assert repaired.get_client("client-a") == client
        assert _reopen(clients_file).get_client("client-b") == second


    def test_file_with_a_skipped_entry_is_left_as_it_is(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """One entry that does not load keeps the whole file from being written."""
        client = _sign_in(file_store)
        good = _entries(clients_file)["client-a"]
        bad = {
            "client": {**good["client"], "client_id": "client-x"},
            "signed_in": "30/12/2030",
        }
        _put_file(clients_file, json.dumps({"clients": [good, bad]}))
        original = clients_file.read_bytes()

        reopened = _reopen(clients_file)
        _sign_in(reopened, client_id="client-b")
        reopened.create_access_token(client_id="client-a", scopes=["read"])

        assert reopened.get_client("client-a") == client
        assert clients_file.read_bytes() == original

    def test_idle_client_of_a_file_left_as_it_is_is_dropped_in_memory(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """The 365 days end for a loaded client even when nothing is written."""
        at_day(0)
        _sign_in(file_store)
        good = _entries(clients_file)["client-a"]
        _put_file(clients_file, json.dumps({"clients": [good, "not an entry"]}))
        original = clients_file.read_bytes()
        reopened = _reopen(clients_file)

        at_day(CLIENT_IDLE_DAYS + 1)

        assert reopened.get_client("client-a") is None
        assert clients_file.read_bytes() == original

    def test_good_file_is_not_rewritten_at_load(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A file that loads whole is read and nothing else."""
        _sign_in(file_store)
        _mark(clients_file)

        _reopen(clients_file)

        assert not _rewritten(clients_file)

    def test_file_with_a_byte_order_mark_loads(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A byte order mark added by an editor does not make the file bad."""
        client = _sign_in(file_store)
        clients_file.write_bytes(b"\xef\xbb\xbf" + clients_file.read_bytes())

        reopened = _reopen(clients_file)
        _sign_in(reopened, client_id="client-b")

        assert reopened.get_client("client-a") == client
        assert sorted(_entries(clients_file)) == ["client-a", "client-b"]

    def test_entry_that_cannot_be_written_back_is_skipped(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """An entry that loads but cannot be turned into JSON again is skipped."""
        client = _sign_in(file_store)
        good = _entries(clients_file)["client-a"]
        nested: object = "leaf"
        for _ in range(300):
            nested = [nested]
        deep = {**good, "client": {**good["client"], "client_id": "c-x", "jwks": nested}}
        _put_file(clients_file, json.dumps({"clients": [deep, good]}))
        original = clients_file.read_bytes()

        reopened = _reopen(clients_file)
        _sign_in(reopened, client_id="client-b")

        assert reopened.get_client("c-x") is None
        assert reopened.get_client("client-a") == client
        assert clients_file.read_bytes() == original

    def test_file_with_no_clients_starts_empty(self, clients_file: Path) -> None:
        """An empty list of clients is a valid file: nothing loads and it saves."""
        _put_file(clients_file, '{"clients": []}')

        store = _reopen(clients_file)

        assert store.get_client("client-a") is None
        assert _entries(clients_file) == {}
        client = _sign_in(store)
        assert _reopen(clients_file).get_client("client-a") == client

    def test_entry_written_by_hand_loads(
        self, clients_file: Path, at_day: Callable[..., date],
    ) -> None:
        """A client_id, a redirect URI and a sign-in date are enough to load."""
        at_day(0)
        entry = {"client": _LOADABLE_CLIENT, "signed_in": _DAY_ZERO}
        _put_file(clients_file, json.dumps({"clients": [entry]}))

        loaded = _reopen(clients_file).get_client("client-bad")

        assert loaded is not None
        assert [str(uri) for uri in loaded.redirect_uris] == [
            "https://client.example.com/callback",
        ]

    @pytest.mark.parametrize("bad", list(_BAD_ENTRIES))
    def test_bad_entry_is_skipped_and_the_good_ones_load(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
        bad: str,
    ) -> None:
        """One entry that does not validate does not cost the others."""
        at_day(0)
        first = _sign_in(file_store)
        last = _sign_in(file_store, client_id="client-z", client_secret=None)
        good = list(_entries(clients_file).values())
        _put_file(
            clients_file,
            json.dumps({"clients": [good[0], _BAD_ENTRIES[bad], good[1]]}),
        )

        reopened = _reopen(clients_file)

        assert reopened.get_client("client-a") == first
        assert reopened.get_client("client-z") == last
        assert reopened.get_client("client-bad") is None

    @pytest.mark.parametrize("client_id", [None, ""])
    def test_entry_without_a_client_id_is_skipped(
        self, file_store: OAuthStore, clients_file: Path, client_id: str | None,
    ) -> None:
        """A client with a null or empty client_id counts as an entry not loaded."""
        client = _sign_in(file_store)
        good = _entries(clients_file)["client-a"]
        nameless = {**good, "client": {**good["client"], "client_id": client_id}}
        _put_file(clients_file, json.dumps({"clients": [nameless, good]}))
        original = clients_file.read_bytes()

        reopened = _reopen(clients_file)
        _sign_in(reopened, client_id="client-b")

        assert reopened.get_client("client-a") == client
        assert clients_file.read_bytes() == original

    def test_entry_with_unknown_fields_still_loads(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A field this version does not know does not make an entry bad."""
        client = _sign_in(file_store)
        entry = _entries(clients_file)["client-a"]
        entry["note"] = "added by a later version"
        _put_file(clients_file, json.dumps({"clients": [entry], "version": 2}))

        assert _reopen(clients_file).get_client("client-a") == client

    def test_path_under_a_regular_file_keeps_the_store_working(
        self, tmp_path: Path,
    ) -> None:
        """When the directory cannot exist, clients and sign-ins stay in memory."""
        blocker = tmp_path / "state"
        blocker.write_text("not a directory")
        store = OAuthStore(clients_file=str(blocker / "oauth_clients.json"))

        client = _sign_in(store)
        token = store.create_access_token(client_id="client-a", scopes=["read"])

        assert store.get_client("client-a") == client
        assert store.get_access_token(token.token) is not None
        store.delete_client("client-a")
        assert store.get_client("client-a") is None
        assert blocker.read_text() == "not a directory"

    @pytest.mark.skipif(os.geteuid() == 0, reason="root writes to any directory")
    def test_read_only_directory_keeps_the_store_working(
        self, clients_file: Path,
    ) -> None:
        """When the directory refuses writes, clients and sign-ins stay in memory."""
        clients_file.parent.mkdir()
        clients_file.parent.chmod(0o500)
        try:
            store = _reopen(clients_file)
            client = _sign_in(store)
            store.create_access_token(client_id="client-a", scopes=["read"])

            assert store.get_client("client-a") == client
            assert list(clients_file.parent.iterdir()) == []
        finally:
            clients_file.parent.chmod(0o700)

    def test_path_that_is_a_directory_keeps_the_store_working(
        self, clients_file: Path,
    ) -> None:
        """A directory where the file should be is neither read nor replaced."""
        clients_file.mkdir(parents=True)

        store = _reopen(clients_file)
        client = _sign_in(store)

        assert store.get_client("client-a") == client
        assert clients_file.is_dir()

    def test_failed_write_is_logged_as_an_error(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A write that fails leaves an error in the log, with the path."""
        blocker = tmp_path / "state"
        blocker.write_text("not a directory")
        store = OAuthStore(clients_file=str(blocker / "oauth_clients.json"))
        caplog.clear()

        with caplog.at_level(logging.INFO, logger="oauth_store"):
            _sign_in(store)

        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1
        assert str(blocker / "oauth_clients.json") in errors[0].getMessage()

    def test_later_write_stores_what_a_failed_write_missed(
        self, tmp_path: Path,
    ) -> None:
        """A client whose write failed goes to disk with the next write."""
        blocker = tmp_path / "state"
        blocker.write_text("not a directory")
        clients_file = blocker / "oauth_clients.json"
        store = OAuthStore(clients_file=str(clients_file))
        first = _sign_in(store)
        blocker.unlink()

        second = _sign_in(store, client_id="client-b")

        reopened = _reopen(clients_file)
        assert reopened.get_client("client-a") == first
        assert reopened.get_client("client-b") == second

    def test_token_after_a_failed_write_stores_the_client(
        self, tmp_path: Path,
    ) -> None:
        """The token that follows a sign-in is itself a write that catches up."""
        blocker = tmp_path / "state"
        blocker.write_text("not a directory")
        clients_file = blocker / "oauth_clients.json"
        store = OAuthStore(clients_file=str(clients_file))
        client = _sign_in(store)
        blocker.unlink()

        store.create_access_token(client_id="client-a", scopes=["read"])

        assert _reopen(clients_file).get_client("client-a") == client

    def test_write_that_fails_half_way_keeps_the_previous_file(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A write that dies before its rename leaves the last good file in place."""
        first = _sign_in(file_store)
        before = clients_file.read_text(encoding="utf-8")

        def _disk_full(descriptor: int) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr("oauth_store.os.fsync", _disk_full)
            second = _sign_in(file_store, client_id="client-b")

        assert clients_file.read_text(encoding="utf-8") == before
        assert file_store.get_client("client-b") == second
        file_store.create_access_token(client_id="client-b", scopes=["read"])
        reopened = _reopen(clients_file)
        assert reopened.get_client("client-a") == first
        assert reopened.get_client("client-b") == second

    def test_failed_write_leaves_no_temporary_file(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """What a failed write had written so far is removed, secrets included."""
        _sign_in(file_store)

        def _disk_full(descriptor: int) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr("oauth_store.os.fsync", _disk_full)
        _sign_in(file_store, client_id="client-b")

        assert list(_entries(clients_file)) == ["client-a"]
        assert [path.name for path in clients_file.parent.iterdir()] == [
            clients_file.name,
        ]

    def test_write_that_fails_at_the_rename_leaves_no_temporary_file(
        self, clients_file: Path,
    ) -> None:
        """When the rename fails, what was written beside the file is removed."""
        store = _reopen(clients_file)
        clients_file.mkdir(parents=True)

        _sign_in(store, client_secret="secret-left-behind")

        assert [path.name for path in clients_file.parent.iterdir()] == [
            clients_file.name,
        ]

    def test_token_of_another_client_retries_a_failed_write(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Any saved client's next token writes what a failed write missed."""
        today = at_day(0)
        _sign_in(file_store)
        _sign_in(file_store, client_id="client-b")
        file_store.create_access_token(client_id="client-b", scopes=["read"])

        def _disk_full(descriptor: int) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr("oauth_store.os.fsync", _disk_full)
            file_store.create_access_token(client_id="client-a", scopes=["read"])
        assert _entries(clients_file)["client-a"]["last_token"] is None

        file_store.create_access_token(client_id="client-b", scopes=["read"])

        assert _entries(clients_file)["client-a"]["last_token"] == today.isoformat()

    @pytest.mark.parametrize("with_file", [False, True])
    def test_leftover_temporary_file_is_removed_at_start(
        self, file_store: OAuthStore, clients_file: Path, with_file: bool,
    ) -> None:
        """A start removes what an interrupted write left, before any new write."""
        if with_file:
            _sign_in(file_store)
        leftover = clients_file.with_name(f"{clients_file.name}.tmp")
        _put_file(leftover, '{"clients": [{"client": {"client_secret": "left-behind"')

        _reopen(clients_file)

        assert not leftover.exists()

    def test_write_does_not_go_through_a_link_at_the_temporary_path(
        self, file_store: OAuthStore, clients_file: Path, tmp_path: Path,
    ) -> None:
        """A symbolic link found where the temporary file goes is not followed."""
        _sign_in(file_store)
        elsewhere = tmp_path / "elsewhere.txt"
        elsewhere.write_text("untouched")
        clients_file.with_name(f"{clients_file.name}.tmp").symlink_to(elsewhere)

        _sign_in(file_store, client_id="client-b")

        assert elsewhere.read_text() == "untouched"
        assert sorted(_entries(clients_file)) == ["client-a", "client-b"]

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
    def test_file_that_cannot_be_read_is_left_as_it_is(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A file the server may not read is not replaced by a later write."""
        _sign_in(file_store)
        original = clients_file.read_bytes()
        clients_file.chmod(0o000)

        store = _reopen(clients_file)
        client = _sign_in(store, client_id="client-b")

        assert store.get_client("client-b") == client
        clients_file.chmod(0o600)
        assert clients_file.read_bytes() == original

    @pytest.mark.skipif(os.geteuid() == 0, reason="root enters any directory")
    def test_directory_that_cannot_be_entered_keeps_the_store_working(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A state directory closed to the server does not stop it from starting."""
        _sign_in(file_store)
        clients_file.parent.chmod(0o000)
        try:
            store = _reopen(clients_file)
            client = _sign_in(store, client_id="client-b")
        finally:
            clients_file.parent.chmod(0o700)

        assert store.get_client("client-b") == client
        assert list(_entries(clients_file)) == ["client-a"]

    def test_missing_file_is_not_logged_as_a_problem(
        self, clients_file: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A first start, with no file yet, logs nothing above info."""
        with caplog.at_level(logging.INFO, logger="oauth_store"):
            _reopen(clients_file)

        assert [r for r in caplog.records if r.levelno > logging.INFO] == []

    def test_token_on_the_same_day_retries_a_failed_write(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """After a failed write the next token writes, even with no new date."""
        at_day(0)
        _sign_in(file_store)
        today = at_day(1)

        def _disk_full(descriptor: int) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr("oauth_store.os.fsync", _disk_full)
            file_store.create_access_token(client_id="client-a", scopes=["read"])
        assert _entries(clients_file)["client-a"]["last_token"] is None

        file_store.create_access_token(client_id="client-a", scopes=["read"])

        assert _entries(clients_file)["client-a"]["last_token"] == today.isoformat()
        _mark(clients_file)
        file_store.create_access_token(client_id="client-a", scopes=["read"])
        assert not _rewritten(clients_file)

    def test_temporary_file_with_a_wider_mode_does_not_widen_the_file(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A temporary file found with another mode is written as 0600 anyway."""
        _sign_in(file_store)
        leftover = clients_file.with_name(f"{clients_file.name}.tmp")
        leftover.write_text("left by someone else")
        leftover.chmod(0o644)

        _sign_in(file_store, client_id="client-b")

        assert stat.S_IMODE(clients_file.stat().st_mode) == 0o600

    def test_sign_in_is_logged_as_kept_only_when_it_was_written(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The log does not say a client is kept when its write failed."""
        blocker = tmp_path / "state"
        blocker.write_text("not a directory")
        store = OAuthStore(clients_file=str(blocker / "oauth_clients.json"))

        with caplog.at_level(logging.INFO, logger="oauth_store"):
            _sign_in(store)
            assert "Client kept across restarts" not in caplog.text
            assert "Client not kept across restarts client=client-a" in caplog.text
            blocker.unlink()
            _sign_in(store, client_id="client-b")

        assert "Client kept across restarts client=client-b" in caplog.text

    def test_client_that_cannot_be_written_as_json_does_not_stop_a_sign_in(
        self, file_store: OAuthStore,
    ) -> None:
        """A write that fails for any reason is logged and nothing else."""
        nested: object = "leaf"
        for _ in range(300):
            nested = [nested]
        file_store.save_client(_make_client(jwks=nested))

        file_store.record_sign_in("client-a")

        assert file_store.get_client("client-a") is not None

    def test_file_is_readable_by_its_owner_only(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """The file is created with mode 0600 whatever the umask allows."""
        previous = os.umask(0)
        try:
            _sign_in(file_store)
            file_store.create_access_token(client_id="client-a", scopes=["read"])
        finally:
            os.umask(previous)

        assert stat.S_IMODE(clients_file.stat().st_mode) == 0o600

    def test_file_with_a_wider_mode_is_narrowed_by_the_next_write(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A file left readable by others ends as 0600 once it is rewritten."""
        _sign_in(file_store)
        clients_file.chmod(0o644)
        reopened = _reopen(clients_file)

        _sign_in(reopened, client_id="client-b")

        assert stat.S_IMODE(clients_file.stat().st_mode) == 0o600

    def test_write_leaves_no_temporary_file(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """After its writes the directory holds the clients file and nothing else."""
        _sign_in(file_store)
        _sign_in(file_store, client_id="client-b")
        file_store.create_access_token(client_id="client-a", scopes=["read"])
        file_store.delete_client("client-b")

        assert [path.name for path in clients_file.parent.iterdir()] == [
            clients_file.name,
        ]

    def test_leftover_temporary_file_is_not_read_and_does_not_stay(
        self, clients_file: Path,
    ) -> None:
        """What an interrupted write left behind is never read and does not stay."""
        leftover = clients_file.with_name(f"{clients_file.name}.tmp")
        _put_file(leftover, '{"clients": [{"client": {"client_id": "client-x"')

        store = _reopen(clients_file)
        assert store.get_client("client-x") is None
        _sign_in(store)

        assert [path.name for path in clients_file.parent.iterdir()] == [
            clients_file.name,
        ]
        assert list(_entries(clients_file)) == ["client-a"]

    def test_missing_directories_are_created(self, tmp_path: Path) -> None:
        """The first write creates the directories of the path."""
        clients_file = tmp_path / "a" / "b" / "oauth_clients.json"
        store = OAuthStore(clients_file=str(clients_file))

        _sign_in(store)

        assert list(_entries(clients_file)) == ["client-a"]

    @pytest.mark.parametrize("clients_file", [None, ""])
    def test_without_a_clients_file_nothing_touches_the_disk(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        clients_file: str | None,
    ) -> None:
        """A store with no file path signs in, issues and deletes in memory."""
        monkeypatch.chdir(tmp_path)
        store = OAuthStore(clients_file=clients_file)

        client = _sign_in(store)
        store.record_sign_in("client-a")
        store.create_access_token(client_id="client-a", scopes=["read"])
        assert store.get_client("client-a") == client
        store.delete_client("client-a")

        assert store.get_client("client-a") is None
        assert list(tmp_path.iterdir()) == []

    def test_without_a_clients_file_a_sign_in_changes_nothing(
        self,
        store: OAuthStore,
        at_day: Callable[..., date],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """In memory only, a signed-in client is neither kept nor ever dropped."""
        at_day(0)
        with caplog.at_level(logging.INFO, logger="oauth_store"):
            client = _sign_in(store)
        store.create_access_token(client_id="client-a", scopes=["read"])

        at_day(CLIENT_IDLE_DAYS + 30)

        assert store.get_client("client-a") == client
        assert "kept across restarts" not in caplog.text

    def test_default_store_has_no_clients_file(
        self, store: OAuthStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """OAuthStore() keeps everything in memory, as before ADR-029."""
        monkeypatch.chdir(tmp_path)

        _sign_in(store)
        store.create_access_token(client_id="client-a", scopes=["read"])

        assert list(tmp_path.iterdir()) == []

    def test_file_with_a_skipped_and_an_idle_entry_is_left_as_it_is(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        at_day: Callable[..., date],
    ) -> None:
        """An idle entry found at load does not get a file with a bad one rewritten."""
        at_day(0)
        _sign_in(file_store)
        idle = _entries(clients_file)["client-a"]
        bad = {
            "client": {**idle["client"], "client_id": "client-x"},
            "signed_in": "30/12/2030",
        }
        _put_file(clients_file, json.dumps({"clients": [idle, bad]}))
        original = clients_file.read_bytes()

        at_day(CLIENT_IDLE_DAYS + 1)
        reopened = _reopen(clients_file)

        assert reopened.get_client("client-a") is None
        assert clients_file.read_bytes() == original
        assert [path.name for path in clients_file.parent.iterdir()] == [
            clients_file.name,
        ]

    def test_two_entries_with_one_client_id_leave_the_file_as_it_is(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """A second entry for a client is skipped: the first loads, nothing is written."""
        client = _sign_in(file_store)
        first = _entries(clients_file)["client-a"]
        second = {**first, "client": {**first["client"], "client_secret": "another"}}
        _put_file(clients_file, json.dumps({"clients": [first, second]}))
        original = clients_file.read_bytes()

        reopened = _reopen(clients_file)
        _sign_in(reopened, client_id="client-b")

        assert reopened.get_client("client-a") == client
        assert clients_file.read_bytes() == original

    def test_deleting_a_client_of_a_file_left_as_it_is_writes_nothing(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """delete_client of a loaded client does not write a file left as it is."""
        _sign_in(file_store)
        good = _entries(clients_file)["client-a"]
        _put_file(clients_file, json.dumps({"clients": [good, "not an entry"]}))
        original = clients_file.read_bytes()
        reopened = _reopen(clients_file)

        reopened.delete_client("client-a")

        assert reopened.get_client("client-a") is None
        assert clients_file.read_bytes() == original

    def test_lookup_of_a_saved_client_does_not_rewrite_the_file(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Looking a saved client up, which /authorize does for anyone, writes nothing."""
        _sign_in(file_store)
        _mark(clients_file)

        assert file_store.get_client("client-a") is not None
        assert not _rewritten(clients_file)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root removes any file")
    def test_leftover_that_cannot_be_removed_is_not_written_through(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """What stays at the temporary path never receives the clients."""
        _sign_in(file_store)
        original = clients_file.read_bytes()
        leftover = clients_file.with_name(f"{clients_file.name}.tmp")
        leftover.write_text("left behind")
        leftover.chmod(0o644)
        clients_file.parent.chmod(0o555)
        try:
            _sign_in(file_store, client_id="client-b")
            assert leftover.read_text() == "left behind"
            assert clients_file.read_bytes() == original
        finally:
            clients_file.parent.chmod(0o755)

    def test_content_is_in_the_file_when_it_is_synced(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The whole content is flushed before the sync that precedes the rename."""
        sizes: list[int] = []
        real_fsync = os.fsync

        def _fsync(descriptor: int) -> None:
            sizes.append(os.fstat(descriptor).st_size)
            real_fsync(descriptor)

        monkeypatch.setattr("oauth_store.os.fsync", _fsync)

        _sign_in(file_store)

        assert sizes == [clients_file.stat().st_size]

    def test_setting_that_names_the_current_directory_keeps_the_store_working(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A clients file set to "." is a mistake that must not stop the start."""
        monkeypatch.chdir(tmp_path)

        store = OAuthStore(clients_file=".")
        client = _sign_in(store)

        assert store.get_client("client-a") == client
        assert list(tmp_path.iterdir()) == []

    def test_sign_in_that_is_not_kept_is_logged_as_a_warning(
        self, clients_file: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The line an operator looks for is a warning; the kept one is info."""
        _put_file(clients_file, "not JSON\n")
        store = _reopen(clients_file)

        with caplog.at_level(logging.INFO, logger="oauth_store"):
            _sign_in(store)

        levels = [
            record.levelno
            for record in caplog.records
            if "not kept across restarts" in record.getMessage()
        ]
        assert levels == [logging.WARNING]

    def test_write_after_a_failed_one_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The log says when a client reported as not kept reached the file after all."""
        blocker = tmp_path / "state"
        blocker.write_text("not a directory")
        store = OAuthStore(clients_file=str(blocker / "oauth_clients.json"))
        _sign_in(store)
        blocker.unlink()

        with caplog.at_level(logging.INFO, logger="oauth_store"):
            store.create_access_token(client_id="client-a", scopes=["read"])
            first = caplog.text
            store.create_access_token(client_id="client-a", scopes=["read"])

        assert "Clients file written after a failed write count=1" in first
        assert caplog.text == first

    def test_write_error_that_quotes_a_client_is_not_logged_whole(
        self,
        file_store: OAuthStore,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Only the kind of such an error is logged: its text can quote a client."""

        def _dump(*args: object, **kwargs: object) -> None:
            raise ValueError("cannot write 'secret-of-client-a'")

        monkeypatch.setattr("oauth_store.json.dump", _dump)

        with caplog.at_level(logging.INFO, logger="oauth_store"):
            _sign_in(file_store)

        assert "error=ValueError" in caplog.text
        assert "secret-of-client-a" not in caplog.text

    def test_write_that_exhausts_the_stack_does_not_stop_a_sign_in(
        self, file_store: OAuthStore, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A RecursionError while writing is a failed write, not a failed sign-in."""

        def _dump(*args: object, **kwargs: object) -> None:
            raise RecursionError("maximum recursion depth exceeded")

        monkeypatch.setattr("oauth_store.json.dump", _dump)

        client = _sign_in(file_store)

        assert file_store.get_client("client-a") == client

    def test_registration_is_logged_as_stored_not_saved(
        self, store: OAuthStore, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A saved client is one on disk; a registration is only stored."""
        with caplog.at_level(logging.INFO, logger="oauth_store"):
            store.save_client(_make_client())

        assert "Stored client client-a" in caplog.text
        assert "Saved client" not in caplog.text


class TestClientsFilePrivacy:
    """The file holds clients and dates only, and secrets stay out of the log."""

    SECRET = "secret-that-must-not-be-logged"

    def test_file_holds_no_tokens_or_codes(
        self, file_store: OAuthStore, clients_file: Path, sample_redirect_uri: str,
    ) -> None:
        """Codes, access tokens and refresh tokens never reach the file."""
        _sign_in(file_store)
        code = file_store.create_authorization_code(
            client_id="client-a",
            code_challenge="challenge-of-the-code",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        access = file_store.create_access_token(client_id="client-a", scopes=["read"])
        refresh = file_store.create_refresh_token(client_id="client-a", scopes=["read"])
        _sign_in(file_store, client_id="client-b")

        content = clients_file.read_text(encoding="utf-8")

        for kept_in_memory in (
            code.code,
            code.code_challenge,
            access.token,
            refresh.token,
        ):
            assert kept_in_memory not in content

    def test_tokens_and_codes_do_not_survive_a_restart(
        self, file_store: OAuthStore, clients_file: Path, sample_redirect_uri: str,
    ) -> None:
        """A new store knows the client and none of what was issued to it."""
        _sign_in(file_store)
        code = file_store.create_authorization_code(
            client_id="client-a",
            code_challenge="challenge-of-the-code",
            redirect_uri=sample_redirect_uri,
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        access = file_store.create_access_token(client_id="client-a", scopes=["read"])
        refresh = file_store.create_refresh_token(client_id="client-a", scopes=["read"])

        reopened = _reopen(clients_file)

        assert reopened.get_client("client-a") is not None
        assert reopened.get_authorization_code(code.code) is None
        assert reopened.get_access_token(access.token) is None
        assert reopened.get_refresh_token(refresh.token) is None

    def test_entry_holds_the_client_and_two_dates(
        self, file_store: OAuthStore, clients_file: Path,
    ) -> None:
        """Each entry is the client as registered plus signed_in and last_token."""
        client = _sign_in(file_store)
        file_store.create_access_token(client_id="client-a", scopes=["read"])

        entry = _entries(clients_file)["client-a"]

        assert set(entry) == {"client", "signed_in", "last_token"}
        assert set(entry["client"]) == set(OAuthClientInformationFull.model_fields)
        assert OAuthClientInformationFull.model_validate(entry["client"]) == client

    def test_skipped_entry_is_not_logged(
        self,
        file_store: OAuthStore,
        clients_file: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The error about a bad entry carries a count, not the entry."""
        _sign_in(file_store, client_secret=self.SECRET)
        entry = _entries(clients_file)["client-a"]
        entry["signed_in"] = "not a date"
        _put_file(clients_file, json.dumps({"clients": [entry]}))
        caplog.clear()

        with caplog.at_level(logging.DEBUG):
            reopened = _reopen(clients_file)

        assert reopened.get_client("client-a") is None
        assert "skipped=1" in caplog.text
        assert self.SECRET not in caplog.text

    @pytest.mark.parametrize(
        "content",
        [
            '{"clients": [{"client": {"client_secret": "%s"',
            '{"clients": {"client_secret": "%s"}}',
            '{"clients": "%s"}',
            '"%s"',
        ],
    )
    def test_unusable_file_is_not_logged(
        self,
        clients_file: Path,
        caplog: pytest.LogCaptureFixture,
        content: str,
    ) -> None:
        """The error about a bad file names the path, not what the file holds."""
        _put_file(clients_file, content % self.SECRET)

        with caplog.at_level(logging.DEBUG):
            _reopen(clients_file)

        assert str(clients_file) in caplog.text
        assert self.SECRET not in caplog.text

    def test_client_secret_is_never_logged(
        self,
        tmp_path: Path,
        clients_file: Path,
        caplog: pytest.LogCaptureFixture,
        at_day: Callable[..., date],
    ) -> None:
        """Saving, loading, dropping and failing to write log no client secret."""
        at_day(0)
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory")

        with caplog.at_level(logging.DEBUG):
            store = _reopen(clients_file)
            _sign_in(store, client_secret=self.SECRET)
            store.create_access_token(client_id="client-a", scopes=["read"])
            unwritable = OAuthStore(clients_file=str(blocker / "oauth_clients.json"))
            _sign_in(unwritable, client_secret=self.SECRET)
            _reopen(clients_file).delete_client("client-a")
            _sign_in(store, client_id="client-b", client_secret=self.SECRET)
            at_day(366)
            _reopen(clients_file)

        assert "Dropped idle client" in caplog.text
        assert "Could not write clients file" in caplog.text
        assert self.SECRET not in caplog.text
