# Technical notes

Behaviour of the libraries and tools around this project that is not obvious
from reading the code, and that shaped it. Most of it was learned from the MCP
SDK source (v1.26) during the OAuth work. Check it again when upgrading.

Treat the SDK statements as leads, not as a specification. The planning's own
summary of the SDK had errors that reached the code or the plans: the
signature of `exchange_refresh_token()`, the module that exports
`AuthorizationParams` (it is `mcp.server.auth.provider`), and the path of the
protected-resource metadata. Where to look in the SDK source, under `mcp/`:

| File | Holds |
|------|-------|
| `server/auth/provider.py` | The provider protocol, the token types, `construct_redirect_uri()` |
| `server/auth/handlers/` | `authorize.py`, `register.py`, `token.py`, `revoke.py`: what the SDK checks itself |
| `server/auth/routes.py` | Which routes exist, their paths (`AUTHORIZATION_PATH`), methods and CORS |
| `server/auth/settings.py` | `AuthSettings` and the registration and revocation options |
| `server/auth/middleware/` | Bearer check and client authentication |
| `server/fastmcp/server.py` | Constructor checks, `custom_route()`, route assembly in `streamable_http_app()`, `run()` |
| `server/fastmcp/utilities/func_metadata.py` | How a tool function is called |

## MCP SDK: authentication

### Who does what

The SDK serves the OAuth endpoints itself once FastMCP receives an
`auth_server_provider`. The project supplies storage, the login page and,
since ADR-030, a page in front of one of the SDK's answers.

| The SDK does | The project does |
|--------------|------------------|
| PKCE S256 verification at `/token` | Stores `code_challenge` with the authorization code |
| Both metadata endpoints, from `AuthSettings` | Sets `issuer_url` and `resource_server_url` |
| Client authentication at `/token`, by `client_secret_post` or `client_secret_basic`, comparing the secret with the one it issued | Stores the client the SDK hands over, with the secret as issued |
| CORS with a wildcard origin on the token, register, revoke and both metadata endpoints. Deliberately not on `/authorize` | Nothing |
| Authorization-code expiry check | Sets `expires_at` when creating the code |
| Redirect URI validation at `/authorize` | Stores the redirect URIs from registration, and checks them again at `/login` (`LOGIN-06`) |
| Generates `client_id` (a UUID4) on registration, and a `client_secret` unless the client asked for `token_endpoint_auth_method: none` | Saves the client as received: in memory, and on disk from the first sign-in through it (ADR-029) |
| Checks that a code or token belongs to the calling client, at `/token` and `/revoke` | Nothing. The provider's `load_authorization_code()` and `load_refresh_token()` ignore their `client` argument, and `revoke_token()` trusts the object it is given |
| Accepts only `S256` as `code_challenge_method` at `/authorize`, and does not pass the method on | Nothing. There is no method to store or forward |
| Answers a client ID it does not know at `/authorize` with 400 and a JSON error, without a redirect | Answers that request first, with an HTML page, when a browser sends it (ADR-030) |
| 401 with `WWW-Authenticate` on unauthenticated requests | Nothing |

The CORS exists for browser-based clients such as MCP Inspector.

### Rules the code depends on

- **`auth_server_provider` and `token_verifier` are mutually exclusive.**
  FastMCP raises `ValueError` if both are passed. The SDK wraps the provider
  in its own verifier, which calls `provider.load_access_token()`. That is why
  one provider handles both the shared secret and OAuth tokens.
- **`AuthSettings` is mandatory with a provider.** Omitting `auth` raises
  `ValueError`. `issuer_url` feeds the server metadata; `resource_server_url`
  feeds the protected-resource metadata and the `WWW-Authenticate` header.
- **Registration and revocation are off by default.**
  `ClientRegistrationOptions()` and `RevocationOptions()` default to
  `enabled=False`, and the routes are silently not created. Both need
  `enabled=True`.
- **`authorize()` returns a URL, never HTML.** The SDK wraps the return value
  in a 302 redirect. The URL must be absolute; a relative one can resolve
  against the wrong host when the client follows it from another origin.
- **`register_client()` receives a finished client and returns `None`.** The
  SDK's handler has already generated the ID and secret and returns that same
  object to the caller. Regenerating them in the provider leaves the client
  holding IDs the server does not know. This is why the store has both
  `register_client()` (generates IDs, used only by tests) and `save_client()`
  (stores as given, used by the provider).
- **`revoke_token()` receives a token object,** an `AccessToken` or a
  `RefreshToken`, not a string. The store has no notion of pairs, so the
  provider keeps a two-way mapping (access to refresh and refresh to access)
  to revoke both. The protocol's docstrings ask for this: revoke both tokens
  whichever one is presented, and rotate both on refresh.
- **Exchange methods return `OAuthToken`; `load_access_token()` returns
  `AccessToken`.** They are different types: `access_token` and relative
  `expires_in` against `token` and absolute `expires_at`. Returning the wrong
  one gives a 500 with a Pydantic error at `/token`.
- **`exchange_refresh_token()` takes three arguments:** client, refresh token
  and the requested scopes. Confirmed in SDK 1.26, 1.27 and 1.30. The SDK
  passes the scopes the client asked for, or the refresh token's own, after
  checking they are a subset. The project's method took two arguments until
  2026-12-29, so `/token` answered 500 to every refresh. The SDK calls the
  provider positionally, so a wrong signature shows only at run time;
  `TestProtocolConformance` now compares each method with the protocol.
