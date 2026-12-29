"""OAuth 2.1 authorization server provider with dual-auth support.

Implements OAuthAuthorizationServerProvider protocol from the MCP SDK.
Composes OAuthStore (token storage) and SharedSecretVerifier (legacy auth)
through constructor injection.  Shared-secret tokens are checked first for
fast-path Claude Desktop auth; OAuth store is the fallback for ChatGPT tokens.
"""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from auth import SharedSecretVerifier
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from oauth_store import ACCESS_TOKEN_TTL, OAuthStore

log = logging.getLogger(__name__)


class OAuthProvider(OAuthAuthorizationServerProvider):
    """Dual-auth provider: shared-secret (Claude Desktop) + OAuth (ChatGPT).

    All nine OAuthAuthorizationServerProvider methods are fully implemented.
    """

    def __init__(
        self,
        store: OAuthStore,
        shared_secret_verifier: SharedSecretVerifier,
        server_url: str,
    ) -> None:
        self._store = store
        self._shared_secret = shared_secret_verifier
        self._server_url = server_url.rstrip("/")
        # Maps access_token → refresh_token for paired revocation (Plan 02)
        self._token_pairs: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Client management (PROV-01, PROV-03)
    # ------------------------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        """Look up a registered client by ID."""
        return self._store.get_client(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        """Save SDK-provided client registration without re-generating IDs.

        Per PROV-03: the SDK's RegistrationHandler generates client_id and
        client_secret.  We call save_client() (not register_client()) so the
        store preserves the SDK-generated credentials.

        If the client was registered without scopes (e.g. ChatGPT DCR),
        assign the server's valid scopes so /authorize accepts scope=read.
        """
        if not client_info.scope:
            client_info.scope = "read"
        self._store.save_client(client_info)

    # ------------------------------------------------------------------
    # Authorization (PROV-04, D-01, D-03)
    # ------------------------------------------------------------------

    async def authorize(
        self,
        client: OAuthClientInformationFull,
        params: AuthorizationParams,
    ) -> str:
        """Build an absolute URL to the /login page with OAuth params.

        The SDK's AuthorizationHandler wraps the returned URL in a 302
        redirect.  All OAuth parameters are passed as query params so
        no server-side session state is needed (D-01).
        """
        query_params: dict[str, str] = {
            "client_id": client.client_id,
            "redirect_uri": str(params.redirect_uri),
            "code_challenge": params.code_challenge,
            "redirect_uri_provided_explicitly": str(
                params.redirect_uri_provided_explicitly
            ).lower(),
        }
        if params.state is not None:
            query_params["state"] = params.state
        if params.scopes:
            query_params["scope"] = " ".join(params.scopes)
        if params.resource is not None:
            query_params["resource"] = params.resource

        url = f"{self._server_url}/login?{urlencode(query_params)}"
        log.info("Authorize redirect for client %s → %s", client.client_id, url)
        return url

    # ------------------------------------------------------------------
    # Authorization code (PROV-08)
    # ------------------------------------------------------------------

    async def load_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: str,
    ) -> AuthorizationCode | None:
        """Load an authorization code from the store (with TTL check)."""
        return self._store.get_authorization_code(authorization_code)

    # ------------------------------------------------------------------
    # Token exchange — stubs for Plan 02
    # ------------------------------------------------------------------

    async def exchange_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: AuthorizationCode,
    ) -> OAuthToken:
        """Exchange auth code for tokens.  Code is single-use (deleted)."""
        # D-08: single-use — delete immediately
        self._store.delete_authorization_code(authorization_code.code)

        access = self._store.create_access_token(
            client_id=client.client_id,
            scopes=authorization_code.scopes,
            resource=authorization_code.resource,
        )
        refresh = self._store.create_refresh_token(
            client_id=client.client_id,
            scopes=authorization_code.scopes,
        )

        # PROV-07: track pair for revocation
        self._token_pairs[access.token] = refresh.token
        self._token_pairs[refresh.token] = access.token

        log.info("Exchanged auth code for tokens (client=%s)", client.client_id)
        return OAuthToken(
            access_token=access.token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL,
            scope=(
                " ".join(authorization_code.scopes)
                if authorization_code.scopes
                else None
            ),
            refresh_token=refresh.token,
        )

    # ------------------------------------------------------------------
    # Access token (PROV-02, D-04, D-05)
    # ------------------------------------------------------------------

    async def load_access_token(self, token: str) -> AccessToken | None:
        """Check shared secret first, then OAuth store (dual-auth).

        Fast path: shared-secret Bearer tokens (Claude Desktop) are verified
        via string comparison against MCP_API_KEY.  If that fails, fall back
        to the OAuth token store for ChatGPT tokens.
        """
        # D-04: shared secret first (fast string compare)
        result = await self._shared_secret.verify_token(token)
        if result is not None:
            return result
        # OAuth store fallback
        return self._store.get_access_token(token)

    # ------------------------------------------------------------------
    # Refresh token (PROV-01)
    # ------------------------------------------------------------------

    async def load_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: str,
    ) -> RefreshToken | None:
        """Load a refresh token from the store."""
        return self._store.get_refresh_token(refresh_token)

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        """Rotate tokens: revoke the old pair, issue a new pair.

        Args:
            client: The client presenting the refresh token.
            refresh_token: The stored refresh token being exchanged.
            scopes: Scopes for the new access token.  The SDK's token handler
                passes the scopes the client asked for, or the refresh token's
                own when it asked for none, after checking that they are a
                subset of the refresh token's.

        Returns:
            The new access and refresh tokens.
        """
        # D-07: revoke old pair
        old_access = self._token_pairs.pop(refresh_token.token, None)
        if old_access:
            self._store.revoke_access_token(old_access)
            self._token_pairs.pop(old_access, None)
        self._store.revoke_refresh_token(refresh_token.token)

        # Issue new pair.  The access token gets the requested scopes; the
        # refresh token keeps the scopes of the one it replaces (RFC 6749 §6).
        access = self._store.create_access_token(
            client_id=client.client_id,
            scopes=scopes,
        )
        new_refresh = self._store.create_refresh_token(
            client_id=client.client_id,
            scopes=refresh_token.scopes,
        )

        self._token_pairs[access.token] = new_refresh.token
        self._token_pairs[new_refresh.token] = access.token

        log.info("Rotated tokens for client %s", client.client_id)
        return OAuthToken(
            access_token=access.token,
            token_type="Bearer",
            expires_in=ACCESS_TOKEN_TTL,
            scope=(" ".join(scopes) if scopes else None),
            refresh_token=new_refresh.token,
        )

    # ------------------------------------------------------------------
    # Revocation — stub for Plan 02
    # ------------------------------------------------------------------

    async def revoke_token(
        self,
        token: AccessToken | RefreshToken,
    ) -> None:
        """Revoke token and its pair (bidirectional)."""
        if isinstance(token, AccessToken):
            self._store.revoke_access_token(token.token)
            paired = self._token_pairs.pop(token.token, None)
            if paired:
                self._store.revoke_refresh_token(paired)
                self._token_pairs.pop(paired, None)
        elif isinstance(token, RefreshToken):
            self._store.revoke_refresh_token(token.token)
            paired = self._token_pairs.pop(token.token, None)
            if paired:
                self._store.revoke_access_token(paired)
                self._token_pairs.pop(paired, None)
        log.info("Revoked token %s... and pair", token.token[:8])
