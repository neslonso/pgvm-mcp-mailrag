"""Page for a browser that reaches /authorize with a client ID the server does not know."""

from __future__ import annotations

import logging
from typing import Any

from mcp.server.auth.routes import AUTHORIZATION_PATH
from mcp.server.fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from login import unknown_client_response
from oauth_store import OAuthStore

log = logging.getLogger(__name__)


class UnknownClientPage:
    """ASGI middleware that answers an unknown client at /authorize with a page.

    The SDK's /authorize handler answers that request with 400 and a JSON
    body, which is all the user sees in the browser.  This answers the same
    400 with a page that says what to do.  It acts only on a GET to
    /authorize that asks for HTML and carries a client ID the store does not
    have; every other request reaches the SDK untouched (ADR-030).
    """

    def __init__(self, app: ASGIApp, store: OAuthStore) -> None:
        self._app = app
        self._store = store

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._is_unknown_client(scope):
            # This line leaves the client ID out: it is text an outsider chose
            log.warning("Authorize request rejected invalid=client_id")
            await unknown_client_response()(scope, receive, send)
            return
        await self._app(scope, receive, send)

    def _is_unknown_client(self, scope: Scope) -> bool:
        """Tell whether a browser asks /authorize for a client not in the store."""
        if (
            scope["type"] != "http"
            or scope["method"] != "GET"
            or scope["path"] != AUTHORIZATION_PATH
        ):
            return False
        request = Request(scope)
        # A program gets the SDK's JSON; only a browser navigation asks for HTML
        if "text/html" not in request.headers.get("accept", ""):
            return False
        # The accessor the SDK's handler uses: of a repeated parameter, the last
        client_id = request.query_params.get("client_id")
        return bool(client_id) and self._store.get_client(client_id) is None


class MailragFastMCP(FastMCP):
    """FastMCP whose HTTP app shows a page to an unknown client at /authorize.

    The SDK serves /authorize itself and puts custom routes after its own,
    so the page cannot be a custom route; it is a middleware on the app.
    """

    def __init__(self, name: str, *, client_store: OAuthStore, **settings: Any) -> None:
        """Create the server.

        Args:
            name: The server's name, as FastMCP takes it.
            client_store: The store that knows the registered clients.
            **settings: Passed to FastMCP unchanged.
        """
        super().__init__(name, **settings)
        self._client_store = client_store

    def streamable_http_app(self) -> Starlette:
        """Return the SDK's app with the unknown-client page in front of it."""
        app = super().streamable_http_app()
        app.add_middleware(UnknownClientPage, store=self._client_store)
        return app
