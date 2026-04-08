"""IMAP connection client — fetch emails and threads from Dovecot."""

from __future__ import annotations

import logging
import re
import socket
from datetime import datetime
from typing import Iterator

from imap_tools import AND, H, MailBox, MailMessage

from shared.models import AccountConfig, EmailRecord, compute_thread_id

log = logging.getLogger(__name__)

# Timeouts per ADR-016
CONNECT_TIMEOUT = 30
OPERATION_TIMEOUT = 60


class IMAPClient:
    """IMAP client for a single account with auto-reconnect."""

    def __init__(self, config: AccountConfig) -> None:
        self.config = config
        self._mailbox: MailBox | None = None

    def connect(self) -> None:
        """Connect to the IMAP server with TLS."""
        self._mailbox = MailBox(
            self.config.host,
            port=self.config.port,
            timeout=CONNECT_TIMEOUT,
        )
        self._mailbox.login(
            self.config.user,
            self.config.password.get_secret_value(),
        )
        log.info("Connected to IMAP %s@%s", self.config.user, self.config.host)

    def disconnect(self) -> None:
        """Logout and close the IMAP connection."""
        if self._mailbox:
            try:
                self._mailbox.logout()
            except Exception:
                pass
            self._mailbox = None

    def _ensure_connected(self) -> MailBox:
        if self._mailbox is None:
            self.connect()
        assert self._mailbox is not None
        return self._mailbox

    def _reconnect_once(self) -> MailBox:
        """Disconnect and reconnect once (auto-recovery)."""
        log.warning("Reconnecting to IMAP %s", self.config.host)
        self.disconnect()
        self.connect()
        return self._ensure_connected()

    def fetch_since(
        self, since_date: datetime, mailbox: str = "INBOX"
    ) -> Iterator[EmailRecord]:
        """Fetch emails from a specific mailbox since a given date.

        Yields EmailRecord objects (streaming, not loading all into memory).
        """
        mb = self._ensure_connected()
        try:
            mb.folder.set(mailbox)
            socket.setdefaulttimeout(OPERATION_TIMEOUT)
            for msg in mb.fetch(AND(date_gte=since_date.date()), mark_seen=False):
                record = _msg_to_record(msg, self.config.id, mailbox, include_body=True)
                if record:
                    yield record
        except (ConnectionError, OSError, socket.timeout) as exc:
            log.warning("IMAP fetch error, reconnecting: %s", exc)
            mb = self._reconnect_once()
            mb.folder.set(mailbox)
            for msg in mb.fetch(AND(date_gte=since_date.date()), mark_seen=False):
                record = _msg_to_record(msg, self.config.id, mailbox, include_body=True)
                if record:
                    yield record
        finally:
            socket.setdefaulttimeout(None)

    def fetch_thread(
        self, message_id: str, mailbox: str = "INBOX"
    ) -> list[EmailRecord]:
        """Fetch an entire email thread given one message_id.

        Strategy per ADR-010:
        1. Find the target email and trace References to root
        2. Search IMAP by References header for all thread members
        3. Return sorted chronologically
        """
        mb = self._ensure_connected()
        socket.setdefaulttimeout(OPERATION_TIMEOUT)
        try:
            mb.folder.set(mailbox)
            thread_msgs: dict[str, EmailRecord] = {}

            # Step 1: Find the target message
            target = None
            for msg in mb.fetch(
                AND(header=H("Message-ID", message_id)), mark_seen=False
            ):
                target = _msg_to_record(msg, self.config.id, mailbox, include_body=True)
                if target:
                    thread_msgs[target.message_id] = target
                break

            if not target:
                log.warning(
                    "Message %s not found in %s/%s", message_id, self.config.id, mailbox
                )
                return []

            # Step 2: Determine the thread root
            root_id = target.thread_id

            # Step 3: Search for all messages referencing the root
            # Search by References header
            for msg in mb.fetch(AND(header=H("References", root_id)), mark_seen=False):
                rec = _msg_to_record(msg, self.config.id, mailbox, include_body=True)
                if rec and rec.message_id not in thread_msgs:
                    thread_msgs[rec.message_id] = rec

            # Also fetch the root message itself if not already found
            if root_id not in thread_msgs:
                for msg in mb.fetch(
                    AND(header=H("Message-ID", root_id)), mark_seen=False
                ):
                    rec = _msg_to_record(
                        msg, self.config.id, mailbox, include_body=True
                    )
                    if rec and rec.message_id not in thread_msgs:
                        thread_msgs[rec.message_id] = rec
                    break

            # Also search by In-Reply-To pointing to root
            for msg in mb.fetch(AND(header=H("In-Reply-To", root_id)), mark_seen=False):
                rec = _msg_to_record(msg, self.config.id, mailbox, include_body=True)
                if rec and rec.message_id not in thread_msgs:
                    thread_msgs[rec.message_id] = rec

            # Sort by date ascending
            return sorted(thread_msgs.values(), key=lambda r: r.date)

        finally:
            socket.setdefaulttimeout(None)


