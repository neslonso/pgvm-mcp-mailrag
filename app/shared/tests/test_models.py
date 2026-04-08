"""Tests for shared.models — AccountConfig, EmailRecord, compute_thread_id."""

from datetime import datetime, timezone

import pytest

from shared.models import AccountConfig, EmailRecord, compute_thread_id


# --- AccountConfig ---


class TestAccountConfig:
    def test_basic_creation(self):
        cfg = AccountConfig(
            id="soporte",
            host="mail.example.com",
            user="soporte@example.com",
            password="secret",
        )
        assert cfg.id == "soporte"
        assert cfg.port == 993
        assert cfg.mailboxes == ["INBOX"]
        assert cfg.password.get_secret_value() == "secret"

    def test_multiple_mailboxes(self):
        cfg = AccountConfig(
            id="ventas",
            host="mail.example.com",
            user="ventas@example.com",
            password="secret",
            mailboxes=["INBOX", "Sent"],
        )
        assert cfg.mailboxes == ["INBOX", "Sent"]

    def test_id_validation_rejects_spaces(self):
        with pytest.raises(ValueError, match="alphanumeric"):
            AccountConfig(
                id="bad id",
                host="mail.example.com",
                user="u@example.com",
                password="s",
            )

    def test_id_validation_rejects_special_chars(self):
        with pytest.raises(ValueError, match="alphanumeric"):
            AccountConfig(
                id="bad@id",
                host="mail.example.com",
                user="u@example.com",
                password="s",
            )

    def test_id_allows_hyphens(self):
        cfg = AccountConfig(
            id="my-account-1",
            host="mail.example.com",
            user="u@example.com",
            password="s",
        )
        assert cfg.id == "my-account-1"

    def test_parse_from_json(self):
        import json

        raw = '[{"id":"test","host":"h","user":"u","password":"p"}]'
        accounts = [AccountConfig(**a) for a in json.loads(raw)]
        assert len(accounts) == 1
        assert accounts[0].id == "test"


# --- EmailRecord ---


class TestEmailRecord:
    def _make_record(self, **overrides):
        defaults = dict(
            message_id="<abc@example.com>",
            uid=42,
            account_id="soporte",
            date=datetime(2026, 3, 15, 10, 30, tzinfo=timezone.utc),
            subject="Test Subject",
            from_="sender@example.com",
            to=["recipient@example.com"],
            thread_id="<abc@example.com>",
            body_plain="Hello world. This is the body.",
        )
        defaults.update(overrides)
        return EmailRecord(**defaults)

    def test_basic_creation(self):
        rec = self._make_record()
        assert rec.message_id == "<abc@example.com>"
        assert rec.from_ == "sender@example.com"
        assert rec.cc == []
        assert rec.has_attachments is False

    def test_body_preview_auto_generated(self):
        body = "A" * 1000
        rec = self._make_record(body_plain=body)
        assert len(rec.body_preview) == 500
        assert rec.body_preview == "A" * 500

    def test_body_preview_normalizes_whitespace(self):
        rec = self._make_record(body_plain="hello\n\n  world\t\ttab")
        assert rec.body_preview == "hello world tab"

    def test_body_preview_not_overwritten_if_provided(self):
        rec = self._make_record(body_plain="full body", body_preview="custom")
        assert rec.body_preview == "custom"

    def test_to_qdrant_payload_excludes_body_plain(self):
        rec = self._make_record()
        payload = rec.to_qdrant_payload()
        assert "body_plain" not in payload

    def test_to_qdrant_payload_from_key(self):
        rec = self._make_record()
        payload = rec.to_qdrant_payload()
        assert "from" in payload
        assert "from_" not in payload
        assert payload["from"] == "sender@example.com"

    def test_to_qdrant_payload_date_is_iso_string(self):
        rec = self._make_record()
        payload = rec.to_qdrant_payload()
        assert isinstance(payload["date"], str)
        assert "2026-03-15" in payload["date"]

    def test_to_qdrant_payload_excludes_references(self):
        rec = self._make_record(references=["<root@example.com>"])
        payload = rec.to_qdrant_payload()
        assert "references" not in payload


# --- compute_thread_id ---


class TestComputeThreadId:
    def test_references_first_element(self):
        tid = compute_thread_id(
            message_id="<self@ex.com>",
            references=["<root@ex.com>", "<mid@ex.com>"],
            in_reply_to="<mid@ex.com>",
        )
        assert tid == "<root@ex.com>"

    def test_falls_back_to_in_reply_to(self):
        tid = compute_thread_id(
            message_id="<self@ex.com>",
            references=[],
            in_reply_to="<parent@ex.com>",
        )
        assert tid == "<parent@ex.com>"

    def test_falls_back_to_self(self):
        tid = compute_thread_id(message_id="<self@ex.com>")
        assert tid == "<self@ex.com>"

    def test_none_references_falls_back(self):
        tid = compute_thread_id(
            message_id="<self@ex.com>",
            references=None,
            in_reply_to="<parent@ex.com>",
        )
        assert tid == "<parent@ex.com>"
