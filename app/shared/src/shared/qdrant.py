"""Qdrant client — vector storage and semantic search for emails."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import UnexpectedResponse
from qdrant_client.models import (
    DatetimeRange,
    Direction,
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    MatchText,
    MatchValue,
    OrderBy,
    PayloadSchemaType,
    PointStruct,
    TextIndexParams,
    TokenizerType,
    VectorParams,
)

from shared.models import EmailRecord

log = logging.getLogger(__name__)

DEFAULT_COLLECTION = "emails"
DEFAULT_VECTOR_SIZE = 1536
DEFAULT_SCORE_THRESHOLD = 0.3


class QdrantEmailClient:
    """Qdrant wrapper for email vector storage and search."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6333,
        collection_name: str = DEFAULT_COLLECTION,
        vector_size: int = DEFAULT_VECTOR_SIZE,
    ) -> None:
        self._client = QdrantClient(host=host, port=port)
        self.collection_name = collection_name
        self.vector_size = vector_size

    def ensure_collection(self) -> None:
        """Create collection and payload indexes if they don't exist."""
        collections = [c.name for c in self._client.get_collections().collections]

        if self.collection_name not in collections:
            self._client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=self.vector_size,
                    distance=Distance.COSINE,
                ),
            )
            log.info("Created collection '%s'", self.collection_name)

        # Create payload indexes (idempotent)
        indexes = {
            "date": PayloadSchemaType.DATETIME,
            "account_id": PayloadSchemaType.KEYWORD,
            "from": PayloadSchemaType.KEYWORD,
            "thread_id": PayloadSchemaType.KEYWORD,
            "message_id": PayloadSchemaType.KEYWORD,
        }
        for field, schema_type in indexes.items():
            try:
                self._client.create_payload_index(
                    collection_name=self.collection_name,
                    field_name=field,
                    field_schema=schema_type,
                )
            except UnexpectedResponse:
                pass  # Index already exists

        # Full-text indexes for hybrid search (Phase 14)
        text_index_config = TextIndexParams(
            type="text",
            tokenizer=TokenizerType.WORD,
            min_token_len=2,
            lowercase=True,
        )
        for field in ("from", "subject", "to"):
            try:
                self._client.create_payload_index(
                    collection_name=self.collection_name,
                    field_name=field,
                    field_schema=text_index_config,
                )
            except UnexpectedResponse:
                pass  # Index already exists

    @staticmethod
    def point_id(message_id: str) -> str:
        """Deterministic UUID5 from Message-ID (ADR-008)."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, message_id))

    def batch_check_indexed(self, message_ids: list[str]) -> set[str]:
        """Check which message_ids are already indexed (ADR-011)."""
        if not message_ids:
            return set()

        results, _ = self._client.scroll(
            collection_name=self.collection_name,
            scroll_filter=Filter(
                must=[
                    FieldCondition(
                        key="message_id",
                        match=MatchAny(any=message_ids),
                    )
                ]
            ),
            limit=len(message_ids),
            with_payload=["message_id"],
            with_vectors=False,
        )
        return {p.payload["message_id"] for p in results if p.payload}

    def upsert_batch(
        self, emails: list[EmailRecord], vectors: list[list[float]]
    ) -> None:
        """Upsert emails with their vectors into Qdrant."""
        points = [
            PointStruct(
                id=self.point_id(email.message_id),
                vector=vector,
                payload=email.to_qdrant_payload(),
            )
            for email, vector in zip(emails, vectors)
        ]
        self._client.upsert(
            collection_name=self.collection_name,
            points=points,
        )
        log.info("Upserted %d points", len(points))

    def search(
        self,
        query_vector: list[float],
        accounts: list[str] | None = None,
        sender: str | None = None,
        recipient: str | None = None,
        limit: int = 10,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
    ) -> list[tuple[dict, float]]:
        """Semantic search for emails (ADR-015: threshold 0.3)."""
        conditions = []
        if accounts:
            conditions.append(
                FieldCondition(key="account_id", match=MatchAny(any=accounts))
            )
        if sender:
            conditions.append(
                FieldCondition(key="from", match=MatchText(text=sender))
            )
        if recipient:
            conditions.append(
                FieldCondition(key="to", match=MatchText(text=recipient))
            )

        query_filter = Filter(must=conditions) if conditions else None

        results = self._client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=query_filter,
            limit=min(limit, 20),
            score_threshold=score_threshold,
            with_payload=True,
        )
        return [(p.payload, p.score) for p in results.points if p.payload]

    def metadata_search(
        self,
        text: str,
        accounts: list[str] | None = None,
        sender: str | None = None,
        recipient: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        """Full-text search across from, to, and subject fields."""
        text_conditions = [
            FieldCondition(key="from", match=MatchText(text=text)),
            FieldCondition(key="subject", match=MatchText(text=text)),
            FieldCondition(key="to", match=MatchText(text=text)),
        ]

        must_conditions: list[FieldCondition] = []
        if accounts:
            must_conditions.append(
                FieldCondition(key="account_id", match=MatchAny(any=accounts))
            )
        if sender:
            must_conditions.append(
                FieldCondition(key="from", match=MatchText(text=sender))
            )
        if recipient:
            must_conditions.append(
                FieldCondition(key="to", match=MatchText(text=recipient))
            )

        scroll_filter = Filter(
            must=must_conditions or None,
            should=text_conditions,
        )

        results, _ = self._client.scroll(
            collection_name=self.collection_name,
            scroll_filter=scroll_filter,
            limit=min(limit, 50),
            order_by=OrderBy(key="date", direction=Direction.DESC),
            with_payload=True,
            with_vectors=False,
        )
        return [p.payload for p in results if p.payload]

    def get_recent(
        self,
        accounts: list[str] | None = None,
        days: int = 7,
        sender: str | None = None,
        recipient: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """Get recent emails sorted by date descending."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

        conditions = [
            FieldCondition(
                key="date",
                range=DatetimeRange(gte=cutoff),
            )
        ]
        if accounts:
            conditions.append(
                FieldCondition(key="account_id", match=MatchAny(any=accounts))
            )
        if sender:
            conditions.append(
                FieldCondition(key="from", match=MatchText(text=sender))
            )
        if recipient:
            conditions.append(
                FieldCondition(key="to", match=MatchText(text=recipient))
            )

        results, _ = self._client.scroll(
            collection_name=self.collection_name,
            scroll_filter=Filter(must=conditions),
            limit=limit,
            order_by=OrderBy(key="date", direction=Direction.DESC),
            with_payload=True,
            with_vectors=False,
        )
        return [p.payload for p in results if p.payload]

    def get_thread_message_ids(self, thread_id: str) -> list[str]:
        """Get all message_ids for a thread (fallback for ADR-010)."""
        results, _ = self._client.scroll(
            collection_name=self.collection_name,
            scroll_filter=Filter(
                must=[
                    FieldCondition(
                        key="thread_id",
                        match=MatchValue(value=thread_id),
                    )
                ]
            ),
            limit=100,
            with_payload=["message_id"],
            with_vectors=False,
        )
        return [p.payload["message_id"] for p in results if p.payload]

    def delete_points(self, message_ids: list[str]) -> None:
        """Delete points by message_id (for reconciliation per ADR-012)."""
        if not message_ids:
            return
        point_ids = [self.point_id(mid) for mid in message_ids]
        self._client.delete(
            collection_name=self.collection_name,
            points_selector=point_ids,
        )
        log.info("Deleted %d points", len(point_ids))

    def get_recent_point_message_ids(
        self, account_id: str, days: int = 7
    ) -> list[str]:
        """Get message_ids of points indexed in last N days (for reconciliation)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        results, _ = self._client.scroll(
            collection_name=self.collection_name,
            scroll_filter=Filter(
                must=[
                    FieldCondition(key="account_id", match=MatchValue(value=account_id)),
                    FieldCondition(key="date", range=DatetimeRange(gte=cutoff)),
                ]
            ),
            limit=10000,
            with_payload=["message_id"],
            with_vectors=False,
        )
        return [p.payload["message_id"] for p in results if p.payload]