def _msg_to_record(
    msg: MailMessage,
    account_id: str,
    mailbox: str,
    include_body: bool = False,
) -> EmailRecord | None:
    """Convert an imap-tools MailMessage to an EmailRecord."""
    try:
        mid = msg.headers.get("message-id", [""])[0].strip()
        if not mid:
            log.debug("Skipping message without Message-ID (uid=%s)", msg.uid)
            return None

        # Parse References header (space-separated Message-IDs)
        refs_raw = msg.headers.get("references", [""])[0].strip()
        references = _parse_message_id_list(refs_raw) if refs_raw else []

        in_reply_to_raw = msg.headers.get("in-reply-to", [""])[0].strip()
        in_reply_to = in_reply_to_raw if in_reply_to_raw else None

        thread_id = compute_thread_id(mid, references, in_reply_to)

        body = _safe_text(msg.text) if msg.text else ""
        if not body and msg.html:
            body = _strip_html(msg.html)

        return EmailRecord(
            message_id=mid,
            uid=msg.uid if isinstance(msg.uid, int) else 0,
            account_id=account_id,
            date=msg.date or datetime(1970, 1, 1),
            subject=_safe_text(msg.subject or ""),
            from_=msg.from_ or "",
            to=list(msg.to) if msg.to else [],
            cc=list(msg.cc) if msg.cc else [],
            in_reply_to=in_reply_to,
            references=references,
            thread_id=thread_id,
            body_plain=body if include_body else "",
            has_attachments=bool(msg.attachments),
            mailbox=mailbox,
        )
    except Exception:
        log.exception("Failed to parse message uid=%s", getattr(msg, "uid", "?"))
        return None


def _parse_message_id_list(raw: str) -> list[str]:
    """Parse a space/newline-separated list of Message-IDs from References header."""
    return re.findall(r"<[^>]+>", raw)


def _safe_text(text: str) -> str:
    """Decode text safely, handling encoding errors."""
    if isinstance(text, bytes):
        for encoding in ("utf-8", "latin-1"):
            try:
                return text.decode(encoding)
            except UnicodeDecodeError:
                continue
        return text.decode("utf-8", errors="replace")
    return text


def _strip_html(html: str) -> str:
    """Basic HTML tag stripping for fallback body extraction."""
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    return text.strip()


def clean_body(text: str) -> str:
    """Clean email body for embedding: strip quotes, signatures, disclaimers.

    Used by the embeddings client (Phase 04) to prepare embedding input.
    """
    lines = text.split("\n")
    cleaned: list[str] = []

    for line in lines:
        # Skip quoted lines
        if line.strip().startswith(">"):
            continue
        # Stop at signature markers
        if line.strip() in ("--", "-- "):
            break
        if line.strip().startswith("___"):
            break
        if re.match(r"^(Sent from my |Enviado desde mi )", line.strip()):
            break
        cleaned.append(line)

    result = "\n".join(cleaned)
    # Normalize excessive whitespace
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()
