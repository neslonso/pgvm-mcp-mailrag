"""Browser-based OAuth login -- the form, its POST and the 400 pages."""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlencode

from jinja2 import Environment, FileSystemLoader
from mcp.server.auth.provider import construct_redirect_uri
from mcp.server.fastmcp import FastMCP
from mcp.shared.auth import (
    InvalidRedirectUriError,
    InvalidScopeError,
    OAuthClientInformationFull,
)
from pydantic import AnyUrl, TypeAdapter, ValidationError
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
_URL_ADAPTER = TypeAdapter(AnyUrl)


class _InvalidLoginRequest(Exception):
    """The OAuth parameters of a /login request would not pass /authorize."""


class _UnknownClient(_InvalidLoginRequest):
    """The request names a client ID that the store does not have."""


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


def _validate_oauth_params(
    request: Request,
    store: OAuthStore,
) -> tuple[OAuthClientInformationFull, str, list[str]]:
    """Check the OAuth parameters the way the SDK's /authorize handler does.

    The parameters travel in the query string (D-06) and /login can be
    requested without going through /authorize, so they are checked again
    here, against the same registered client and with the same SDK methods
    (LOGIN-06).

    Returns:
        The registered client, the redirect URI as registered and the scopes.

    Raises:
        _InvalidLoginRequest: a parameter is missing or does not belong to
            the client; _UnknownClient when the client ID names no client.
            The message names the parameter, for the log.
    """
    params = request.query_params

    client_id = params.get("client_id", "")
    client = store.get_client(client_id)
    if client is None:
        if client_id:
            raise _UnknownClient("client_id")
        raise _InvalidLoginRequest("client_id")

    try:
        redirect_uri = client.validate_redirect_uri(
            _URL_ADAPTER.validate_python(params.get("redirect_uri", "")),
        )
    except (ValidationError, InvalidRedirectUriError) as exc:
        raise _InvalidLoginRequest("redirect_uri") from exc

    if not params.get("code_challenge"):
        raise _InvalidLoginRequest("code_challenge")

    scope = params.get("scope", "")
    try:
        client.validate_scope(scope or None)
    except InvalidScopeError as exc:
        raise _InvalidLoginRequest("scope") from exc

    # Split on any whitespace, so a stray space never becomes an empty scope
    return client, str(redirect_uri), scope.split()


def unknown_client_response() -> HTMLResponse:
    """Answer 400 with the page for a client ID the server does not know (ADR-030).

    Starting again cannot help the user, because the application would send
    the same client ID.  The page says to delete the connector and create
    it again, which makes the application register a new client.  The page
    is the same for every request: it repeats nothing from it.
    """
    template = _jinja_env.get_template("login.html")
    return HTMLResponse(
        template.render(unknown_client=True),
        status_code=400,
        headers={"Cache-Control": "no-store"},
    )


def _invalid_request_response(
    request: Request,
    reason: _InvalidLoginRequest,
) -> HTMLResponse:
    """Answer 400 with a page that repeats nothing from the request."""
    log.warning(
        "Login request rejected method=%s invalid=%s",
        request.method,
        reason,
    )
    if isinstance(reason, _UnknownClient):
        return unknown_client_response()
    template = _jinja_env.get_template("login.html")
    return HTMLResponse(template.render(invalid_request=True), status_code=400)


def _handle_get(request: Request, store: OAuthStore) -> HTMLResponse:
    """Render the Jinja2 login form with OAuth context."""
    try:
        client, _, scopes = _validate_oauth_params(request, store)
    except _InvalidLoginRequest as exc:
        return _invalid_request_response(request, exc)

    error = request.query_params.get("error")

    # Client name for display (LOGIN-02)
    client_name = client.client_name or client.client_id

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
        scopes=scopes,
        error=error,
    )
    return HTMLResponse(html)


async def _handle_post(
    request: Request,
    store: OAuthStore,
    users: OAuthUsers,
) -> HTMLResponse | RedirectResponse:
    """Validate credentials, generate auth code or redirect with error."""
    # Check the OAuth params from the query string before the password (D-06)
    try:
        client, redirect_uri, scopes = _validate_oauth_params(request, store)
    except _InvalidLoginRequest as exc:
        return _invalid_request_response(request, exc)

    form = await request.form()
    username = str(form.get("username", ""))
    password = str(form.get("password", ""))

    code_challenge = request.query_params["code_challenge"]
    state = request.query_params.get("state")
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

    # A client is written to disk only once someone signs in through it (ADR-029)
    store.record_sign_in(client.client_id)

    # Generate authorization code (Phase 1)
    auth_code = store.create_authorization_code(
        client_id=client.client_id,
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
    log.info("Login success for client %s, redirecting", client.client_id)
    return RedirectResponse(url=redirect_url, status_code=302)
