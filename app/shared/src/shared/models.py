"""Pydantic models for IMAP accounts and email records."""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, SecretStr, field_validator, model_validator


class AccountConfig(BaseModel):
    """Configuration for a single IMAP account."""

    id: str
    host: str
    port: int = 993
    user: str
    password: SecretStr
    mailboxes: list[str] = ["INBOX"]

    @field_validator("id")
    @classmethod
    def id_alphanumeric(cls, v: str) -> str:
        if not re.fullmatch(r"[a-zA-Z0-9-]+", v):
            raise ValueError("id must be alphanumeric with hyphens only")
        return v


class EmailRecord(BaseModel):
    """Represents a single email message with metadata and body."""

    model_config = ConfigDict(populate_by_name=True)

    message_id: str
    uid: int
    account_id: str
    date: datetime
    subject: str
    from_: str
    to: list[str]
    cc: list[str] = []
    in_reply_to: str | None = None
    references: list[str] = []
    thread_id: str
    body_plain: str = ""
    body_preview: str = ""
    has_attachments: bool = False
    mailbox: str = "INBOX"

    @model_validator(mode="after")
    def compute_body_preview(self) -> EmailRecord:
        if self.body_plain and not self.body_preview:
            cleaned = re.sub(r"\s+", " ", self.body_plain).strip()
            self.body_preview = cleaned[:500]
        return self

    def to_qdrant_payload(self) -> dict:
        """Return payload dict for Qdrant (excludes body_plain, from_ → from)."""
        data = self.model_dump(exclude={"body_plain", "references"})
        # Rename from_ → from for Qdrant storage
        data["from"] = data.pop("from_")
        # Ensure date is ISO string for Qdrant datetime index
        if isinstance(data["date"], datetime):
            data["date"] = data["date"].isoformat()
        return data


def compute_thread_id(
    message_id: str,
    references: list[str] | None = None,
    in_reply_to: str | None = None,
) -> str:
    """Compute thread_id per ADR-009: References[0] → In-Reply-To → self."""
    if references:
        return references[0]
    if in_reply_to:
        return in_reply_to
    return message_id
