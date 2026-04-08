"""MCP tool definitions — search_emails, get_thread, get_recent_emails."""

from __future__ import annotations

import json
import logging
import os

from shared.embeddings import EmbeddingClient
from shared.imap_client import IMAPClient
from shared.models import AccountConfig
from shared.qdrant import QdrantEmailClient

log = logging.getLogger(__name__)

# Module-level singletons initialized on first use
_qdrant: QdrantEmailClient | None = None
_embedder: EmbeddingClient | None = None
_accounts: dict[str, AccountConfig] | None = None


def _get_qdrant() -> QdrantEmailClient:
    global _qdrant
    if _qdrant is None:
        _qdrant = QdrantEmailClient(
            host=os.getenv("QDRANT_HOST", "localhost"),
            port=int(os.getenv("QDRANT_PORT", "6333")),
        )
    return _qdrant


def _get_embedder() -> EmbeddingClient:
    global _embedder
    if _embedder is None:
        _embedder = EmbeddingClient(api_key=os.environ["OPENAI_API_KEY"])
    return _embedder


def _get_accounts() -> dict[str, AccountConfig]:
    global _accounts
    if _accounts is None:
        path = "/app/accounts.json"
        with open(path) as f:
            accts = [AccountConfig(**a) for a in json.loads(f.read())]
        _accounts = {a.id: a for a in accts}
    return _accounts


def search_emails(
    query: str,
    accounts: list[str] | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    limit: int = 10,
) -> list[dict]:
    """Semantic search across indexed emails.

    Args:
        query: Natural language search query.
        accounts: Filter by account IDs (optional).
        sender: Filter by sender name or email (partial match, optional).
        recipient: Filter by recipient name or email (partial match, optional).
        limit: Max results (default 10, max 20).

    Returns:
        List of matching emails with message_id, date, subject, from,
        account_id, body_preview, and relevance score.
    """
    embedder = _get_embedder()
    qdrant = _get_qdrant()
    effective_limit = min(limit, 20)

    # (1) Semantic search — vector similarity
    query_vector = embedder.embed_query(query)
    semantic_results = qdrant.search(
        query_vector=query_vector,
        accounts=accounts,
        sender=sender,
        recipient=recipient,
        limit=effective_limit,
    )

    # (2) Metadata search — full-text match on from/to/subject
    metadata_results = qdrant.metadata_search(
        text=query,
        accounts=accounts,
        sender=sender,
        recipient=recipient,
        limit=effective_limit,
    )

    # (3) Merge and deduplicate
    seen: set[str] = set()
    merged: list[dict] = []

    # Semantic results first (they have relevance scores)
    for payload, score in semantic_results:
        mid = payload.get("message_id")
        if mid and mid not in seen:
            seen.add(mid)
            merged.append({**payload, "score": round(score, 4)})

    # Metadata results fill remaining slots
    for payload in metadata_results:
        mid = payload.get("message_id")
        if mid and mid not in seen:
            seen.add(mid)
            merged.append({**payload, "score": 0.0, "match_type": "metadata"})

    return merged[:effective_limit]


def get_thread(
    message_id: str,
    account_id: str,
) -> list[dict]:
    """Retrieve an entire email thread with full body text.

    Args:
        message_id: Message-ID from search_emails results.
        account_id: Account identifier (needed to select IMAP connection).

    Returns:
        List of emails in the thread, sorted chronologically,
        with full body_plain included.
    """
    accounts = _get_accounts()
    qdrant = _get_qdrant()

    if account_id not in accounts:
        return [{"error": f"Unknown account_id: {account_id}"}]

    config = accounts[account_id]
    imap = IMAPClient(config)

    try:
        imap.connect()

        # Try each mailbox until we find the thread
        for mailbox in config.mailboxes:
            thread = imap.fetch_thread(message_id, mailbox=mailbox)
            if thread:
                return [
                    {
                        "message_id": e.message_id,
                        "date": e.date.isoformat(),
                        "subject": e.subject,
                        "from": e.from_,
                        "to": e.to,
                        "cc": e.cc,
                        "body_plain": e.body_plain,
                    }
                    for e in thread
                ]

        # Fallback: use Qdrant thread_id to find related messages
        thread_mids = qdrant.get_thread_message_ids(message_id)
        if thread_mids:
            log.info(
                "IMAP thread search empty, using Qdrant fallback (%d msgs)",
                len(thread_mids),
            )
            # Fetch each from IMAP for full body
            results = []
            for mailbox in config.mailboxes:
                for mid in thread_mids:
                    thread = imap.fetch_thread(mid, mailbox=mailbox)
                    for e in thread:
                        results.append({
                            "message_id": e.message_id,
                            "date": e.date.isoformat(),
                            "subject": e.subject,
                            "from": e.from_,
                            "to": e.to,
                            "cc": e.cc,
                            "body_plain": e.body_plain,
                        })
            # Deduplicate and sort
            seen = set()
            unique = []
            for r in sorted(results, key=lambda x: x["date"]):
                if r["message_id"] not in seen:
                    seen.add(r["message_id"])
                    unique.append(r)
            return unique

        return [{"error": f"Thread not found for message_id: {message_id}"}]

    finally:
        imap.disconnect()


def get_recent_emails(
    days: int = 7,
    accounts: list[str] | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Retrieve recent emails sorted by date (newest first).

    Args:
        days: Time window in days (default 7).
        accounts: Filter by account IDs (optional).
        sender: Filter by sender name or email (partial match, optional).
        recipient: Filter by recipient name or email (partial match, optional).
        limit: Max results (default 20).

    Returns:
        List of recent emails with metadata and body_preview.
    """
    qdrant = _get_qdrant()
    return qdrant.get_recent(
        accounts=accounts,
        days=days,
        sender=sender,
        recipient=recipient,
        limit=limit,
    )
