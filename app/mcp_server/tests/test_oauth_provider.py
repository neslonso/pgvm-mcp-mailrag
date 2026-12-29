"""Tests for OAuthProvider — dual-auth, client registration, authorize URL."""

from __future__ import annotations

import inspect
from urllib.parse import parse_qs, urlparse

import pytest
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
)
from mcp.shared.auth import OAuthClientInformationFull
from oauth_provider import OAuthProvider
from oauth_store import OAuthStore

# ------------------------------------------------------------------
# TestSaveClient — PROV-03: save_client stores without ID regeneration
# ------------------------------------------------------------------


class TestSaveClient:
    """Verify save_client() stores client without re-generating IDs."""

    def test_save_client_stores_without_id_regeneration(
        self, store: OAuthStore
    ) -> None:
        """save_client() must not overwrite the SDK-generated client_id/secret."""
        client = OAuthClientInformationFull(
            client_id="sdk-generated-id",
            client_secret="sdk-generated-secret",
            redirect_uris=["https://chatgpt.com/callback"],
        )
        store.save_client(client)
        retrieved = store.get_client("sdk-generated-id")
        assert retrieved is not None
        assert retrieved.client_id == "sdk-generated-id"
        assert retrieved.client_secret == "sdk-generated-secret"

    def test_save_client_makes_client_retrievable(self, store: OAuthStore) -> None:
        """save_client() must make the client retrievable via get_client()."""
        client = OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )
        store.save_client(client)
        assert store.get_client("test-client") is not None
        assert store.get_client("nonexistent") is None


# ------------------------------------------------------------------
# TestProviderGetClient — PROV-01: delegation to store
# ------------------------------------------------------------------


