# OAuth decisions (`D-xx`)

The OAuth work of April 2026 was built in eight phases. Each phase numbered
its decisions from `D-01`, so the same number means different things in
different files. Find the phase from the file first.

## Which phase a `D-xx` comment refers to

| File containing the comment | Phase |
|-----------------------------|-------|
| `app/mcp_server/oauth_store.py` | [1, token store](#phase-1-token-store) |
| `app/mcp_server/oauth_users.py`, `tests/test_oauth_users.py` | [2, users](#phase-2-users) |
| `app/mcp_server/oauth_provider.py`, `tests/test_oauth_provider.py` | [3, provider](#phase-3-provider) |
| `app/mcp_server/login.py` | [4, login flow](#phase-4-login-flow) |
| `app/mcp_server/main.py` | [5, wiring](#phase-5-wiring) |

Two exceptions: `tests/test_login.py` and `tests/test_oauth_flow.py` cite
`D-03` meaning phase 2 (the SHA-256 pre-hash), not their own phase.

Phases 6 to 8 have decisions too, but no code comment cites them.

Each decision below says whether the code follows it. "As written" means it
was checked against the code on 2026-12-22.

## Design in one paragraph

`OAuthProvider` is a thin layer over two helpers. `OAuthStore` keeps clients,
authorization codes and tokens in memory. `OAuthUsers` checks a username and
password against a JSON file. The SDK serves `/authorize`, `/token`,
`/register`, `/revoke` and the metadata endpoints; the project adds only
`/login`. `authorize()` redirects the browser to `/login` with every OAuth
parameter in the query string, so the server keeps no session. After a
successful login the handler stores an authorization code and redirects to the
client. An earlier design kept pending authorizations in a server-side
dictionary keyed by a session token; it was dropped in favour of the stateless
query-string approach.

## Phase 1: token store

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | `secrets.token_urlsafe(32)` for every opaque value: access tokens, refresh tokens, authorization codes | As written |
| D-02 | Lazy expiry: check the TTL on read and return `None` if expired. No background cleanup | As written |
| D-03 | TTLs as constants: authorization code 10 min, access token 1 h, refresh token 24 h. Not configurable by environment (deferred as `HARD-02`) | As written |
| D-04 | No locking. FastMCP runs a single-threaded event loop and dict operations are atomic | As written |
| D-05 | Store the SDK's own types. Tokens were to be custom dataclasses | Differs: tokens are stored as the SDK's `AccessToken` and `RefreshToken` directly, with no custom classes |

Rejected: `uuid4()` for tokens (122 bits of entropy against 256), a
background expiry thread, a TTL cache library, explicit locks.

Discovered while building: an access token created with TTL 0 was still valid
within the same second when the comparison truncated the clock to an integer.
The store compares against `time.time()` without truncating.

## Phase 2: users

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | bcrypt with the default work factor, 12 rounds | As written |
| D-02 | Pin `bcrypt>=4.1,<5` | As written |
| D-03 | Hash the password with SHA-256 before bcrypt. The hex digest is 64 characters, always under bcrypt's 72-byte limit. Anything that generates hashes must do the same | As written |
| D-04 | `oauth_users.json` is an object keyed by username. Prevents duplicates and gives direct lookup | As written. The versioned `vault.yml.example` contradicts it, see [backlog.md](backlog.md) |
| D-05 | Each user has `password_hash` and `enabled` (default true). No roles, no display name | As written |
| D-06 | Hashes are generated with `zz-tools/hash-password` or a documented one-liner; both apply the pre-hash | As written |
| D-07 | Reload the file on every `authenticate()` call, so users change without a restart | As written. In production the file is a single-file bind mount, see [technical-notes.md](technical-notes.md#docker) |
| D-08 | Missing file: log a warning and reject. The shared secret keeps working | As written |
| D-09 | Malformed JSON: log an error and reject, never crash mid-request | As written |
| D-10 | Username case sensitivity was left open | Resolved as case-insensitive: usernames are lowercased on lookup |
| D-11 | Disabled user: reject and log a warning, to help auditing | As written |
| D-12 | Empty password: reject before calling bcrypt | As written |
| D-13 | Unknown username: compare against a precomputed dummy hash so the response time does not reveal which usernames exist | As written |

Rejected: silently truncating long passwords, rejecting passwords over 72
bytes, a list of user objects instead of a keyed object, loading the file once
at startup, refusing to start when the file is missing, `passlib`
(unmaintained, breaks with bcrypt 4).

## Phase 3: provider

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | `authorize()` returns a URL to `/login` carrying the OAuth parameters in the query string. No server-side session | As written, with a different parameter set: `client_id`, `redirect_uri`, `code_challenge`, `redirect_uri_provided_explicitly`, and `state`, `scope`, `resource` when present. `code_challenge_method` is not passed |
| D-02 | `/login` lives on the same server and port as FastMCP | As written |
| D-03 | The login URL is absolute, built from `MCP_SERVER_URL` | As written |
| D-04 | `load_access_token()` checks the shared secret first, then the OAuth store | As written |
| D-05 | A shared-secret match returns `AccessToken(client_id="operator", scopes=["read"])` | As written |
| D-06 | How to reuse `SharedSecretVerifier` was left open | Resolved: an instance is passed to the provider's constructor |
| D-07 | Refreshing rotates tokens: revoke the old pair, issue a new pair | As written. The method signature has a defect, see [backlog.md](backlog.md) |
| D-08 | Authorization codes are single-use | As written: the code is deleted when exchanged |
| D-09 | A single scope, `read` | As written |
| D-10 | Implement revocation if cheap | Implemented. Presenting either token revokes both; the pairing is kept in the provider |
| D-11 | Test strategy was left open | Resolved: tests use real store and provider objects, not mocks |

Rejected: a server-side session dictionary for pending authorizations,
serving the form from `authorize()` itself, checking the OAuth store before
the shared secret, more than one scope.

Added after the planning was closed and recorded nowhere else:
`register_client()` assigns `scope="read"` to a client registered without
scopes. ChatGPT registers without them, and `/authorize` then rejected
`scope=read`.

## Phase 4: login flow

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | A centred card with a shadow on a soft background. No logo, no service name, no branding | As written |
| D-02 | The form shows the requesting client's name and the scopes | As written |
| D-03 | `/login` handles GET and POST on the FastMCP app | As written, mounted with `mcp.custom_route()` (phase 5, D-02) |
| D-04 | Post-Redirect-Get on failure: redirect to `/login?error=invalid_credentials` plus the OAuth parameters | As written |
| D-05 | This avoids the browser's "resubmit form?" prompt on refresh | As written |
| D-06 | OAuth parameters travel in the query string of the form's `action`. The POST body holds only username and password | As written |
| D-07 | On success, create an authorization code in the store and redirect to `redirect_uri` with `code` and `state` | As written |

Rejected: re-rendering the form on POST with hidden fields, hidden fields in
general (they would put OAuth parameters next to the credentials), an ASGI
wrapper in front of the SDK, a separate port for the login page.

## Phase 5: wiring

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | Create the store, the users helper and the provider at module level in `main.py` | As written |
| D-02 | Mount `/login` with `mcp.custom_route()`, after creating `mcp` and before `mcp.run()` | As written |
| D-03 | Pass `auth_server_provider=OAuthProvider(...)` instead of `token_verifier=...` | As written |
| D-04 | `ClientRegistrationOptions(valid_scopes=["read"])` | As written, with `enabled=True`, which is required |

Rejected: a factory function for the provider, lazy singletons as in
`tools.py`, a startup hook for the route.

## Phase 6: Docker

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | The existing `COPY mcp_server/ /app/` already includes `templates/` | As written |
| D-02 | Mount `oauth_users.json` read-only at `/app/oauth_users.json`, like `accounts.json` | As written |
| D-03 | `OAUTH_USERS_FILE` defaults to `/app/oauth_users.json` | As written |
| D-04 | `jinja2>=3.1,<4` and `bcrypt>=4.1,<5` install on `python:3.12-slim` without build tools | As written |

## Phase 7: Nginx

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | One regex location for `/authorize`, `/token`, `/register`, `/revoke` | As written |
| D-02 | `/login` has its own location, because it serves HTML | As written |
| D-03 | One prefix location `/.well-known/` for both metadata endpoints | As written |
| D-04 | New locations use the same proxy settings as `/mcp` | As written, without the long read timeout |
| D-05 | Nginx adds or removes no CORS or `WWW-Authenticate` headers; the SDK sets them | As written |
| D-06 | Keep `location / { return 444; }` as the catch-all | As written |
| D-07 | The locations go in both the TLS server block and the pre-certificate HTTP block | As written |
| D-08 | Add `OAUTH_USERS_FILE` to the production environment template | As written |

## Phase 8: testing

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | The unit tests of phases 1 and 2 cover `TEST-01` and `TEST-02` | As written |
| D-02 | `TEST-03` to `TEST-05` need deployed infrastructure and are documented as manual procedures | Delivered as `zz-tools/test-oauth.sh` |
| D-03 | Check that the shared secret still works after the switch | Unit test plus a section of the script |
| D-04 | Document the complete browser flow with curl equivalents | Partial: the script has no curl for `/authorize` or the login POST; those steps are done in a browser |
| D-05 | Document how to connect ChatGPT | The script prints the instructions |

## Out of scope, with reasons

| Not built | Reason |
|-----------|--------|
| Persistent token storage | Few users and rare restarts; signing in again is acceptable |
| Scopes beyond `read` | Every client needs the same full access |
| Admin UI for users or clients | A JSON file is enough for a handful of users |
| Client ID Metadata Documents | Draft spec; ChatGPT still uses dynamic registration |
| OpenID Connect discovery | ChatGPT uses OAuth server metadata (RFC 8414) |
| JWT access tokens | Opaque tokens are simpler and can be revoked without a denylist |
| Per-user mailbox isolation | Every authorized user sees the same shared mailboxes |
| Audience validation of the `resource` indicator | Single server; a token in the store is already bound to it |
