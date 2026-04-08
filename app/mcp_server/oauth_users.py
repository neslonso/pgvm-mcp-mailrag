"""OAuth user management -- JSON file loading and bcrypt authentication."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

import bcrypt

log = logging.getLogger(__name__)

DEFAULT_USERS_FILE = "/app/oauth_users.json"

# Pre-computed dummy hash for constant-time rejection of unknown users.
# Generated once at import time; the actual password is irrelevant.  (D-13)
_DUMMY_HASH = bcrypt.hashpw(b"dummy-never-used", bcrypt.gensalt(rounds=12))


class OAuthUsers:
    """Load users from JSON file and authenticate against bcrypt hashes.

    Usernames are case-insensitive (lowercased on lookup).
    File is reloaded on each authenticate() call (D-07).
    """

    def __init__(self, users_file: str | None = None) -> None:
        self._users_file = Path(
            users_file or os.getenv("OAUTH_USERS_FILE", DEFAULT_USERS_FILE)
        )

    def authenticate(self, username: str, password: str) -> bool:
        """Verify username/password against the JSON user file.

        Returns True if credentials are valid, False otherwise.
        Reloads the file on each call (D-07).
        """
        # D-12: Reject empty/None passwords immediately
        if not password:
            return False

        users = self._load_users()
        if users is None:
            return False

        # Case-insensitive username lookup (D-10)
        username_lower = username.lower()
        user = users.get(username_lower)

        if user is None:
            # D-13: Constant-time dummy comparison for unknown users
            sha_hex = hashlib.sha256(password.encode()).hexdigest()
            bcrypt.checkpw(sha_hex.encode(), _DUMMY_HASH)
            return False

        # D-11: Check enabled flag
        if not user.get("enabled", True):
            log.warning("Disabled user attempted auth: %s", username)
            return False

        # D-03: SHA-256 pre-hash before bcrypt
        sha_hex = hashlib.sha256(password.encode()).hexdigest()
        stored_hash = user.get("password_hash", "")
        if not stored_hash:
            return False

        return bcrypt.checkpw(sha_hex.encode(), stored_hash.encode())

    def _load_users(self) -> dict | None:
        """Load and parse the users JSON file.

        Returns dict keyed by lowercase username, or None on error.
        """
        if not self._users_file.exists():
            # D-08: Missing file -> log warning, return None
            log.warning("Users file not found: %s", self._users_file)
            return None

        try:
            raw = self._users_file.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (json.JSONDecodeError, OSError) as exc:
            # D-09: Malformed JSON -> log error, return None
            log.error("Failed to load users file %s: %s", self._users_file, exc)
            return None

        if not isinstance(data, dict):
            log.error("Users file must be a JSON object: %s", self._users_file)
            return None

        # Normalize keys to lowercase for case-insensitive lookup
        return {k.lower(): v for k, v in data.items()}
