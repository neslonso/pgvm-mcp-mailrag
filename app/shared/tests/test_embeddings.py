"""Tests for shared.embeddings — embedding input construction."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from shared.embeddings import EmbeddingClient, _build_embedding_input
from shared.models import EmailRecord


def _make_email(**overrides):
    defaults = dict(
        message_id="<test@ex.com>",
        uid=1,
        account_id="soporte",
        date=datetime(2026, 3, 15, 10, 0, tzinfo=timezone.utc),
        subject="Invoice Question",
        from_="client@example.com",
        to=["soporte@example.com"],
        thread_id="<test@ex.com>",
        body_plain="Hello, I have a question about invoice #123.\n> Previous message",
    )
    defaults.update(overrides)
    return EmailRecord(**defaults)


class TestBuildEmbeddingInput:
    def test_includes_metadata(self):
        email = _make_email()
        text = _build_embedding_input(email)
        assert "Account: soporte" in text
        assert "Subject: Invoice Question" in text
        assert "From: client@example.com" in text
        assert "2026-03-15" in text

    def test_cleans_body(self):
        email = _make_email()
        text = _build_embedding_input(email)
        # Quoted lines should be stripped by clean_body
        assert "> Previous message" not in text
        assert "question about invoice" in text

    def test_truncates_long_body(self):
        email = _make_email(body_plain="A" * 10000)
        text = _build_embedding_input(email)
        # Body should be truncated to 6000 chars (plus metadata header)
        body_part = text.split("\n\n", 1)[1]
        assert len(body_part) <= 6000


class TestEmbeddingClient:
    @patch("shared.embeddings.OpenAI")
    def test_embed_query(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        fake_embedding = [0.1] * 1536
        mock_response = MagicMock()
        mock_item = MagicMock()
        mock_item.embedding = fake_embedding
        mock_response.data = [mock_item]
        mock_client.embeddings.create.return_value = mock_response

        client = EmbeddingClient(api_key="test-key")
        result = client.embed_query("test query")

        assert len(result) == 1536
        mock_client.embeddings.create.assert_called_once()

    @patch("shared.embeddings.OpenAI")
    def test_embed_batch_splits(self, mock_openai_cls):
        mock_client = MagicMock()
        mock_openai_cls.return_value = mock_client

        fake_embedding = [0.1] * 1536

        def mock_create(**kwargs):
            n = len(kwargs["input"])
            mock_item = MagicMock()
            mock_item.embedding = fake_embedding
            mock_response = MagicMock()
            mock_response.data = [mock_item] * n
            return mock_response

        mock_client.embeddings.create.side_effect = mock_create

        client = EmbeddingClient(api_key="test-key")
        emails = [_make_email() for _ in range(150)]
        result = client.embed_batch(emails)

        assert len(result) == 150
        # Should have been called twice: 100 + 50
        assert mock_client.embeddings.create.call_count == 2
