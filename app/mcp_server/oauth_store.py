"""In-memory OAuth token store with lazy TTL expiry."""

from __future__ import annotations

import logging
import secrets
import time

from mcp.server.auth.provider import AccessToken, AuthorizationCode, RefreshToken
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl

log = logging.getLogger(__name__)

# Default TTLs per D-03
AUTH_CODE_TTL = 600  # 10 minutes
ACCESS_TOKEN_TTL = 3600  # 1 hour
REFRESH_TOKEN_TTL = 86400  # 24 hours


class OAuthStore:
    """In-memory CRUD store for OAuth clients, codes, and tokens.

    Uses lazy TTL expiry: expired entries are removed on read, not by
    a background thread.  Safe for single-threaded async (CPython GIL + asyncio).
    """

    def __init__(self) -> None:
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: dict[str, AccessToken] = {}
        self._refresh_tokens: dict[str, RefreshToken] = {}

    # ------------------------------------------------------------------
    # Client CRUD (STORE-01)
    # ------------------------------------------------------------------

    def register_client(
        self,
        client_info: OAuthClientInformationFull,
    ) -> OAuthClientInformationFull:
        """Register a new OAuth client, generating client_id and client_secret."""
        client_id = secrets.token_urlsafe(16)
        client_secret = secrets.token_urlsafe(32)
        client = client_info.model_copy(
            update={
                "client_id": client_id,
                "client_secret": client_secret,
                "client_id_issued_at": int(time.time()),
                "client_secret_expires_at": None,
            },
        )
        self._clients[client_id] = client
        log.info("Registered client %s", client_id)
        return client

    def save_client(self, client: OAuthClientInformationFull) -> None:
        """Store a client registration as-is (no ID regeneration).

        Used by OAuthProvider when the SDK's RegistrationHandler has already
        generated client_id and client_secret.
        """
        self._clients[client.client_id] = client
        log.info("Saved client %s", client.client_id)

    def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        """Return a registered client by client_id, or None if not found."""
        return self._clients.get(client_id)

    def delete_client(self, client_id: str) -> None:
        """Remove a client registration.  No-op if not found."""
        self._clients.pop(client_id, None)

    # ------------------------------------------------------------------
    # Authorization Code CRUD (STORE-02)
    # ------------------------------------------------------------------

    def create_authorization_code(
        self,
        client_id: str,
        code_challenge: str,
        redirect_uri: str | AnyUrl,
        redirect_uri_provided_explicitly: bool,
        scopes: list[str],
        resource: str | None = None,
        ttl_seconds: int = AUTH_CODE_TTL,
    ) -> AuthorizationCode:
        """Create and store an authorization code with TTL-based expiry."""
        code = secrets.token_urlsafe(32)
        auth_code = AuthorizationCode(
            code=code,
            client_id=client_id,
            code_challenge=code_challenge,
            redirect_uri=redirect_uri,
            redirect_uri_provided_explicitly=redirect_uri_provided_explicitly,
            scopes=scopes,
            expires_at=time.time() + ttl_seconds,
            resource=resource,
        )
        self._auth_codes[code] = auth_code
        return auth_code

    def get_authorization_code(self, code: str) -> AuthorizationCode | None:
        """Return an authorization code, or None if not found or expired."""
        record = self._auth_codes.get(code)
        if record is None:
            return None
        if record.expires_at < time.time():
            del self._auth_codes[code]
            return None
        return record

    def delete_authorization_code(self, code: str) -> None:
        """Remove an authorization code.  No-op if not found."""
        self._auth_codes.pop(code, None)

    # ------------------------------------------------------------------
    # Access Token CRUD (STORE-03)
    # ------------------------------------------------------------------

    def create_access_token(
        self,
        client_id: str,
        scopes: list[str],
        resource: str | None = None,
        ttl_seconds: int = ACCESS_TOKEN_TTL,
    ) -> AccessToken:
        """Create and store an access token with TTL-based expiry."""
        token_str = secrets.token_urlsafe(32)
        access_token = AccessToken(
            token=token_str,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(time.time()) + ttl_seconds,
            resource=resource,
        )
        self._access_tokens[token_str] = access_token
        return access_token

    def get_access_token(self, token: str) -> AccessToken | None:
        """Return an access token, or None if not found or expired."""
        record = self._access_tokens.get(token)
        if record is None:
            return None
        if record.expires_at is not None and record.expires_at < time.time():
            del self._access_tokens[token]
            return None
        return record

    def revoke_access_token(self, token: str) -> None:
        """Remove an access token.  No-op if not found."""
        self._access_tokens.pop(token, None)

    # ------------------------------------------------------------------
    # Refresh Token CRUD (STORE-04)
    # ------------------------------------------------------------------

    def create_refresh_token(
        self,
        client_id: str,
        scopes: list[str],
        ttl_seconds: int = REFRESH_TOKEN_TTL,
    ) -> RefreshToken:
        """Create and store a refresh token with TTL-based expiry."""
        token_str = secrets.token_urlsafe(32)
        refresh_token = RefreshToken(
            token=token_str,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(time.time()) + ttl_seconds,
        )
        self._refresh_tokens[token_str] = refresh_token
        return refresh_token

    def get_refresh_token(self, token: str) -> RefreshToken | None:
        """Return a refresh token, or None if not found or expired."""
        record = self._refresh_tokens.get(token)
        if record is None:
            return None
        if record.expires_at is not None and record.expires_at < time.time():
            del self._refresh_tokens[token]
            return None
        return record

    def revoke_refresh_token(self, token: str) -> None:
        """Remove a refresh token.  No-op if not found."""
        self._refresh_tokens.pop(token, None)
