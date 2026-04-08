"""OpenAI embeddings client — embed emails and queries."""

from __future__ import annotations

import logging
import time

from openai import OpenAI

from shared.imap_client import clean_body
from shared.models import EmailRecord

log = logging.getLogger(__name__)

DEFAULT_MODEL = "text-embedding-3-small"
VECTOR_DIMS = 1536
MAX_BATCH_SIZE = 100  # OpenAI API limit per call
MAX_RETRIES = 3
MAX_BODY_CHARS = 6000


class EmbeddingClient:
    """OpenAI embeddings wrapper for emails and queries."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        self._client = OpenAI(api_key=api_key)
        self.model = model

    def embed_email(self, email: EmailRecord) -> list[float]:
        """Embed a single email record."""
        text = _build_embedding_input(email)
        return self._embed_texts([text])[0]

    def embed_query(self, query: str) -> list[float]:
        """Embed a search query."""
        return self._embed_texts([query.strip()])[0]

    def embed_batch(self, emails: list[EmailRecord]) -> list[list[float]]:
        """Embed a batch of emails. Splits into sub-batches of ≤100."""
        texts = [_build_embedding_input(e) for e in emails]
        all_vectors: list[list[float]] = []

        for i in range(0, len(texts), MAX_BATCH_SIZE):
            sub_batch = texts[i : i + MAX_BATCH_SIZE]
            vectors = self._embed_texts(sub_batch)
            all_vectors.extend(vectors)

        return all_vectors

    def _embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Call OpenAI API with retry logic."""
        for attempt in range(MAX_RETRIES):
            try:
                response = self._client.embeddings.create(
                    input=texts,
                    model=self.model,
                )
                return [item.embedding for item in response.data]
            except Exception as exc:
                if attempt < MAX_RETRIES - 1:
                    wait = 2**attempt
                    log.warning(
                        "OpenAI API error (attempt %d/%d), retrying in %ds: %s",
                        attempt + 1,
                        MAX_RETRIES,
                        wait,
                        exc,
                    )
                    time.sleep(wait)
                else:
                    raise


def _build_embedding_input(email: EmailRecord) -> str:
    """Build the text input for embedding an email per ADR-006."""
    cleaned = clean_body(email.body_plain)[:MAX_BODY_CHARS]
    return (
        f"Account: {email.account_id}\n"
        f"Subject: {email.subject}\n"
        f"From: {email.from_}\n"
        f"Date: {email.date.isoformat()}\n"
        f"\n{cleaned}"
    )
