"""Unit tests for OAuthUsers JSON loading and bcrypt authentication."""

from __future__ import annotations

import hashlib
import json

import bcrypt

from oauth_users import OAuthUsers


def _make_hash(password: str, rounds: int = 4) -> str:
    """Apply SHA-256 pre-hash + bcrypt pipeline (low rounds for test speed)."""
    sha_hex = hashlib.sha256(password.encode()).hexdigest()
    return bcrypt.hashpw(sha_hex.encode(), bcrypt.gensalt(rounds=rounds)).decode()


def _write_users(tmp_path, users: dict) -> str:
    """Write a users JSON file and return its path."""
    path = tmp_path / "oauth_users.json"
    path.write_text(json.dumps(users), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# USER-01: User Loading
# ---------------------------------------------------------------------------


class TestUserLoading:
    """Tests for JSON file loading and parsing."""

    def test_load_valid_users_file(self, tmp_path) -> None:
        """Create tmp JSON with 2 users, verify authenticate returns True for valid creds."""
        pw_hash = _make_hash("correctpassword")
        pw_hash2 = _make_hash("otherpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": True},
            "reader": {"password_hash": pw_hash2, "enabled": True},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("admin", "correctpassword") is True
        assert users.authenticate("reader", "otherpassword") is True

    def test_missing_file_returns_false(self, tmp_path) -> None:
        """OAuthUsers with nonexistent path, authenticate returns False."""
        users = OAuthUsers(users_file=str(tmp_path / "nonexistent.json"))
        assert users.authenticate("admin", "password") is False

    def test_malformed_json_returns_false(self, tmp_path) -> None:
        """Write invalid JSON to file, authenticate returns False."""
        path = tmp_path / "oauth_users.json"
        path.write_text("{not valid json!!!", encoding="utf-8")
        users = OAuthUsers(users_file=str(path))
        assert users.authenticate("admin", "password") is False

    def test_non_dict_json_returns_false(self, tmp_path) -> None:
        """Write a JSON array to file, authenticate returns False."""
        path = tmp_path / "oauth_users.json"
        path.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
        users = OAuthUsers(users_file=str(path))
        assert users.authenticate("admin", "password") is False


# ---------------------------------------------------------------------------
# USER-02: Authentication
# ---------------------------------------------------------------------------


class TestAuthentication:
    """Tests for credential verification."""

    def test_valid_credentials(self, tmp_path) -> None:
        """authenticate('admin', 'correctpassword') returns True."""
        pw_hash = _make_hash("correctpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": True},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("admin", "correctpassword") is True

    def test_invalid_password(self, tmp_path) -> None:
        """authenticate('admin', 'wrongpassword') returns False."""
        pw_hash = _make_hash("correctpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": True},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("admin", "wrongpassword") is False

    def test_empty_password_rejected(self, tmp_path) -> None:
        """authenticate('admin', '') returns False immediately (D-12)."""
        pw_hash = _make_hash("correctpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": True},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("admin", "") is False

    def test_disabled_user_rejected(self, tmp_path) -> None:
        """User with enabled=false, authenticate returns False (D-11)."""
        pw_hash = _make_hash("correctpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": False},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("admin", "correctpassword") is False

    def test_case_insensitive_username(self, tmp_path) -> None:
        """authenticate('Admin', pw) same as authenticate('admin', pw) (D-10)."""
        pw_hash = _make_hash("correctpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": True},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("Admin", "correctpassword") is True
        assert users.authenticate("ADMIN", "correctpassword") is True
        assert users.authenticate("admin", "correctpassword") is True


# ---------------------------------------------------------------------------
# USER-02: Timing Safety
# ---------------------------------------------------------------------------


class TestTimingSafety:
    """Tests for constant-time rejection of unknown users."""

    def test_unknown_user_runs_bcrypt(self, tmp_path, monkeypatch) -> None:
        """authenticate('nonexistent', 'pw') still calls bcrypt.checkpw (D-13)."""
        pw_hash = _make_hash("correctpassword")
        path = _write_users(tmp_path, {
            "admin": {"password_hash": pw_hash, "enabled": True},
        })
        users = OAuthUsers(users_file=path)

        # Track whether bcrypt.checkpw was called
        checkpw_calls = []
        original_checkpw = bcrypt.checkpw

        def tracking_checkpw(pw, hashed):
            checkpw_calls.append(True)
            return original_checkpw(pw, hashed)

        monkeypatch.setattr(bcrypt, "checkpw", tracking_checkpw)

        result = users.authenticate("nonexistent", "somepassword")
        assert result is False
        assert len(checkpw_calls) == 1, "bcrypt.checkpw must be called for unknown users"


# ---------------------------------------------------------------------------
# USER-03: Configuration
# ---------------------------------------------------------------------------


class TestConfiguration:
    """Tests for OAUTH_USERS_FILE env var and file reload behavior."""

    def test_env_var_overrides_default(self, tmp_path, monkeypatch) -> None:
        """Set OAUTH_USERS_FILE env var, verify it is used."""
        pw_hash = _make_hash("envpassword")
        path = _write_users(tmp_path, {
            "envuser": {"password_hash": pw_hash, "enabled": True},
        })
        monkeypatch.setenv("OAUTH_USERS_FILE", path)
        users = OAuthUsers()  # No explicit path -- should use env var
        assert users.authenticate("envuser", "envpassword") is True

    def test_constructor_path_overrides_env(self, tmp_path, monkeypatch) -> None:
        """Pass explicit path to constructor, verify it takes precedence."""
        pw_hash = _make_hash("constructorpw")
        constructor_path = _write_users(tmp_path, {
            "constructoruser": {"password_hash": pw_hash, "enabled": True},
        })

        # Set env var to a different (nonexistent) path
        monkeypatch.setenv("OAUTH_USERS_FILE", str(tmp_path / "wrong.json"))

        users = OAuthUsers(users_file=constructor_path)
        assert users.authenticate("constructoruser", "constructorpw") is True

    def test_file_reload_on_each_call(self, tmp_path) -> None:
        """Modify file between two authenticate() calls, second call sees the change (D-07)."""
        pw_hash = _make_hash("password1")
        path = _write_users(tmp_path, {
            "user1": {"password_hash": pw_hash, "enabled": True},
        })
        users = OAuthUsers(users_file=path)
        assert users.authenticate("user1", "password1") is True

        # Now rewrite the file with a different user
        pw_hash2 = _make_hash("password2")
        _write_users(tmp_path, {
            "user2": {"password_hash": pw_hash2, "enabled": True},
        })
        # user1 should no longer work, user2 should
        assert users.authenticate("user1", "password1") is False
        assert users.authenticate("user2", "password2") is True
