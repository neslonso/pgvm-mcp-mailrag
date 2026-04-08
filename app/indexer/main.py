"""Indexer daemon — continuously indexes IMAP emails into Qdrant."""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from shared.embeddings import EmbeddingClient
from shared.imap_client import IMAPClient
from shared.models import AccountConfig, EmailRecord
from shared.qdrant import QdrantEmailClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("indexer")

# Configuration from environment
STATE_DIR = Path(os.getenv("INDEXER_STATE_DIR", "/app/state"))
POLL_INTERVAL = int(os.getenv("INDEXER_POLL_INTERVAL_SECONDS", "300"))
LOOKBACK_DAYS = int(os.getenv("INDEXER_LOOKBACK_DAYS", "730"))
BATCH_SIZE = int(os.getenv("INDEXER_BATCH_SIZE", "50"))
RECONCILE_DAYS = 7  # Check points from last 7 days for orphans (ADR-012)


def load_accounts() -> list[AccountConfig]:
    """Load IMAP accounts from JSON file (IMAP_ACCOUNTS_FILE env var)."""
    path = Path("/app/accounts.json")
    if not path.exists():
        log.error("Accounts file not found: %s", path)
        return []
    with open(path) as f:
        return [AccountConfig(**a) for a in json.loads(f.read())]


def read_state(account_id: str) -> datetime:
    """Read last-indexed timestamp for an account."""
    state_file = STATE_DIR / f"{account_id}.json"
    if state_file.exists():
        data = json.loads(state_file.read_text())
        return datetime.fromisoformat(data["last_indexed"])
    return datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)


def write_state(account_id: str, timestamp: datetime) -> None:
    """Write last-indexed timestamp atomically."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state_file = STATE_DIR / f"{account_id}.json"
    data = json.dumps({"last_indexed": timestamp.isoformat()})
    # Atomic write: write to temp file then rename
    tmp_fd, tmp_path = tempfile.mkstemp(dir=STATE_DIR, suffix=".tmp")
    try:
        os.write(tmp_fd, data.encode())
        os.close(tmp_fd)
        os.replace(tmp_path, state_file)
    except Exception:
        os.close(tmp_fd)
        os.unlink(tmp_path)
        raise


def index_account(
    account: AccountConfig,
    qdrant: QdrantEmailClient,
    embedder: EmbeddingClient,
) -> None:
    """Index new emails for a single account."""
    last_indexed = read_state(account.id)
    batch_start = datetime.now(timezone.utc)
    log.info(
        "Indexing account=%s since=%s mailboxes=%s",
        account.id,
        last_indexed.isoformat(),
        account.mailboxes,
    )

    imap = IMAPClient(account)
    total_fetched = 0
    total_new = 0
    total_skipped = 0

    try:
        imap.connect()

        for mailbox in account.mailboxes:
            batch: list[EmailRecord] = []

            for email in imap.fetch_since(last_indexed, mailbox=mailbox):
                total_fetched += 1
                batch.append(email)

                if len(batch) >= BATCH_SIZE:
                    new, skipped = _process_batch(batch, qdrant, embedder)
                    total_new += new
                    total_skipped += skipped
                    batch = []

            # Flush remaining partial batch
            if batch:
                new, skipped = _process_batch(batch, qdrant, embedder)
                total_new += new
                total_skipped += skipped

    finally:
        imap.disconnect()

    write_state(account.id, batch_start)
    log.info(
        "Done account=%s fetched=%d new=%d skipped=%d",
        account.id,
        total_fetched,
        total_new,
        total_skipped,
    )


def _process_batch(
    batch: list[EmailRecord],
    qdrant: QdrantEmailClient,
    embedder: EmbeddingClient,
) -> tuple[int, int]:
    """Process a batch: check duplicates, embed new emails, upsert. Returns (new, skipped)."""
    message_ids = [e.message_id for e in batch]
    already_indexed = qdrant.batch_check_indexed(message_ids)
    new_emails = [e for e in batch if e.message_id not in already_indexed]

    if not new_emails:
        return 0, len(batch)

    vectors = embedder.embed_batch(new_emails)
    qdrant.upsert_batch(new_emails, vectors)
    return len(new_emails), len(batch) - len(new_emails)


def reconcile_account(
    account: AccountConfig,
    qdrant: QdrantEmailClient,
) -> None:
    """Remove orphaned Qdrant points for recently indexed emails (ADR-012).

    Only checks points from the last RECONCILE_DAYS days.
    """
    log.info("Reconciling account=%s (last %d days)", account.id, RECONCILE_DAYS)
    recent_message_ids = qdrant.get_recent_point_message_ids(
        account.id, days=RECONCILE_DAYS
    )
    if not recent_message_ids:
        return

    imap = IMAPClient(account)
    orphaned: list[str] = []
    try:
        imap.connect()
        for mailbox in account.mailboxes:
            # Check if messages still exist on IMAP
            for mid in recent_message_ids:
                # This is a simplified check — in production,
                # batch IMAP SEARCH would be more efficient
                pass  # TODO: implement IMAP existence check when tested with real server
    finally:
        imap.disconnect()

    if orphaned:
        qdrant.delete_points(orphaned)
        log.info("Removed %d orphaned points for account=%s", len(orphaned), account.id)


def main() -> None:
    """Main daemon loop."""
    log.info("Starting indexer daemon")

    accounts = load_accounts()
    if not accounts:
        log.error("No IMAP accounts configured (IMAP_ACCOUNTS env var)")
        sys.exit(1)

    log.info("Configured accounts: %s", [a.id for a in accounts])

    qdrant = QdrantEmailClient(
        host=os.getenv("QDRANT_HOST", "localhost"),
        port=int(os.getenv("QDRANT_PORT", "6333")),
    )
    qdrant.ensure_collection()

    embedder = EmbeddingClient(
        api_key=os.environ["OPENAI_API_KEY"],
    )

    cycle_count = 0
    while True:
        cycle_count += 1
        log.info("=== Indexing cycle %d ===", cycle_count)

        for account in accounts:
            try:
                index_account(account, qdrant, embedder)
            except Exception:
                log.exception("Failed to index account=%s", account.id)

        # Daily reconciliation (every ~288 cycles at 5min intervals)
        if cycle_count % (86400 // POLL_INTERVAL) == 0:
            for account in accounts:
                try:
                    reconcile_account(account, qdrant)
                except Exception:
                    log.exception("Failed to reconcile account=%s", account.id)

        log.info("Sleeping %d seconds until next cycle", POLL_INTERVAL)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Indexer stopped by user")
    except Exception:
        log.exception("Fatal error in indexer")
        time.sleep(60)
        sys.exit(1)