class TestProviderGetClient:
    """Verify OAuthProvider.get_client() delegates to store."""

    @pytest.mark.anyio()
    async def test_get_client_delegates_to_store(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """get_client() should return what the store returns."""
        client = OAuthClientInformationFull(
            client_id="my-client",
            client_secret="my-secret",
            redirect_uris=["https://example.com/callback"],
        )
        store.save_client(client)
        result = await provider.get_client("my-client")
        assert result is not None
        assert result.client_id == "my-client"

    @pytest.mark.anyio()
    async def test_get_client_returns_none_for_unknown(
        self, provider: OAuthProvider
    ) -> None:
        """get_client() should return None for unknown client_id."""
        result = await provider.get_client("nonexistent")
        assert result is None


# ------------------------------------------------------------------
# TestRegisterClient — PROV-03: calls save_client, not register_client
# ------------------------------------------------------------------


class TestRegisterClient:
    """Verify provider calls save_client(), not register_client()."""

    @pytest.mark.anyio()
    async def test_register_client_calls_save_client(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """register_client() must store without re-generating IDs."""
        client = OAuthClientInformationFull(
            client_id="pre-generated-id",
            client_secret="pre-generated-secret",
            redirect_uris=["https://chatgpt.com/callback"],
        )
        await provider.register_client(client)
        # Verify stored with original IDs (save_client, not register_client)
        retrieved = store.get_client("pre-generated-id")
        assert retrieved is not None
        assert retrieved.client_id == "pre-generated-id"
        assert retrieved.client_secret == "pre-generated-secret"


# ------------------------------------------------------------------
# TestDualAuth — PROV-02, D-04, D-05: shared-secret-first, then OAuth
# ------------------------------------------------------------------


class TestDualAuth:
    """Verify load_access_token() checks shared secret first, then OAuth store."""

    @pytest.mark.anyio()
    async def test_shared_secret_returns_access_token(
        self, provider: OAuthProvider
    ) -> None:
        """Shared-secret Bearer tokens should return AccessToken without touching store."""
        result = await provider.load_access_token("test-secret")
        assert result is not None
        assert isinstance(result, AccessToken)
        assert result.client_id == "operator"
        assert result.scopes == ["read"]

    @pytest.mark.anyio()
    async def test_oauth_token_fallback(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """When shared secret fails, should check OAuth store."""
        access_token = store.create_access_token(
            client_id="oauth-client",
            scopes=["read"],
        )
        result = await provider.load_access_token(access_token.token)
        assert result is not None
        assert result.client_id == "oauth-client"

    @pytest.mark.anyio()
    async def test_unknown_token_returns_none(self, provider: OAuthProvider) -> None:
        """Unknown tokens (neither shared secret nor OAuth) should return None."""
        result = await provider.load_access_token("completely-unknown-token")
        assert result is None


# ------------------------------------------------------------------
# TestAuthorize — PROV-04, D-01, D-03: URL construction
# ------------------------------------------------------------------


class TestAuthorize:
    """Verify authorize() returns correct absolute URL with query params."""

    @staticmethod
    def _make_params(
        state: str | None = "xyz",
        scopes: list[str] | None = None,
    ) -> AuthorizationParams:
        return AuthorizationParams(
            state=state,
            scopes=scopes or ["read"],
            code_challenge="challenge123",
            redirect_uri="https://chatgpt.com/callback",
            redirect_uri_provided_explicitly=True,
        )

    @staticmethod
    def _make_client() -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://chatgpt.com/callback"],
        )

    @pytest.mark.anyio()
    async def test_authorize_returns_absolute_url(
        self, provider: OAuthProvider
    ) -> None:
        """authorize() must return an absolute URL containing /login path."""
        url = await provider.authorize(self._make_client(), self._make_params())
        parsed = urlparse(url)
        assert parsed.scheme == "https"
        assert parsed.path == "/login"

    @pytest.mark.anyio()
    async def test_authorize_url_starts_with_server_url(
        self, provider: OAuthProvider
    ) -> None:
        """authorize() URL must start with the configured server_url (D-03)."""
        url = await provider.authorize(self._make_client(), self._make_params())
        assert url.startswith("https://mcp.example.com/login")

    @pytest.mark.anyio()
    async def test_authorize_url_contains_required_params(
        self, provider: OAuthProvider
    ) -> None:
        """authorize() URL must contain client_id, redirect_uri, code_challenge, state."""
        url = await provider.authorize(self._make_client(), self._make_params())
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        assert qs["client_id"] == ["test-client"]
        assert qs["redirect_uri"] == ["https://chatgpt.com/callback"]
        assert qs["code_challenge"] == ["challenge123"]
        assert qs["state"] == ["xyz"]

    @pytest.mark.anyio()
    async def test_authorize_omits_state_when_none(
        self, provider: OAuthProvider
    ) -> None:
        """authorize() must omit state param when state is None."""
        url = await provider.authorize(
            self._make_client(), self._make_params(state=None)
        )
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        assert "state" not in qs


# ------------------------------------------------------------------
# TestLoadAuthorizationCode — PROV-08: delegation to store
# ------------------------------------------------------------------


class TestLoadAuthorizationCode:
    """Verify load_authorization_code() delegates to store properly."""

    @pytest.mark.anyio()
    async def test_returns_code_from_store(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """load_authorization_code() should return a valid code from the store."""
        client = OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        result = await provider.load_authorization_code(client, auth_code.code)
        assert result is not None
        assert result.code == auth_code.code

    @pytest.mark.anyio()
    async def test_returns_none_for_missing_code(self, provider: OAuthProvider) -> None:
        """load_authorization_code() should return None for expired/missing codes."""
        client = OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )
        result = await provider.load_authorization_code(client, "nonexistent-code")
        assert result is None


# ------------------------------------------------------------------
# TestLoadRefreshToken — PROV-01: delegation to store
# ------------------------------------------------------------------


class TestLoadRefreshToken:
    """Verify load_refresh_token() delegates to store."""

    @pytest.mark.anyio()
    async def test_returns_token_from_store(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """load_refresh_token() should return a valid refresh token from store."""
        client = OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )
        refresh = store.create_refresh_token(
            client_id="test-client",
            scopes=["read"],
        )
        result = await provider.load_refresh_token(client, refresh.token)
        assert result is not None
        assert result.token == refresh.token


# ------------------------------------------------------------------
# TestExchangeCode — PROV-05: auth code → tokens
# ------------------------------------------------------------------


class TestExchangeCode:
    """Verify exchange_authorization_code() issues tokens and deletes code."""

    @staticmethod
    def _make_client() -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )

    @pytest.mark.anyio()
    async def test_returns_access_token_string(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """OAuthToken.access_token must be a non-empty string."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        result = await provider.exchange_authorization_code(client, auth_code)
        assert isinstance(result.access_token, str)
        assert len(result.access_token) > 0

    @pytest.mark.anyio()
    async def test_returns_refresh_token_string(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """OAuthToken.refresh_token must be a non-empty string."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        result = await provider.exchange_authorization_code(client, auth_code)
        assert isinstance(result.refresh_token, str)
        assert len(result.refresh_token) > 0

    @pytest.mark.anyio()
    async def test_returns_bearer_token_type(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """OAuthToken.token_type must be 'Bearer'."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        result = await provider.exchange_authorization_code(client, auth_code)
        assert result.token_type == "Bearer"

    @pytest.mark.anyio()
    async def test_returns_expires_in_3600(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """OAuthToken.expires_in must be 3600 (ACCESS_TOKEN_TTL)."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        result = await provider.exchange_authorization_code(client, auth_code)
        assert result.expires_in == 3600

    @pytest.mark.anyio()
    async def test_returns_scope_string(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """OAuthToken.scope must be the space-joined scopes string."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        result = await provider.exchange_authorization_code(client, auth_code)
        assert result.scope == "read"

    @pytest.mark.anyio()
    async def test_deletes_used_auth_code(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Auth code must be deleted after exchange (single-use per OAuth 2.1)."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        code_str = auth_code.code
        await provider.exchange_authorization_code(client, auth_code)
        assert store.get_authorization_code(code_str) is None


# ------------------------------------------------------------------
# TestRefreshToken — PROV-06: token rotation
# ------------------------------------------------------------------


class TestRefreshTokenExchange:
    """Verify exchange_refresh_token() rotates tokens properly."""

    @staticmethod
    def _make_client() -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )

    async def _setup_token_pair(
        self,
        provider: OAuthProvider,
        store: OAuthStore,
        scopes: list[str] | None = None,
    ) -> tuple:
        """Create an initial token pair via exchange_authorization_code."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=scopes or ["read"],
        )
        initial = await provider.exchange_authorization_code(client, auth_code)
        return client, initial

    @pytest.mark.anyio()
    async def test_returns_new_access_token(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """New OAuthToken must have a different access_token than the original."""
        client, initial = await self._setup_token_pair(provider, store)
        old_refresh = store.get_refresh_token(initial.refresh_token)
        assert old_refresh is not None
        result = await provider.exchange_refresh_token(
            client, old_refresh, old_refresh.scopes
        )
        assert result.access_token != initial.access_token

    @pytest.mark.anyio()
    async def test_revokes_old_access_token(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Old access token must be revoked after refresh."""
        client, initial = await self._setup_token_pair(provider, store)
        old_refresh = store.get_refresh_token(initial.refresh_token)
        assert old_refresh is not None
        await provider.exchange_refresh_token(
            client, old_refresh, old_refresh.scopes
        )
        assert store.get_access_token(initial.access_token) is None

    @pytest.mark.anyio()
    async def test_revokes_old_refresh_token(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Old refresh token must be revoked after refresh."""
        client, initial = await self._setup_token_pair(provider, store)
        old_refresh = store.get_refresh_token(initial.refresh_token)
        assert old_refresh is not None
        await provider.exchange_refresh_token(
            client, old_refresh, old_refresh.scopes
        )
        assert store.get_refresh_token(initial.refresh_token) is None

    @pytest.mark.anyio()
    async def test_new_access_token_gets_requested_scopes(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """The new access token carries the scopes passed in, not all of them."""
        client, initial = await self._setup_token_pair(
            provider, store, scopes=["read", "write"]
        )
        old_refresh = store.get_refresh_token(initial.refresh_token)
        assert old_refresh is not None
        result = await provider.exchange_refresh_token(client, old_refresh, ["read"])
        new_access = store.get_access_token(result.access_token)
        assert new_access is not None
        assert new_access.scopes == ["read"]
        assert result.scope == "read"

    @pytest.mark.anyio()
    async def test_new_refresh_token_keeps_original_scopes(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Narrowing an access token must not narrow the next refresh token."""
        client, initial = await self._setup_token_pair(
            provider, store, scopes=["read", "write"]
        )
        old_refresh = store.get_refresh_token(initial.refresh_token)
        assert old_refresh is not None
        result = await provider.exchange_refresh_token(client, old_refresh, ["read"])
        new_refresh = store.get_refresh_token(result.refresh_token)
        assert new_refresh is not None
        assert new_refresh.scopes == ["read", "write"]


# ------------------------------------------------------------------
# TestRevocation — PROV-07: paired token revocation
# ------------------------------------------------------------------


class TestRevocation:
    """Verify revoke_token() revokes token and its pair."""

    @staticmethod
    def _make_client() -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id="test-client",
            client_secret="test-secret",
            redirect_uris=["https://example.com/callback"],
        )

    async def _setup_token_pair(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> tuple:
        """Create an initial token pair via exchange_authorization_code."""
        client = self._make_client()
        store.save_client(client)
        auth_code = store.create_authorization_code(
            client_id="test-client",
            code_challenge="challenge",
            redirect_uri="https://example.com/callback",
            redirect_uri_provided_explicitly=True,
            scopes=["read"],
        )
        initial = await provider.exchange_authorization_code(client, auth_code)
        return client, initial

    @pytest.mark.anyio()
    async def test_revoke_access_token_removes_both(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Revoking an access token must also revoke the paired refresh token."""
        _client, initial = await self._setup_token_pair(provider, store)
        access_obj = store.get_access_token(initial.access_token)
        assert access_obj is not None
        await provider.revoke_token(access_obj)
        assert store.get_access_token(initial.access_token) is None
        assert store.get_refresh_token(initial.refresh_token) is None

    @pytest.mark.anyio()
    async def test_revoke_refresh_token_removes_both(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Revoking a refresh token must also revoke the paired access token."""
        _client, initial = await self._setup_token_pair(provider, store)
        refresh_obj = store.get_refresh_token(initial.refresh_token)
        assert refresh_obj is not None
        await provider.revoke_token(refresh_obj)
        assert store.get_refresh_token(initial.refresh_token) is None
        assert store.get_access_token(initial.access_token) is None

    @pytest.mark.anyio()
    async def test_revoke_unpaired_token_no_error(
        self, provider: OAuthProvider, store: OAuthStore
    ) -> None:
        """Revoking a token with no pair should not raise an error."""
        standalone = store.create_access_token(
            client_id="test-client",
            scopes=["read"],
        )
        token_obj = store.get_access_token(standalone.token)
        assert token_obj is not None
        await provider.revoke_token(token_obj)
        assert store.get_access_token(standalone.token) is None


# ------------------------------------------------------------------
# TestProtocolConformance — PROV-01: the SDK calls these positionally
# ------------------------------------------------------------------

PROTOCOL_METHODS = [
    "get_client",
    "register_client",
    "authorize",
    "load_authorization_code",
    "exchange_authorization_code",
    "load_refresh_token",
    "exchange_refresh_token",
    "load_access_token",
    "revoke_token",
]


class TestProtocolConformance:
    """Each provider method takes the parameters the installed SDK passes."""

    @pytest.mark.parametrize("name", PROTOCOL_METHODS)
    def test_method_takes_the_protocol_parameters(self, name: str) -> None:
        """A method with the wrong arity only fails when the SDK calls it."""
        expected = inspect.signature(getattr(OAuthAuthorizationServerProvider, name))
        actual = inspect.signature(getattr(OAuthProvider, name))
        assert list(actual.parameters) == list(expected.parameters)