- **An unknown client and an unknown token get different answers.** For a
  client ID the provider does not return, `/token` and `/revoke` answer 401
  `unauthorized_client` and `/authorize` answers 400 `invalid_request`,
  "Client ID ... not found", as JSON and without a redirect. For a known
  client whose refresh token is unknown or expired, `/token` answers 400
  `invalid_grant`. After a restart a client that was not saved gets the
  first set and a saved one (ADR-029) gets the second. Read in SDK 1.30.0
  and seen in-process. In production the first set was seen on
  2026-12-30. The 400 at `/token` was not seen after a restart; the two
  400s in the older logs are in [ChatGPT (OAuth)](#chatgpt-oauth). At
  `/authorize` a browser gets a page in place of that JSON (ADR-030); a
  program still gets the JSON.
- **`expires_at` has different types.** `AuthorizationCode.expires_at` is a
  required float; on `AccessToken` and `RefreshToken` it is `int | None`.
- **`AuthorizationCode` has required fields that are easy to drop:**
  `code_challenge`, `redirect_uri` and `redirect_uri_provided_explicitly`. The
  SDK uses the last one to decide whether to validate `redirect_uri` at token
  exchange. Losing it produces "redirect_uri did not match".
- **`redirect_uri_provided_explicitly` travels as text** in the login URL.
  `bool("false")` is `True` in Python, so `login.py` compares the lowercased
  string with `"true"`.
- **Use `construct_redirect_uri()`** from `mcp.server.auth.provider` for the
  redirect back to the client. The client's `redirect_uri` may already have a
  query string, which breaks naive concatenation.
- **`custom_route()` routes are not authenticated.** It is the SDK's intended
  way to add routes that are part of an auth flow or public. The SDK builds
  the Starlette app when it runs (`mcp.run()`, or `mcp.streamable_http_app()`
  called directly), so there is no app to insert routes into beforehand.
- **Custom routes are added after the SDK's own.** The app is assembled as:
  the OAuth routes, the `/mcp` route, the protected-resource route, then the
  custom routes. A custom route therefore cannot replace `/authorize` or
  `/token`. A health endpoint added with `custom_route()` must use a new path.
- **The page of ADR-030 is a middleware added in a subclass,** because a
  route cannot be. `run()` builds the app by calling
  `streamable_http_app()` (in `run_streamable_http_async()`, the same in
  1.26.0 and 1.30.0), so `MailragFastMCP` overrides that public method and
  the server that `mcp.run()` starts has the page. `FastMCP` has no
  middleware argument. Starlette's `add_middleware()` puts
  `UnknownClientPage` in front of the SDK's own middleware. It compares
  the path with `AUTHORIZATION_PATH` from `mcp.server.auth.routes` and
  reads `client_id` as the SDK's handler does on a GET: from the query
  string, the last one if it is repeated. The `Accept` test is a plain,
  case-sensitive search for `text/html` in the first `Accept` header;
  q-values are not read. The handler returns its 400
  instead of raising, so an exception handler could not replace it. The
  page and the SDK's JSON both carry `Cache-Control: no-store`, so one URL
  answering in two formats is never served from a cache. When a browser
  brings a known client, the store is asked for it twice: here and then
  by the SDK's handler.
- **`/login` is one route for GET and POST,** dispatching on the method. Two
  `custom_route()` calls on the same path would create two Starlette routes
  and depend on their matching order.
- **`login.py` receives the store and the users helper as arguments** to
  `register_login_routes(mcp, store, users)`. This keeps it from importing
  `main.py`. An earlier version took a Starlette app and inserted a `Route`;
  that explains why the tests build an app from `mcp._custom_starlette_routes`.
  `unknown_client.py` gets the store the same way, as
  `MailragFastMCP(client_store=...)`, and imports `login.py` for the page,
  so one module loads the template.
- **The login POST needs `python-multipart`.** Starlette's `request.form()`
  fails without it. It is installed only as a dependency of `mcp`, like
  `starlette`, `pydantic` and `uvicorn`, which the code also imports directly.
  None of them is in `requirements.txt`, so a change in the SDK's dependencies
  would break `/login` at run time, not at build time.
- **Sync tools run on the event loop.** The three tools are plain `def`
  functions, and the SDK calls a sync tool inline (`func_metadata.py`, same in
  1.26 and 1.30). One `mcp_server` process therefore runs one tool call at a
  time. A slow `get_thread` or a slow OpenAI call delays every other request,
  including `/login` and `/token`. The bcrypt check in the login handler is
  also synchronous.
- **`AuthSettings` can be passed as a dict.** The server did so before OAuth.
  It now builds `AuthSettings(...)` explicitly because of the nested
  registration and revocation options.
- **Registration requires both grant types.** The SDK rejects a registration
  whose `grant_types` lack `authorization_code` or `refresh_token`. Useful to
  know when a registration returns 400.
- **Do not bind to localhost.** When the host is `127.0.0.1`, `localhost` or
  `::1`, and no `transport_security` argument is given, the SDK turns on
  DNS-rebinding protection and rejects requests whose `Host` or `Origin` is
  not local. Behind Nginx the symptom would be an HTTP 421 "Invalid Host
  header" (403 for a bad `Origin`), because the proxied `Host` is the public
  name. The server binds to `0.0.0.0` inside the container; Docker publishes
  the port on the VM's loopback only. The bind host is also a deployment
  setting (`MCP_SERVER_HOST`, rendered from `group_vars`), so it can be broken
  from configuration.
- **`required_scopes` is unset.** Any valid token is accepted. Not every
  token carries `read`: the shared-secret token does, and so does an OAuth
  token whose client sent `scope=read` to `/authorize`. A client that sends no
  `scope` there gets tokens with an empty scope list, because the login
  handler gives the code the scopes of the request and nothing more. Setting
  `required_scopes=["read"]` would reject those tokens with a 403.
- **`scopes_supported` is missing from the protected-resource metadata.** The
  SDK fills it from `required_scopes`. Only the authorization-server metadata
  lists `["read"]`. The research before the OAuth work listed the field as
  required for ChatGPT's discovery; ChatGPT completed the flow without
  it on 2026-12-29, see [ChatGPT (OAuth)](#chatgpt-oauth).
- **`default_scopes` exists.** `ClientRegistrationOptions(default_scopes=...)`
  makes the SDK assign scopes to a client that registers without any (1.26 and
  later). The provider does the same by hand in `register_client()`.
- **The `resource` indicator (RFC 8707) will matter on upgrade.** The MCP
  spec says a server must validate it; the project deliberately does not. SDK
  1.26 and 1.27 ignore it. SDK 1.30 adds `AuthSettings.validate_token_resource`.
  Left unset while `resource_server_url` is set, as here, it logs a
  `DeprecationWarning` and behaves as off; the warning says it becomes on by
  default in 3.0. When on, the SDK refuses any token whose `resource` is not
  the server URL. That would refuse the shared-secret token (built without
  `resource`), every token issued by a refresh, and tokens of clients that
  sent no `resource`. `RefreshToken` has no `resource` field in 1.26 and 1.27;
  1.30 adds it. The installed version is the one pinned in
  `app/constraints.txt`, 1.30.0 since 2026-12-29.

### Protected-resource metadata path

The SDK serves this document at `/.well-known/oauth-protected-resource`
followed by the path of `resource_server_url`. Here that URL is the server
root, so there is no suffix. The planning assumed a `/mcp` suffix; the
production endpoint answered at the unsuffixed path on 2026-12-21. The Nginx
prefix location covers either form.

### Testing the SDK integration

- A test client built from `mcp._custom_starlette_routes` contains only the
  custom routes. It has none of the SDK's middleware or OAuth endpoints, nor
  the middleware of ADR-030, so tests on it (the `flow_app` fixture) do not
  exercise `/authorize` or `/token`; `TestFullOAuthFlow` calls the provider
  and the store directly. The page of ADR-030 at `/login` comes from
  `login.py` itself, so `test_login.py` covers it on such a client.
- **The whole stack can be driven in-process.** `mcp.streamable_http_app()`
  returns the complete Starlette app: `/mcp`, the OAuth routes, both metadata
  routes and the custom routes. With Starlette's `TestClient` on it, register,
  `/authorize`, the login form, `/token` and `/revoke` all answer without a
  deployment. Tried on 2026-12-23 with SDK 1.26.0 and 1.30.0, building the
  FastMCP instance as `main.py` does: a wrong PKCE verifier got `invalid_grant`,
  and the refresh grant reproduced the signature defect that was open then.
  Since 2026-12-29 `test_oauth_flow.py` builds the app this way, now in
  `_serve()`, for the `http_client` and `start_server` fixtures;
  `TestRefreshOverHttp` and, since 2026-12-30,
  `TestDynamicRegistrationOverHttp` and `TestClientsSurviveARestart` use
  them. Since ADR-030 `_serve()` builds a `MailragFastMCP`, and
  `test_unknown_client.py` builds the same app for its own `http_client`.
  With a valid token, `/mcp` answers 200 to an `initialize` request
  that carries `Accept: application/json, text/event-stream`, 406 without
  that header, and 401 to a token that is unknown or was replaced. When
  the planning was written this was an open question, and the
  provider-level test was chosen without trying it. Use the client as a
  context manager so the app's lifespan runs. Importing `main.py` itself
  in a test needs `MCP_SERVER_URL` in the environment. Since ADR-029 the
  import also builds the store on `OAUTH_CLIENTS_FILE`, by default a path
  inside the container; `test_main.py` puts a store without a file in its
  place. `test_unknown_client.py` imports `main.py` in a process of its
  own, with both files under a temporary directory, and asks the app it
  builds for the page.
- To the page of ADR-030 a test client is a program. httpx sends
  `Accept: */*` unless told otherwise, so `/authorize` with an unknown
  client answers the SDK's JSON in tests, which is what the restart tests
  expect. A test that wants the page sends a browser's `Accept` header.
  `TestMailragFastMCP` replaces `uvicorn.Server.serve` to look at the app
  that `mcp.run()` hands to uvicorn.
- `test_oauth_flow_invalid_code_verifier` does not test PKCE rejection. The
  provider cannot reject a wrong verifier, since the SDK's `/token` handler
  does that, so the test only checks that the stored challenge is the one
  generated.
- Async tests use anyio's pytest plugin (`@pytest.mark.anyio()`), not
  pytest-asyncio, and call the synchronous `TestClient` from inside async
  test methods. `anyio`, `httpx` and, since ADR-030, `uvicorn`, which a
  test imports, are not declared anywhere; they arrive with `mcp`. The
  suite was written against pytest 9.0.2, anyio 4.13.0, starlette 1.0.0
  and httpx 0.28.1 (April 2026).
- Local smoke checks used during the work, with the stack up: `curl` the
  metadata documents and `/login` on `localhost:8765`, and
  `ls /app/templates/login.html` inside the image. There is no script for
  them; `test-oauth.sh` only targets a deployed HTTPS host.
- Create the test client with `follow_redirects=False`, or redirect headers
  cannot be inspected.
- Use bcrypt with 4 rounds in tests; 12 rounds makes the suite slow.
- `zz-tools/test-oauth.sh` is the only check against a deployed server. It
  registers a client whose `redirect_uri` is a public echo service
  (httpbin.org), so the operator can read the authorization code off the page
  after logging in. The code and `state` therefore reach a third party, the
  procedure depends on that site being up, and each run leaves one more
  registered client in memory until the next restart. A run in which the
  operator signs in also leaves that client in the clients file until it
  has gone 365 days unused (ADR-029). The script has no step for refresh
  or `/revoke`, and it always registers with the default client
  authentication method.
- MCP Inspector, a browser-based client, can drive the complete flow
  (authorize, login, code, token). It was named in the research as the tool
  for the manual browser check and was never used.

## Login form

- **303 for the failure redirect, 302 for success.** After a POST, 303 forces
  the browser to switch to GET. A 302 lets some clients repeat the POST and
  resend the credentials.
- **Autoescape must stay on.** The form shows text an outsider controls: the
  client name comes from dynamic registration, which is open to anyone. The
  scopes are shown only after they passed the check below, and neither 400
  page shows anything taken from the request.
- **`/login` repeats the checks of `/authorize`** (`LOGIN-06`). It loads the
  client from the store and calls the same SDK methods the `/authorize`
  handler calls, `validate_redirect_uri()` and `validate_scope()`, so the two
  agree about client, redirect URI and scope: whatever `/authorize` let
  through, `/login` accepts. The one exception is an empty `code_challenge`,
  which `/authorize` passes on and `/login` refuses; such a code could never
  be exchanged. An empty `scope` counts as none, and the code keeps the
  scopes split on any whitespace, as before the check existed, so untidy
  scope text cannot store an empty scope. `state`, `resource` and
  `redirect_uri_provided_explicitly` are used as they arrive, as they would
  be from `/authorize`. Three consequences:
  - `validate_scope()` refuses every scope for a client whose `scope` is
    empty. Clients that come through `/register` always have one, because the
    provider's `register_client()` assigns `read`. The store's own
    `register_client()`, used only by tests, does not, so a test that goes to
    `/login` without the provider must set `scope="read"` on its client.
  - The redirect uses the URI the SDK method returns, not the text from the
    query string. For a request that came from `/authorize` the two are the
    same string.
  - A login page left open while `mcp_server` restarts gets the 400 page of
    ADR-030 when submitted, if nobody had signed in through that client
    before: such a client lives in memory only. For a saved client (ADR-029)
    the form is accepted. Before `LOGIN-06` the form was always accepted and
    the failure came later, at `/token`.
- **Which 400 page `/login` shows.** `_validate_oauth_params()` raises
  `_UnknownClient`, a subclass of `_InvalidLoginRequest`, when `client_id`
  is not empty and the store has no such client. The handler then answers
  with `unknown_client_response()`, the function the middleware of ADR-030
  calls: "Connection no longer valid", delete the connector and create it
  again. An absent or empty `client_id` and every other failed check keep
  the general page, "Sign-in link not valid", which says to start again;
  for those, starting again can work.
- **Jinja2 was chosen** because autoescaping comes for free, it needs no
  frontend build, and it was already familiar from the Ansible templates.
  Building the HTML with f-strings was rejected as unescaped and error-prone;
  HTMX, a single-page app and a web framework were rejected as needless for
  one form.
- **The template holds every page a user sees:** the form, the general 400
  page of `/login` and the page of ADR-030, which `/authorize` answers
  with too. The first two carry the title "Sign In"; the page of ADR-030
  has its heading as title. Until 2026-12-30 the form was the only page.
  The owner asked to keep it clean and not to over-invest in it. In
  production on 2026-12-30 the owner's browser showed the form and, at
  `/authorize`, the page of ADR-030.
- **Carry every query parameter through the failure redirect.** Rebuilding
  the query from a hand-picked subset loses `resource` or
  `redirect_uri_provided_explicitly`, and the retry then fails at token
  exchange.
- **The template path is relative to the module** (`Path(__file__).parent /
  "templates"`), so it resolves the same in the container and locally.

## Passwords

- **bcrypt 5.0 raises `ValueError` for passwords over 72 bytes;** 4.x
  truncated silently (pyca/bcrypt issue 677). The pin `<5` and the SHA-256
  pre-hash both guard against this. With the pre-hash in place the pin is belt
  and braces: during the research the pre-hash pipeline was run on bcrypt
  5.0.0 and behaved as on 4.x. Later 5.x releases were not tried. This matters
  for the README's fallback for machines without `uv`, an unpinned
  `pip install bcrypt`.
- **Both sides must pre-hash.** A hash generated without the SHA-256 step
  never verifies. `zz-tools/hash-password` applies it and checks its own
  output, which is a self-check, not a check against `oauth_users.py`. The
  two were last checked against each other by hand on 2026-12-23, with
  bcrypt 4.3.0 and the `--stdin` mode.
- **12 rounds costs roughly 200 to 250 ms per check** (an estimate from the
  planning, not measured on the VM). The owner chose it over 14 rounds, about
  1 s, and 10 rounds, about 60 ms.
- **Usernames are case-insensitive** to avoid "Admin" against "admin"
  confusion. The owner's condition was that operators are told. Keys are
  lowercased when the file is loaded, so two keys that differ only in case
  collapse into one without warning. Keep the keys lowercase.
- **Verify with `bcrypt.checkpw()`,** never by hashing again and comparing.
- **The users file is read without a lock on every login.** Editing it in
  place while a login is in progress can produce a one-off JSON error: that
  login is rejected and an error is logged. Accepted as rare.
- **bcrypt 4 builds with Rust, not C.** If pip cannot find a wheel it needs a
  Rust toolchain, so adding `build-essential` would not be enough. Wheels
  exist for `python:3.12-slim` on x86-64 (manylinux_2_28, which needs a recent
  pip; the image has one), so the image needs no build tools. The sign of a
  fallback to a source build is "Building wheel for bcrypt" in the build log.
- **Do not use `passlib`.** Unmaintained and incompatible with bcrypt 4.
- **Alternatives considered:** `argon2-cffi`, the newer standard, was set
  aside because bcrypt was already agreed with the owner, is sufficient and
  installs without build tools. The standard library's `hashlib.scrypt` was
  the fallback if bcrypt had failed to build.

## Connecting clients

### Claude Desktop and Claude Code (shared token)

The original plan documented this client entry for operators:

```json
{
  "mcpServers": {
    "imap-rag": {
      "url": "https://<domain>/mcp",
      "headers": { "Authorization": "Bearer <MCP_API_KEY>" }
    }
  }
}
```

- The plan assumed Claude Desktop accepts a remote server with `url` and
  `headers` in its configuration file. There is no record that this was tried
  with Claude Desktop. The checks on record were made with curl.
- Claude Code reads the same structure from a project `.mcp.json`, with
  `"type": "http"` added. That file is gitignored because it holds the token.
- To test before DNS and TLS exist, open a tunnel with
  `ssh -L 8765:localhost:8765 <vm>` and point the client at
  `http://localhost:8765/mcp`. The port is published on the VM's loopback only.

### ChatGPT (OAuth)

The first list is what ChatGPT was seen to do on 2026-12-29, when an
account connected to the deployed server (SDK 1.30.0); it comes from the MCP
server's log. The next three come from 2026-12-30: the restart caused by
the morning deploy, the evening deploy with a deliberate restart after
it, and what the Nginx and container logs read that morning show back to
April. The last list was reported by others. The research cited OpenAI's
Apps SDK authentication guide, its MCP server guide and threads on the
OpenAI community forum.

Observed on 2026-12-29:

- Discovery: a `POST /mcp` without a token (401), then the
  protected-resource metadata, the authorization-server metadata and
  `/.well-known/openid-configuration`. The last one answers 404 and ChatGPT
  carries on. It ran this sequence several times before registering.
- It registered one client for the connection, not many.
- `/authorize` carried `scope=read`, `code_challenge_method=S256`, a
  `resource` equal to the server URL with a trailing slash, and
  `ui_locales`. The redirect URI was under
  `https://chatgpt.com/connector/oauth/`.
- The flow completed although the protected-resource metadata has no
  `scopes_supported`.
- Every tool call opens a new MCP session. Its first `POST /mcp` gets 400
  and the session is closed; the next one initializes and the call goes
  through. This happened on every call and broke nothing.
- The SDK closes a session after 30 minutes without use and logs
  `idle timeout`.
- Refresh: on the first tool call after the access token had expired,
  ChatGPT sent the refresh grant before calling `/mcp`. There was no 401
  first and no new login.

Observed on 2026-12-30, after the morning deploy restarted `mcp_server`
(first from what the owner saw in the browser, then in the Nginx and
container logs):

- ChatGPT first sent a refresh to `/token`. The server no longer knew the
  client, so the answer was 401. Seconds later ChatGPT sent the browser to
  `/authorize`. So that time the failed refresh, not a 401 from `/mcp`,
  is what prompted the reconnect. That evening a 401 from `/mcp` did, see
  the next list.
- That `/authorize` carried the client ID registered before the restart, a
  redirect URI under `https://chatgpt.com/connector/oauth/` and the same
  parameters as on 2026-12-29. ChatGPT did not register again.
- The SDK's `/authorize` answered 400 with `invalid_request`, "Client ID
  ... not found", as JSON in the browser. A second attempt minutes later
  went the same way, with a `/revoke` in between that also answered 401.
- Deleting the connector in ChatGPT and creating it again made it register
  a new client, and the flow completed. So until ADR-029 every restart of
  `mcp_server` cost each ChatGPT user a new connector, not only a new
  login.
- Since ADR-030 a browser gets a page in place of that JSON, and the page
  gives the instruction of the previous point. It was seen that evening,
  see the next list.

Observed on 2026-12-30, after the evening deploy, which carried ADR-029
and ADR-030, and after a deliberate `docker compose restart mcp_server`
(from what the owner saw in the browser and in ChatGPT, and from the
container log and the clients file; one account, one connector at a
time):

- The deploy lost the client registered that morning. ChatGPT again sent
  a refresh to `/token` first and got 401. The owner pressed reconnect,
  and the browser window ChatGPT opened, sent to `/authorize` with the
  old client ID, showed the page of ADR-030 with status 400. So that
  window asks for HTML, as any browser does.
- For the connector created in place of the deleted one, the log has
  three `POST /mcp` answered 401 and then `/register`, 201.
- ChatGPT's registration as the SDK stored it, read from the saved
  entry: `client_name` "ChatGPT", `token_endpoint_auth_method`
  `client_secret_post`, and a client secret issued by the SDK. The SDK
  stores that method both when the client sends it and when it sends
  none, so the entry shows only that ChatGPT did not ask for `none`.
- After the deliberate restart, with that client saved (ADR-029), one
  `POST /mcp` got 401; the access token ChatGPT held had been issued
  nine minutes earlier and had not expired. It sent no refresh and no
  `/revoke`. It asked to reconnect and sent the browser to `/authorize`
  with the same client ID: 302, the form, one sign-in, `/token` 200,
  then `/mcp` 200. It did not register again and the connector was not
  touched.
- So that day two answers were seen to make ChatGPT ask to reconnect: a
  401 at `/token` to a refresh, when the access token had expired, and
  a 401 at `/mcp`, when it had not. Reconnecting worked when the server
  still knew the client and did not when it had lost it.
- Not seen yet: a restart with a saved client whose access token has
  expired, after more than an hour without use. ChatGPT then refreshes
  first, and the answer is 400 `invalid_grant` instead of 401 or 500
  (checked in-process and in Docker locally). What ChatGPT does next was
  not observed; the two 400s in the next list show nothing either way.
  See [backlog.md](backlog.md).

Read that morning in the Nginx and container logs, which go back to
April 2026:

- With the client still known, a refresh that failed with 500 ended in
  one sign-in. On 2026-12-22, twice, the refresh answered 500 (the defect
  fixed on 2026-12-29), ChatGPT called `/revoke`, came back to
  `/authorize` with the same client ID, and one sign-in through the form
  was enough. It did not register again. On 2026-04-04 the same return to
  `/authorize` with the same client ID happened twice.
- A refresh was answered 400 twice, on 2026-04-06 and 2026-12-27. An
  unknown client gets 401, so the server knew the client both times. No
  `/authorize` followed either one before the next restart. The log has
  neither the error code nor a sign that anyone was using ChatGPT then,
  so it shows nothing about recovery either way.
- ChatGPT's redirect URI was the same in every authorization from April to
  December, across the six client IDs it registered.

Reported by others, not observed here unless it says so:

- It refuses servers on plain HTTP.
- It registers a new client on every connection, so a client ID is not a
  stable identity for a user or a device. Under retry loops it was reported
  to register hundreds of clients in minutes. Observed here: one client
  per connector, which ChatGPT goes on using across reconnections and
  server restarts until the connector is deleted.
- It registers without scopes. `/authorize` then rejected `scope=read`; the
  provider now assigns `read` to clients registered without scopes.
- It needs `code_challenge_methods_supported: ["S256"]` in the server
  metadata, which the SDK provides.
- It sends the `resource` parameter.
- Community reports say it registers with `token_endpoint_auth_method: none`
  and still expects a `client_secret` in the response. The suggested
  workaround, always returning a secret, is not in place: the SDK returns none
  for that method, and the provider stores the client as received. In-process,
  such a client completes the flow without a secret. Not what was seen
  here: the client ChatGPT registered on 2026-12-30 is stored with
  `client_secret_post` and a secret, so it did not ask for `none`; see
  above. The log does not show the method of the earlier registrations.
- The connector form in ChatGPT has an "OAuth Client ID" field. It was
  reported as briefly mandatory and then optional again. Leave it empty; the
  server uses dynamic registration.
- It may also ask for the authorization-server metadata at a path-suffixed
  URL (RFC 8414). The SDK serves only the unsuffixed one; Nginx would pass
  either through.
- Discovery order: an unauthenticated request to `/mcp`, a 401 whose
  `WWW-Authenticate` header points at the protected-resource metadata, that
  document, the authorization-server metadata, `/register`, `/authorize`.
- Symptoms reported by others: a blocked or altered discovery path shows as
  "Failed to resolve OAuth client" with no detail, while Claude Desktop keeps
  working; a lost `state` or a malformed redirect shows as a generic
  connection failure.
- After a container restart its token is unknown to the server. A plain 401
  may not make it start the flow again; the user may have to disconnect and
  reconnect the server in ChatGPT. Observed here on 2026-12-30: a failed
  refresh made it ask to reconnect, and so did a plain 401 from `/mcp`.
  Reconnecting was enough when the server still knew the client and not
  when it did not, see above.
  OpenAI's documentation describes re-authentication being triggered by an
  MCP-level response carrying `_meta["mcp/www_authenticate"]`. Nothing in
  the server sends it, and ChatGPT asked to reconnect without it.
- The connection steps printed by `zz-tools/test-oauth.sh` were written
  without access to a ChatGPT account.

## Nginx

Nothing in this section was checked against a running Nginx when it was
written; it rests on reading the template. The play runs `nginx -t`.

- **The OAuth locations exist in two server blocks:** the TLS block and the
  pre-certificate HTTP block. The HTTP block that exists once there is a
  certificate only redirects.
- **No CORS or `WWW-Authenticate` handling in Nginx.** The SDK sets those
  headers. Adding `Access-Control-Allow-Origin` in Nginx duplicates it, and a
  duplicated header breaks CORS. `proxy_hide_header` would strip headers the
  SDK relies on.
- **`proxy_pass` has no trailing slash,** so paths reach the server unchanged.
- **The regex is anchored at both ends:** `^/(authorize|token|register|revoke)$`.
  Without `$`, `/token` would also match `/tokenize`.
- **How Nginx picks a location.** An exact match (`=`) wins outright.
  Otherwise Nginx remembers the longest matching prefix, then tries the regex
  locations in file order and uses the first that matches; only if none
  matches does it use the remembered prefix (a prefix marked `^~` skips the
  regexes). So a regex beats a plain prefix, and order matters between
  regexes. Today each server block has one regex and it cannot match the
  prefix paths, so the order of the blocks is irrelevant. A second regex, or
  one that also matched `/mcp`, `/login` or `/.well-known/`, would take those
  requests.
- **A route missing from the list is not an HTTP error.** `return 444` closes
  the connection, which curl reports as an empty reply. A 200 on a path that
  merely resembles a listed one points at a missing anchor.
- **Only listed routes are open** to keep the rest of the domain's paths
  free for later use, not only to reduce exposure.
- **Alternatives rejected for the metadata:** two exact-match locations
  (they need the exact suffix of each document), and serving the JSON as
  static files (the SDK generates it from the settings).
- **`/login` has its own location** because it serves HTML and might need its
  own cache directives. None was ever added. Since ADR-030 `/authorize` can
  answer with HTML too, through the regex location, which did not change;
  the server sets `Cache-Control: no-store` on that page itself. The page
  reached a browser through that location in production on 2026-12-30.
- **The 300 s read timeout is only on `/mcp`,** for long tool calls. It was
  judged enough for Streamable HTTP; the earlier SSE design would have needed
  about an hour. OAuth requests finish in milliseconds and use the 60 s
  default.
- **Checks planned and never run:** request `/token` with an `Origin` header
  and confirm exactly one `Access-Control-Allow-Origin` comes back; request
  each OAuth path and confirm the connection is not dropped.
- **The DNS record must exist before the first Ansible run.** Certbot's
  validation fails otherwise. `zz-tools/tf apply` checks it; running the
  Ansible wrapper on its own does not.
- **The proxy settings are repeated in each location on purpose.** The
  template is small and a macro would hide what each route does.
- **The conditional template** (ADR-020) deploys twice on a first run: HTTP
  only, then again after Certbot obtains the certificate.

## Docker

- **A bind mount of a missing file creates a directory.** If
  `oauth_users.json` or `accounts.json` does not exist on the host when the
  stack starts, Docker creates a directory with that name. Logins then fail
  with a read error in the log. The server does not check at start-up that
  the path is a file; such a check was suggested and not built.
- **A single-file bind mount follows the file's inode.** Tools that replace a
  file by writing a new one and renaming it, as Ansible's `template` module
  does, leave the running container looking at the old content. The users file
  is re-read on every login, but after a deploy that only rewrites it the
  `mcp_server` container must be restarted to see the change. This is standard
  Docker behaviour; it was not tested on this deployment.
- **`oauth_users.json` is mounted unconditionally,** although `.env.example`
  calls OAuth optional. The file must exist even when OAuth is unused. OAuth
  was designed as optional (a missing users file only disables OAuth logins),
  but the deployment does not treat it so: the playbook also refuses to run
  without at least one OAuth user in the vault.
- **Restarting `mcp_server` clears codes and tokens, not saved clients.**
  Codes and tokens live in memory, so ChatGPT users sign in again. A client
  someone signed in through is read back from the clients file (ADR-029),
  so the connector does not have to be created again, which is what a
  restart cost until then. On the evening of 2026-12-30 a restart with
  a saved client cost one sign-in in production;
  [ChatGPT (OAuth)](#chatgpt-oauth) says what that one observation does
  not cover. A client nobody signed in through is lost, and a browser
  that brings it to `/authorize` gets the page of ADR-030. Claude
  Desktop is not affected.
- **`mcp_server_state` is the only writable mount of `mcp_server`.** The
  named volume is mounted at `/app/state` and holds one file,
  `oauth_clients.json` (`OAUTH_CLIENTS_FILE`), plus `oauth_clients.json.tmp`
  for the instant of a write; the server removes anything it finds under
  that second name. Compose creates the volume, so nothing has to exist
  beforehand, unlike the two bind-mounted files: the evening deploy of
  2026-12-30 created it, as `app_mcp_server_state`, with no Ansible task
  for it. The server writes the file with mode 600, through the
  temporary file and a rename; the rename is seen because the mount is a
  directory, not a single file as above. In production that day the file
  had mode 600, was owned by root and had no temporary file beside it; a
  registration alone had left the directory empty.
  The file holds client secrets as the SDK issued them and must never be
  copied into the repository. In the log,
  `Client kept across restarts client=<id>` means the file was written at
  that sign-in and `Client not kept across restarts client=<id>` that it
  was not; `Clients file written after a failed write` says a later write
  caught up.
- **The clients file never stops the server.** Missing or empty: it
  starts with no saved clients. Not readable, not valid JSON or not the
  expected shape: it starts with none. An entry that does not validate,
  or that repeats a client ID, is skipped and the others load. In both
  cases the server logs one error, `Clients file did not load whole`,
  leaves the file as it is and writes nothing to it until the next start,
  so nothing replaces what the file holds; clients that sign in meanwhile
  are logged as `Client not kept across restarts` and live in memory
  only. They are unknown after the restart that follows the repair, so
  their users have to delete the connector and create it again. Repair
  the file, or remove it, and restart. A failed write is logged, its
  temporary file is removed, the clients stay in memory and the next
  token issued to a saved client tries again. Stopping the server and
  deleting the file, or the volume, forgets every client, which is what
  every restart did before ADR-029.
- **The server rewrites the whole clients file from memory.** An entry
  edited or removed by hand while `mcp_server` runs comes back with the
  next write. A file put in place while it runs, such as a restored copy,
  is replaced the same way. Stop the container first, and check the
  edited file with `jq` before starting it: a file that does not parse is
  not loaded. `jq` does not see everything: an entry that parses but does
  not validate also stops the server from saving clients, and an entry
  whose dates read as more than 365 days old is dropped at the start and
  the file rewritten without it.
- **Exactly one `mcp_server` process.** A second worker or replica would
  not know the first one's tokens, nor any client registered or saved
  after it started, because the file is read only at start, and requests
  would fail with 401 at random. Each would also replace the clients
  file with its own list. The research judged memory storage fine up to
  about 50 users and suggested Redis or SQLite beyond that.
- **`docker compose run` on one service starts its dependencies.** A one-off
  `docker compose run --rm mcp_server ...` tries to start Qdrant on port 6333
  and fails if another Qdrant already holds it. Use `docker run` on the built
  image for one-off checks.
- **A deploy can restart more than the service that changed.** On 2026-12-29
  only `mcp_server` code had changed, but the previous build was nine months
  old and Docker no longer had its cache. `docker compose up -d --build`
  rebuilt both images from scratch, installed the newest release of every
  library and recreated the indexer too. Qdrant and Dozzle, which use
  published images, were not touched. The indexer kept its state because it
  lives in a volume. Since ADR-028 a rebuild installs the pinned versions,
  but it can still recreate both containers: the evening deploy of
  2026-12-30 changed no indexer code and recreated the indexer too.
- **`constraints.txt` is copied first in both Dockerfiles.** Changing any
  pin therefore rebuilds both images, even for a package only one of them
  uses.
- **The Qdrant health check is a bash TCP probe,** not `wget` or `curl` as
  first planned. The planned form had to be replaced.
- **One Compose file plus an override.** `docker-compose.yml` serves
  production and is the base for development. Development differences go in
  `docker-compose.override.yml`, which Compose loads on its own and which is
  gitignored. A separate development file was rejected because it needs `-f`
  on every command.
- **Losing the `indexer_state` volume is safe but slow.** The indexer starts
  again from the lookback window; duplicates are skipped before embedding.
  Only `docker compose down -v` destroys the Qdrant data.
- **Losing the `mcp_server_state` volume costs every ChatGPT user a new
  connector.** `docker compose down` and a deploy keep it;
  `docker compose down -v` or replacing the VM loses it, and the server
  then starts with no saved clients. To forget the saved clients alone,
  remove the `mcp_server` container and then that one volume, and start
  the service again. Docker refuses to remove a volume while a container
  uses it, even a stopped one, and `down -v` would take the Qdrant data
  with it.

## Indexer and search

- **Why the indexer stores the cycle's start time,** not its end time, as the
  cursor: email that arrives while a cycle is running is picked up by the next
  one. Reprocessing the overlap is harmless because duplicates are skipped.
- **Full-text indexes** use the word tokenizer, lowercase, minimum token
  length 2. Email addresses are expected to split on `.` and `@`, which is
  what makes a surname inside an address findable.
- **The code creates both a keyword and a full-text index on `from`.** The
  sender filter now uses text matching.
- **The body preview was once empty in every result** because the indexer
  built its records without the body. The fetch now includes it. Whether the
  points indexed before that fix were ever re-embedded is not recorded. Point
  IDs are deterministic and existing points are skipped, so they are never
  refreshed on their own.
- **Adding a payload index to a populated collection is non-destructive.**
  Qdrant builds it over the existing points. `ensure_collection()` creates the
  indexes, and only the indexer calls it, so a new index appears when the
  indexer restarts.
- **`to` is a list of strings.** Qdrant indexes each element separately. If
  full-text matching on the list had failed, the fallback was to store the
  recipients as one concatenated string.
- **How the two searches are merged.** Semantic hits come first, because only
  they have a score. Metadata hits are ordered newest first, get score 0.0 and
  `match_type: "metadata"`, and only fill the places left under the limit. When
  the semantic search fills the limit, exact name matches are dropped.
- **The 6000-character body limit is far below the model's ceiling.**
  `text-embedding-3-small` accepts 8191 tokens; 6000 characters is roughly
  1500 to 2000.
- **Checking Qdrant by hand,** on the VM's loopback port: the collection's
  `payload_schema` shows which indexes exist, and a scroll that returns only
  `body_preview` and `message_id` shows whether previews are stored.
- **The collection held about 2,255 points on 2026-03-28.** It is the only
  size figure on record.
- **`clean_body()` lives in the IMAP client module** and the embeddings
  module imports it from there. Moving it to a utilities module was suggested
  and not done.

## IMAP

- **The mail server is not part of this project.** It is an existing Dovecot
  managed through a hosting panel. The project does not configure it.
- **The mail server limits simultaneous connections per user.** Dovecot's
  default is 10 per user and IP (`mail_max_userip_connections`, in
  `conf.d/20-imap.conf`; raise it there if the limit is ever hit). The
  practical limit was never measured. With the current code the limit is hard
  to reach: `mcp_server` runs one tool call at a time (see the sync-tools note
  above), so it holds one IMAP connection at a time, and the indexer holds one
  more while it runs.
- **The timeout in force is 30 s, not 60 s.** `MailBox(timeout=30)` sets the
  timeout of the connection's socket for its whole life.
  `socket.setdefaulttimeout(60)` is called afterwards and only affects sockets
  created later, so the 60 s "operation" value never applies to the IMAP
  connection. There is no overall deadline for `get_thread` either, although
  the plan asked for 60 s in total.
- **`socket.setdefaulttimeout` is process-wide.** The IMAP client sets and
  resets it around its calls, so while a fetch runs it also applies to any
  other socket the process opens.
- **Reconnection is attempted once,** and only in `fetch_since`.
- **Header searches need `H(name, value)`** in imap-tools. The first attempt
  used another form and had to be fixed.
- **Thread lookup depends on `SEARCH HEADER References`.** Dovecot usually
  supports it, but a panel-managed configuration may differ. The plan said to
  test it early; no result is recorded.

## Proxmox and Terraform

- **Debian 12 cloud images panic on disk resize without a serial device.** The
  VM definition adds one.
- **Do not enable the QEMU guest agent** unless the image has it installed.
  Without the agent Proxmox cannot shut the VM down cleanly, which is why the
  VM has `stop_on_destroy = true`.
- **LVM-backed datastores cannot hold snippets or uploaded files.** Use a
  directory-based datastore for them.
- **The provider needs SSH access to the Proxmox host** to upload files and
  snippets, not only the API token. The provider block has no SSH settings,
  and the README has the network snippet uploaded by hand.
- **The cloud image is downloaded with `content_type = "import"`.** Proxmox
  would not accept the qcow2 image under its own name as an ISO upload; the
  first plan renamed it to `.img`.
- **VM size:** 2 vCPU, 4 GB RAM, 40 GB disk. A 1536-dimension float32 vector
  is about 6 KB, so 100,000 emails take about 1.2 GB with Qdrant's overhead.
- **Rotating the VM login key** (`infra/ssh/mailrag`, not the GitHub deploy
  key of ADR-022): generate a new pair, put the public key in
  `terraform.tfvars`, then either apply Terraform again (cloud-init injects
  the key) or edit the deploy user's `authorized_keys` on the VM by hand.
  Whether applying replaces the VM was not checked.
- **`required_version >= 1.5`** was chosen as a floor because 1.5 introduced
  `import` blocks and is widely available. The wrapper pins the version
  actually used.
- **The provider lock file is versioned on purpose,** as HashiCorp recommends.

## Ansible

- **`reset_connection` after adding the user to the `docker` group.** Without
  it the same SSH session keeps the old group list and `docker compose` fails
  with permission denied.
- **The readiness check is a real MCP `initialize` request,** retried for up
  to 150 s, instead of a fixed pause. It proves the server answers, not that
  its dependencies work; see ADR-017.
- **The role is called `deploy`,** not `app`, to avoid confusion with the
  top-level `app/` directory.
- **A new environment variable must be added in two places:**
  `app/.env.example` and the deploy role's `env.j2` template (with its value
  in `group_vars` or the vault). The production `.env` is rendered only from
  the template, so a variable added only to the example never reaches
  production.
- **`host_key_checking = False`** is acceptable here because the VM is freshly
  provisioned and single-tenant. Reconsider in a shared environment.
- **The wrapper passes `--private-key`,** which overrides `private_key_file`
  in `ansible.cfg`. It copies the key first because bind mounts under WSL do
  not preserve Unix permissions.
- **Check mode still contacts GitHub from the VM.** `--check --diff` fetches
  the new commit into the VM's clone to compute the diff. The deployed files
  do not change.

## Local tooling

- The wrapper scripts need `python3` or `uv`. `zz-tools/hash-password` and
  `zz-tools/lock-deps` run through `uv` only.
- `zz-tools/lock-deps` keeps the existing pins unless told to upgrade, so
  adding a dependency does not move the others. The same file works as a
  pip constraints file (`-c`) and as a requirements file, which is how the
  test commands use it.
- The Ansible wrapper needs an `ssh` client; it stops with a clear message if
  there is none. `zz-tools/tf` skips its DNS check, with a warning, when `dig`
  is missing. That check is what blocks `tf apply` when the domain does not
  point at the VM.
- With `uv`, the Ansible virtualenv is created with Python 3.13, the version
  the previous virtualenv ran on. Newer interpreters were not tried with this
  Ansible release.
- The tools directory is named `zz-tools` so that it sorts last in listings.
  `zz-private/`, gitignored, follows the same idea for local private material.
- `FastMCP` takes the host and port in its constructor, not in `run()`. The
  first plan passed them to `run()`.

## References

The sources the planning cited for the statements above. None was fetched
again when these notes were written, so a link may have moved.

- MCP authorization specification:
  <https://modelcontextprotocol.io/specification/draft/basic/authorization>
- MCP specification changelog:
  <https://modelcontextprotocol.io/specification/2025-11-25/changelog>
- MCP Python SDK: <https://github.com/modelcontextprotocol/python-sdk>.
  Issue 702 discusses custom Starlette middleware against the built-in
  provider.
- OpenAI, Apps SDK authentication guide:
  <https://developers.openai.com/apps-sdk/build/auth>
- OpenAI, MCP server guide: <https://developers.openai.com/api/docs/mcp>
- OpenAI community, ChatGPT registering with `token_endpoint_auth_method:
  none` and expecting a secret:
  <https://community.openai.com/t/mcp-with-oauth-dynamic-registration-chatgpt-registers-with-token-endpoint-auth-method-none-but-still-expects-a-client-secret/1366118>
- OpenAI community, the "OAuth Client ID" field:
  <https://community.openai.com/t/oauth-client-id-is-no-longer-optional/1367103>
- OpenAI community, troubleshooting the ChatGPT connector's OAuth:
  <https://community.openai.com/t/resolved-trouble-with-chatgpt-connector-oauth-detailed/1359112>
- Obsidian Security, common MCP OAuth pitfalls:
  <https://www.obsidiansecurity.com/blog/when-mcp-meets-oauth-common-pitfalls-leading-to-one-click-account-takeover>
- Client ID Metadata Documents (SEP-991), a write-up:
  <https://kane.mx/posts/2025/mcp-oauth-sep-991-simplified-registration/>
- bcrypt 5.0.0 breaking change: <https://github.com/pyca/bcrypt/issues/677>
- Qdrant full-text indexes:
  <https://qdrant.tech/documentation/concepts/indexing/#full-text-index>
