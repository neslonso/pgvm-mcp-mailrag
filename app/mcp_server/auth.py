"""SharedSecretVerifier — FastMCP TokenVerifier for shared Bearer token auth.

Implements ADR-003: FastMCP native TokenVerifier with shared Bearer token.
"""

from __future__ import annotations

import os

from mcp.server.auth.provider import AccessToken, TokenVerifier


class SharedSecretVerifier(TokenVerifier):
    """Verify Bearer token against MCP_API_KEY environment variable."""

    async def verify_token(self, token: str) -> AccessToken | None:
        expected = os.environ.get("MCP_API_KEY", "")
        if not expected:
            return None
        if token == expected:
            return AccessToken(
                token=token,
                client_id="operator",
                scopes=["read"],
                expires_at=None,
            )
        return None
