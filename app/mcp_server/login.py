"""Browser-based OAuth login form -- GET renders form, POST authenticates."""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlencode

from jinja2 import Environment, FileSystemLoader
from mcp.server.auth.provider import construct_redirect_uri
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from oauth_store import OAuthStore
from oauth_users import OAuthUsers

log = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"
_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=True,
)


def register_login_routes(
    mcp: FastMCP,
    store: OAuthStore,
    users: OAuthUsers,
) -> None:
    """Mount GET+POST /login on the FastMCP server via custom_route."""

    @mcp.custom_route("/login", methods=["GET", "POST"])
    async def _login(request: Request) -> HTMLResponse | RedirectResponse:
        if request.method == "GET":
            return _handle_get(request, store)
        return await _handle_post(request, store, users)


def _handle_get(request: Request, store: OAuthStore) -> HTMLResponse:
    """Render the Jinja2 login form with OAuth context."""
    client_id = request.query_params.get("client_id", "")
    scope = request.query_params.get("scope", "")
    error = request.query_params.get("error")

    # Look up client name for display (LOGIN-02)
    client = store.get_client(client_id)
    client_name = client.client_name if client and client.client_name else client_id

    # Build form action URL with OAuth params (D-06)
    oauth_params = {
        k: v for k, v in request.query_params.items()
        if k != "error"
    }
    action_url = f"/login?{urlencode(oauth_params)}"

    template = _jinja_env.get_template("login.html")
    html = template.render(
        action_url=action_url,
        client_name=client_name,
        scopes=scope.split() if scope else [],
        error=error,
    )
    return HTMLResponse(html)


async def _handle_post(
    request: Request,
    store: OAuthStore,
    users: OAuthUsers,
) -> RedirectResponse:
    """Validate credentials, generate auth code or redirect with error."""
    form = await request.form()
    username = str(form.get("username", ""))
    password = str(form.get("password", ""))

    # Read OAuth params from query string (D-06)
    client_id = request.query_params.get("client_id", "")
    redirect_uri = request.query_params.get("redirect_uri", "")
    code_challenge = request.query_params.get("code_challenge", "")
    state = request.query_params.get("state")
    scope = request.query_params.get("scope", "")
    resource = request.query_params.get("resource")
    redirect_uri_provided = (
        request.query_params.get("redirect_uri_provided_explicitly", "false").lower()
        == "true"
    )

    # Authenticate (Phase 2)
    if not users.authenticate(username, password):
        # PRG: redirect back with error (D-04)
        params = dict(request.query_params)
        params["error"] = "invalid_credentials"
        return RedirectResponse(
            url=f"/login?{urlencode(params)}",
            status_code=303,
        )

    # Generate authorization code (Phase 1)
    scopes = scope.split() if scope else []
    auth_code = store.create_authorization_code(
        client_id=client_id,
        code_challenge=code_challenge,
        redirect_uri=redirect_uri,
        redirect_uri_provided_explicitly=redirect_uri_provided,
        scopes=scopes,
        resource=resource,
    )

    # Redirect to client with code (D-07)
    redirect_url = construct_redirect_uri(
        redirect_uri,
        code=auth_code.code,
        state=state,
    )
    log.info("Login success for client %s, redirecting", client_id)
    return RedirectResponse(url=redirect_url, status_code=302)
