"""MCP server — Streamable HTTP entry point with OAuth 2.1 + shared-secret auth.

Implements ADR-002 (Streamable HTTP) and OAuth 2.1 via OAuthProvider.
"""

from __future__ import annotations

import logging
import os
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)

from mcp.server.auth.settings import (  # noqa: E402
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from pydantic import AnyHttpUrl  # noqa: E402

from auth import SharedSecretVerifier  # noqa: E402
from login import register_login_routes  # noqa: E402
from oauth_provider import OAuthProvider  # noqa: E402
from oauth_store import OAuthStore  # noqa: E402
from oauth_users import OAuthUsers  # noqa: E402
from tools import get_recent_emails, get_thread, search_emails  # noqa: E402
from unknown_client import MailragFastMCP  # noqa: E402

log = logging.getLogger("mcp_server")

# Server URL for metadata endpoints (set via MCP_SERVER_URL env var)
SERVER_URL = os.environ["MCP_SERVER_URL"]
MCP_HOST = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
MCP_PORT = int(os.getenv("MCP_SERVER_PORT", "8765"))
# Where clients that someone signed in through are kept across restarts (ADR-029)
CLIENTS_FILE = os.getenv("OAUTH_CLIENTS_FILE", "/app/state/oauth_clients.json")

# --- OAuth components (D-01: inline module-level instantiation) ---
store = OAuthStore(clients_file=CLIENTS_FILE)
users = OAuthUsers()
provider = OAuthProvider(
    store=store,
    shared_secret_verifier=SharedSecretVerifier(),
    server_url=SERVER_URL,
)

# The server class adds the page for an unknown client at /authorize (ADR-030)
mcp = MailragFastMCP(
    "imap-rag",
    client_store=store,
    host=MCP_HOST,
    port=MCP_PORT,
    auth_server_provider=provider,
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(SERVER_URL),
        resource_server_url=AnyHttpUrl(SERVER_URL),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["read"],
        ),
        revocation_options=RevocationOptions(enabled=True),
    ),
)

# Mount login routes (D-02: after mcp creation, before mcp.run)
register_login_routes(mcp, store, users)


@mcp.tool()
def tool_search_emails(
    query: str,
    accounts: list[str] | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    limit: int = 10,
) -> list[dict]:
    """Search indexed emails by natural language query.

    Use this tool when the operator wants to find emails about a specific
    topic, person, or subject across all indexed mailboxes.
    Supports hybrid search: semantic (by content) and metadata (by sender/recipient name).

    Args:
        query: Natural language search (e.g., "facturas de la asociación de Navarra")
        accounts: Optional list of account IDs to search (e.g., ["soporte", "ventas"])
        sender: Optional sender name or email to filter by (partial match, e.g. "apellido")
        recipient: Optional recipient name or email to filter by (partial match)
        limit: Max results (1-20, default 10)

    Returns a list of matching emails with: message_id, date, subject, from,
    account_id, body_preview, and relevance score. Use get_thread with the
    message_id to retrieve the full conversation.
    """
    return search_emails(
        query=query,
        accounts=accounts,
        sender=sender,
        recipient=recipient,
        limit=limit,
    )


@mcp.tool()
def tool_get_thread(
    message_id: str,
    account_id: str,
) -> list[dict]:
    """Retrieve a full email thread with body text.

    Use this tool after search_emails to get the complete conversation
    context needed for drafting a reply.

    Args:
        message_id: The message_id from a search_emails result
        account_id: The account_id from the same search result

    Returns the full thread sorted chronologically, with complete
    body text for each message.
    """
    return get_thread(message_id, account_id)


@mcp.tool()
def tool_get_recent_emails(
    days: int = 7,
    accounts: list[str] | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Get recent emails sorted by date (newest first).

    Use this tool when the operator wants to see what's come in recently
    without a specific search query.

    Args:
        days: How many days back to look (default 7)
        accounts: Optional list of account IDs to filter
        sender: Optional sender name or email to filter by (partial match)
        recipient: Optional recipient name or email to filter by (partial match)
        limit: Max results (default 20)

    Returns recent emails with metadata and body_preview (not full body).
    Use get_thread to retrieve full conversations.
    """
    return get_recent_emails(
        days=days,
        accounts=accounts,
        sender=sender,
        recipient=recipient,
        limit=limit,
    )


if __name__ == "__main__":
    log.info("Starting MCP server on %s:%d (Streamable HTTP)", MCP_HOST, MCP_PORT)
    mcp.run(transport="streamable-http")
