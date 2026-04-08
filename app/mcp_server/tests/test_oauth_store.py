"""Unit tests for OAuthStore CRUD and TTL expiry."""

from __future__ import annotations

import re
import time

from oauth_store import OAuthStore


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
