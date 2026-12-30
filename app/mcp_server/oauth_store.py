"""OAuth store: codes and tokens in memory, signed-in clients also on disk."""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from mcp.server.auth.provider import AccessToken, AuthorizationCode, RefreshToken
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl, BaseModel

log = logging.getLogger(__name__)

# Default TTLs per D-03
AUTH_CODE_TTL = 600  # 10 minutes
ACCESS_TOKEN_TTL = 3600  # 1 hour
REFRESH_TOKEN_TTL = 86400  # 24 hours

# Per ADR-029: a saved client is dropped after this many days without a token
CLIENT_IDLE_DAYS = 365


class _SavedClient(BaseModel):
    """A client kept across restarts, with the dates that decide how long."""

    client: OAuthClientInformationFull
    signed_in: date
    last_token: date | None = None

    @property
    def last_used(self) -> date:
        """The day of the last token, or of the sign-in if there was none."""
        return self.last_token or self.signed_in


def _today() -> date:
    """Return the current UTC date, read from the same clock as the TTLs."""
    return datetime.fromtimestamp(time.time(), tz=timezone.utc).date()


class OAuthStore:
    """CRUD store for OAuth clients, codes, and tokens.

    Codes and tokens live in memory only.  A client lives in memory until
    someone signs in through it; from then on it is also written to
    ``clients_file`` and loaded again at start (ADR-029).

    Uses lazy expiry: expired entries are removed on read, not by
    a background thread.  Safe for single-threaded async (CPython GIL + asyncio).
    """

    def __init__(self, clients_file: str | None = None) -> None:
        """Create the store.

        Args:
            clients_file: Where signed-in clients are kept.  None keeps
                everything in memory.
        """
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._saved_clients: dict[str, _SavedClient] = {}
        self._clients_file = Path(clients_file) if clients_file else None
        self._temp_file = Path(f"{clients_file}.tmp") if clients_file else None
        # Set when the file did not load whole: it is then never written over
        self._file_left_as_is = False
        self._write_failed = False
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: dict[str, AccessToken] = {}
        self._refresh_tokens: dict[str, RefreshToken] = {}
        self._load_clients()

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
        log.info("Stored client %s", client.client_id)

    def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        """Return a registered client by client_id, or None if not found.

        A saved client that went unused for CLIENT_IDLE_DAYS is dropped here.
        """
        saved = self._saved_clients.get(client_id)
        if saved is not None and self._is_idle(saved):
            # Writing sweeps every idle client out of memory and of the file
            self._write_clients()
        return self._clients.get(client_id)

    def delete_client(self, client_id: str) -> None:
        """Remove a client registration.  No-op if not found."""
        self._clients.pop(client_id, None)
        if self._saved_clients.pop(client_id, None) is not None:
            self._write_clients()

    def record_sign_in(self, client_id: str) -> None:
        """Keep a client across restarts from its first sign-in (ADR-029).

        Until someone signs in through it, a client lives in memory only, so
        a registration that nobody vouched for with a password is never
        written to disk.  No-op without a clients file, and for an unknown
        or already saved client.
        """
        client = self._clients.get(client_id)
        if (
            self._clients_file is None
            or client is None
            or client_id in self._saved_clients
        ):
            return
        self._saved_clients[client_id] = _SavedClient(
            client=client,
            signed_in=_today(),
        )
        if self._write_clients():
            log.info("Client kept across restarts client=%s", client_id)
        else:
            log.warning("Client not kept across restarts client=%s", client_id)

    def _record_token(self, client_id: str) -> None:
        """Note that a saved client was issued a token today (ADR-029)."""
        saved = self._saved_clients.get(client_id)
        if saved is None:
            return
        today = _today()
        # Only forwards: a clock set back must not make the client look idle
        if saved.last_token is None or saved.last_token < today:
            saved.last_token = today
        elif not self._write_failed:
            return
        self._write_clients()

    @staticmethod
    def _is_idle(saved: _SavedClient) -> bool:
        """Tell whether a saved client went CLIENT_IDLE_DAYS without a token."""
        return saved.last_used < _today() - timedelta(days=CLIENT_IDLE_DAYS)

    def _drop_idle_clients(self) -> int:
        """Forget every saved client that is idle.  Returns how many."""
        idle = [
            client_id
            for client_id, saved in self._saved_clients.items()
            if self._is_idle(saved)
        ]
        for client_id in idle:
            saved = self._saved_clients.pop(client_id)
            self._clients.pop(client_id, None)
            log.info(
                "Dropped idle client client=%s last_used=%s",
                client_id,
                saved.last_used,
            )
        return len(idle)

    def _load_clients(self) -> None:
        """Read the saved clients.  A missing or bad file never stops the server.

        A file that does not load whole is left as it is and is not written
        again until the next start, so nothing replaces what it holds.
        """
        if self._clients_file is None:
            return
        self._remove_temp_file()
        try:
            # utf-8-sig: an editor may have put a byte order mark in the file
            text = self._clients_file.read_text(encoding="utf-8-sig")
            entries = json.loads(text)["clients"] if text.strip() else []
            if not isinstance(entries, list):
                raise TypeError("'clients' is not a list")
        except (FileNotFoundError, NotADirectoryError):
            log.info("No saved clients yet path=%s", self._clients_file)
            return
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            self._leave_file_as_is(f"error={type(exc).__name__}")
            return

        skipped = 0
        for entry in entries:
            try:
                saved = _SavedClient.model_validate(entry)
                # An entry that cannot be written back would fail every write
                saved.model_dump(mode="json")
            except (ValueError, RecursionError):
                # The entry is not logged: it can hold a client secret
                skipped += 1
                continue
            client_id = saved.client.client_id
            # A second entry for a client is a mistake made editing the file
            if not client_id or client_id in self._saved_clients:
                skipped += 1
                continue
            self._saved_clients[client_id] = saved
            self._clients[client_id] = saved.client
        if skipped:
            self._leave_file_as_is(f"skipped={skipped}")

        if self._drop_idle_clients():
            self._write_clients()
        log.info(
            "Loaded saved clients count=%d path=%s",
            len(self._saved_clients),
            self._clients_file,
        )

    def _leave_file_as_is(self, reason: str) -> None:
        """Stop writing the clients file, because it did not load whole."""
        self._file_left_as_is = True
        log.error(
            "Clients file did not load whole: left as it is, and no client "
            "is saved until it is repaired or removed and the server "
            "restarted path=%s %s",
            self._clients_file,
            reason,
        )

    def _remove_temp_file(self) -> None:
        """Remove what a failed or interrupted write left behind."""
        try:
            self._temp_file.unlink(missing_ok=True)
        except OSError:
            pass

    def _write_clients(self) -> bool:
        """Rewrite the clients file through a temporary file and a rename.

        Nothing is written without a clients file, or to a file that did
        not load whole.  A failed write is logged and nothing else: the
        clients stay in memory, and the next token issued to a saved
        client tries again.

        Returns:
            Whether the file now holds the saved clients.
        """
        if self._clients_file is None:
            return False
        self._drop_idle_clients()
        if self._file_left_as_is:
            return False
        try:
            payload = {
                "clients": [
                    saved.model_dump(mode="json")
                    for saved in self._saved_clients.values()
                ],
            }
            self._clients_file.parent.mkdir(parents=True, exist_ok=True)
            self._remove_temp_file()
            # The file can hold client secrets: readable by the owner only.
            # O_EXCL: never write through something left at that path
            descriptor = os.open(
                self._temp_file,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.flush()
                os.fsync(descriptor)
            os.replace(self._temp_file, self._clients_file)
        except (OSError, ValueError, RecursionError) as exc:
            # Only an OSError is logged whole: the others can quote a client
            log.error(
                "Could not write clients file path=%s error=%s",
                self._clients_file,
                exc if isinstance(exc, OSError) else type(exc).__name__,
            )
            self._remove_temp_file()
            self._write_failed = True
            return False
        if self._write_failed:
            log.info(
                "Clients file written after a failed write count=%d path=%s",
                len(self._saved_clients),
                self._clients_file,
            )
        self._write_failed = False
        return True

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
        self._record_token(client_id)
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
