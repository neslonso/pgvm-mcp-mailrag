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

`OAuthProvider` is a thin layer over two objects: `OAuthStore`, which keeps
clients, authorization codes and tokens in memory, and `SharedSecretVerifier`,
which recognises the shared token. Since ADR-029 the store also keeps on disk
the clients someone signed in through; codes and tokens are in memory only.
The provider never checks a password. `OAuthUsers` checks a username and
password against a JSON file and is used only by the login routes. The SDK
serves `/authorize`, `/token`, `/register`, `/revoke` and the metadata
endpoints; the project adds only `/login`, and since ADR-030 a middleware
that answers one request in the SDK's place: a browser that brings an
unknown client ID to `/authorize` gets a page that says to delete the
connector and create it again. `authorize()` redirects the
browser to `/login` with every OAuth parameter in the query string, so the
server keeps no session. `/login` can also be requested directly, so the
handler checks those parameters again, against the registered client, before
it shows the form or looks at a password (`LOGIN-06`). A request that fails
the check gets a 400 page: the one of ADR-030 if it names a client the store
does not have, a general one otherwise. After a successful login the handler
tells the store to keep the client across restarts (ADR-029), stores an
authorization code and redirects to the client.

The research before the work recommended keeping pending authorizations in a
server-side dictionary keyed by a session token. Its known cost was that
abandoned flows pile up and need a cleanup after ten minutes. The owner chose
the stateless query string instead, on the argument that these values
(`state`, `code_challenge`, `redirect_uri`, `client_id`, `scope`) are public
by design: they already travel in the browser's URL at `/authorize`. That
argument is about confidentiality only. Since 2026-12-30 the second check
at `/login` holds `client_id`, `redirect_uri` and `scope` to the registered
client, so a hand-made `/login` URL is worth no more than a hand-made
`/authorize` URL. `state`, `code_challenge`, `resource` and
`redirect_uri_provided_explicitly` are still used as sent.

## Who decided what

The project rule is not to reverse an accepted decision without the owner's
approval. Not every `D-xx` was the owner's own choice:

| Phase | Chosen by the owner | Left to the implementer or picked as a default |
|-------|---------------------|-----------------------------------------------|
| 1 | None individually | All five (the phase ran with the recommended defaults selected automatically) |
| 2 | D-01 to D-08, D-11, D-12 | D-10 and D-13 were delegated, with the default path of the users file. D-09 was not discussed |
| 3 | D-01, D-02, D-04, D-05, D-09 | D-03, D-06, D-07, D-08, D-10, D-11 |
| 4 | D-01 (visual style), D-03, D-04 and D-05 (Post-Redirect-Get), D-06 | Template location, exact styling, how `code_challenge_method` travels |
| 5 | D-02 | D-01 was delegated: the owner asked for the best balance of code quality, readability and simplicity |
| 6, 7, 8 | None | All of them (automatic defaults, never discussed) |

## Phase 1: token store

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | `secrets.token_urlsafe(32)` for every opaque value: access tokens, refresh tokens, authorization codes and client secrets. 43 characters, 256 bits | As written for tokens and codes. Not for client secrets in production: the SDK generates the client ID with `uuid4()` and the secret with `secrets.token_hex(32)`, and the store's own `register_client()` is used only by tests |
| D-02 | Lazy expiry: check the TTL on read and return `None` if expired. No background cleanup, because volume is low and a restart clears memory anyway | As written for codes and tokens. Since ADR-029 a restart no longer clears the clients someone signed in through, as one restart in production showed on 2026-12-30; their 365-day rule is applied the same lazy way, on read, at load and before each write |
| D-03 | TTLs as constants: authorization code 10 min (the OAuth convention for a short, single-use code), access token 1 h (a balance of security and convenience), refresh token 24 h. Not configurable by environment (deferred as `HARD-02`) | As written. The research had recommended 7 days for the refresh token; why 24 h was adopted is not recorded |
| D-04 | No locking. FastMCP runs a single-threaded event loop and dict operations are atomic | As written. The clients file of ADR-029 is written from that same loop, one write at a time, with no lock. It relies on there being a single server process |
| D-05 | Store the SDK's own types. Tokens were to be custom dataclasses | Differs: tokens are stored as the SDK's `AccessToken` and `RefreshToken` directly. They already have exactly the fields needed, and a custom layer would add a conversion step and a chance of mismatched fields. The store never builds an `OAuthToken`; the provider does that at exchange time |

Rejected: `uuid4()` for tokens (122 bits of entropy; OAuth 2.1 asks for at
least 128 and recommends 160), `secrets.token_hex(32)` (64 characters, not
URL-oriented), a background expiry thread, a hybrid of lazy expiry plus a
periodic sweep, a TTL cache library (a dependency for about three lines of
code), explicit locks, plain dicts with no type layer.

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
| D-06 | Hashes are generated with `zz-tools/hash-password` or a documented one-liner; both apply the pre-hash | Partly. The script exists. The one-liner is only printed by the script itself after it has run; it is in no document, and it reads the password with `input()`, which shows it on screen |
| D-07 | Reload the file on every `authenticate()` call, so users change without a restart | As written. In production the file is a single-file bind mount, see [technical-notes.md](technical-notes.md#docker) |
| D-08 | Missing file: log a warning and reject. The shared secret keeps working | As written |
| D-09 | Malformed JSON: log an error and reject, never crash mid-request | As written |
| D-10 | Username case sensitivity was left open | Resolved as case-insensitive: usernames are lowercased on lookup |
| D-11 | Disabled user: reject and log a warning, to help auditing | As written |
| D-12 | Empty password: reject before calling bcrypt | As written |
| D-13 | Unknown username: compare against a precomputed dummy hash so the response time does not reveal which usernames exist | As written |

Rejected: silently truncating long passwords, rejecting passwords over 72
bytes, a list of user objects instead of a keyed object, loading the file once
at startup, refusing to start when the file is missing, creating an empty
users file when it is missing, a relative default path for the file, the wider
pin `bcrypt>=4.0`, 10 or 14 bcrypt rounds, letting bcrypt decide on an empty
password, treating a disabled user exactly like an unknown one, `argon2-cffi`,
`passlib` (unmaintained, breaks with bcrypt 4). The reasons that are on record
are in [technical-notes.md](technical-notes.md#passwords).

## Phase 3: provider

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | `authorize()` returns a URL to `/login` carrying the OAuth parameters in the query string. No server-side session | As written, with a different parameter set: `client_id`, `redirect_uri`, `code_challenge`, `redirect_uri_provided_explicitly`, and `state`, `scope`, `resource` when present. `code_challenge_method` is not passed, and must not be "fixed": the SDK accepts only `S256` and gives the provider no method to forward |
| D-02 | `/login` lives on the same server and port as FastMCP | As written |
| D-03 | The login URL is absolute, built from `MCP_SERVER_URL` | As written |
| D-04 | `load_access_token()` checks the shared secret first, then the OAuth store | As written |
| D-05 | A shared-secret match returns `AccessToken(client_id="operator", scopes=["read"])` | As written |
| D-06 | How to reuse `SharedSecretVerifier` was left open | Resolved: an instance is passed to the provider's constructor |
| D-07 | Refreshing rotates tokens: revoke the old pair, issue a new pair | As written since 2026-12-29. Until then the method lacked the `scopes` parameter the SDK passes, so no refresh ever succeeded. The new access token takes the requested scopes; the new refresh token keeps those of the one it replaces (RFC 6749, section 6) |
| D-08 | Authorization codes are single-use | As written: the code is deleted when exchanged |
| D-09 | A single scope, `read` | As written |
| D-10 | Implement revocation if cheap | Implemented. Presenting either token revokes both; the pairing is kept in the provider |
| D-11 | Test strategy was left open | Resolved: tests use real store and provider objects, not mocks |

Rejected: a server-side session dictionary for pending authorizations,
serving the form from `authorize()` itself, checking the OAuth store before
the shared secret, more than one scope. Also, for D-07 and D-10: revoking only
the old access token on refresh; skipping paired revocation, which leaves the
other token valid until it expires; finding the pair by scanning tokens by
client ID; keeping the pair map in the store (pairing was judged
orchestration, not storage). For D-06: repeating the shared-secret comparison
inside the provider. For client registration: writing to the store's client
dictionary directly, or a flag on the store's `register_client()` to skip ID
generation.

D-07 and D-10 are not only convenience. The SDK's provider protocol says a
refresh should rotate both tokens and a revocation should remove both.

Added after the planning was closed and recorded nowhere else:
`register_client()` assigns `scope="read"` to a client registered without
scopes. ChatGPT registers without them, and `/authorize` then rejected
`scope=read`. The SDK has an option that does the same,
`ClientRegistrationOptions(default_scopes=["read"])`; it was not used.

## Phase 4: login flow

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | A centred card with a shadow on a soft background. No logo, no service name, no branding. The owner removed the identity on purpose; do not add the product name | As written |
| D-02 | The form shows the requesting client's name and the scopes | As written. Until 2026-12-30 a `client_id` that is not registered was shown as the raw ID; the research had offered a generic label or rejecting the request. Since then the request is rejected with a 400 page that repeats nothing from the URL (`LOGIN-06`); since ADR-030 that page says to delete the connector and create it again. A registered client without a name is shown by its ID |
| D-03 | `/login` handles GET and POST on the FastMCP app | As written, mounted with `mcp.custom_route()` (phase 5, D-02) |
| D-04 | Post-Redirect-Get on failure: redirect to `/login?error=invalid_credentials` plus the OAuth parameters | As written |
| D-05 | This avoids the browser's "resubmit form?" prompt on refresh | As written. Checked only through a test client, never in a browser |
| D-06 | OAuth parameters travel in the query string of the form's `action`. The POST body holds only username and password | As written. Since 2026-12-30 GET and POST check them against the registered client before using them (`LOGIN-06`) |
| D-07 | On success, create an authorization code in the store and redirect to `redirect_uri` with `code` and `state` | As written. The redirect goes to the URI as the client registered it, and the code carries the scopes that passed the check. Since ADR-029 the handler first calls `record_sign_in()`, which writes the client to disk the first time someone signs in through it |

Rejected: re-rendering the form on POST with hidden fields, hidden fields in
general (they would put OAuth parameters next to the credentials), an ASGI
wrapper in front of the SDK, a separate port for the login page, submitting
the form with JavaScript (Post-Redirect-Get is simpler and works without it).
Visual styles not chosen: a bare white page, the same card with the service
name, a fully branded page. The owner accepted the costs of Post-Redirect-Get
knowingly: one more round trip, a longer query string, slightly more code.

The ASGI wrapper was rejected here as a place for the login page; this
folder does not record why. Since ADR-030 the app has an ASGI middleware in
front of the SDK for another purpose, the page of ADR-030 at `/authorize`.
`/login` is still a custom route, as D-03 says.

## Phase 5: wiring

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | Create the store, the users helper and the provider at module level in `main.py` | As written. Since ADR-029 the store is created with the path in `OAUTH_CLIENTS_FILE`, so it reads the clients file when `main.py` is imported. Since ADR-030 the server is given the same store, as `client_store` |
| D-02 | Mount `/login` with `mcp.custom_route()`, after creating `mcp` and before `mcp.run()` | As written. Since ADR-030 `mcp` is a `MailragFastMCP`, a subclass of `FastMCP` that adds a middleware to the app; the route is mounted and the server run in the same way |
| D-03 | Pass `auth_server_provider=OAuthProvider(...)` instead of `token_verifier=...` | As written. Since ADR-030 the arguments go to `MailragFastMCP`, which hands them to `FastMCP` unchanged |
| D-04 | `ClientRegistrationOptions(valid_scopes=["read"])` | As written, with `enabled=True`, which is required |

Rejected: a factory function for the provider, lazy singletons as in
`tools.py`, a startup hook for the route, and declaring the route in `main.py`
with the handlers imported from `login.py` (it would import private functions
and split the login logic across two files). Module-level creation won for
D-01 because `main.py` already created the verifier that way.

## Phase 6: Docker

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | The existing `COPY mcp_server/ /app/` already includes `templates/` | As written |
| D-02 | Mount `oauth_users.json` read-only at `/app/oauth_users.json`, like `accounts.json` | As written |
| D-03 | `OAUTH_USERS_FILE` defaults to `/app/oauth_users.json` | As written |
| D-04 | `jinja2>=3.1,<4` and `bcrypt>=4.1,<5` install on `python:3.12-slim` without build tools | As written |

Added by ADR-029, after this phase: the named volume `mcp_server_state`,
mounted at `/app/state`, holds the clients file. Until then `mcp_server` had
only read-only mounts. Compose created the volume in production on the
evening deploy of 2026-12-30.

## Phase 7: Nginx

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | One regex location for `/authorize`, `/token`, `/register`, `/revoke` | As written. Since ADR-030 one answer of `/authorize` is an HTML page; the location did not change, and the page reached a browser through it in production on 2026-12-30 |
| D-02 | `/login` has its own location, because it serves HTML and might need its own cache directives | As written. No cache directive was ever added |
| D-03 | One prefix location `/.well-known/` for both metadata endpoints | As written |
| D-04 | New locations use the same proxy settings as `/mcp` | As written, without the long read timeout |
| D-05 | Nginx adds or removes no CORS or `WWW-Authenticate` headers; the SDK sets them | As written |
| D-06 | Keep `location / { return 444; }` as the catch-all | As written |
| D-07 | The locations go in both the TLS server block and the pre-certificate HTTP block | As written |
| D-08 | Add `OAUTH_USERS_FILE` to the production environment template, as a fixed value. It is a path inside the container that never varies, so an Ansible variable was rejected as needless | As written. The value equals the code's default. `OAUTH_CLIENTS_FILE` was added the same way (ADR-029) |

## Phase 8: testing

| ID | Decision | In the code |
|----|----------|-------------|
| D-01 | The unit tests of phases 1 and 2 cover `TEST-01` and `TEST-02` | As written |
| D-02 | `TEST-03` to `TEST-05` need deployed infrastructure and are documented as manual procedures | Delivered as `zz-tools/test-oauth.sh` |
| D-03 | Check that the shared secret still works after the switch | Unit test plus a section of the script |
| D-04 | Document the complete browser flow with curl equivalents | Partial: the script has no curl for `/authorize` or the login POST; those steps are done in a browser. It has no step for refresh or revocation |
| D-05 | Document how to connect ChatGPT | The script prints the instructions, which were written without a ChatGPT account to try them on |

An automated test of the whole stack was left as an open question in this
phase and the provider-level test was chosen without trying. It is possible;
see [technical-notes.md](technical-notes.md#testing-the-sdk-integration).

## Out of scope, with reasons

| Not built | Reason |
|-----------|--------|
| Persistent token storage | Few users and rare restarts; signing in again is acceptable. Tokens would often have expired anyway between restarts. It also means a single server process, see [technical-notes.md](technical-notes.md#docker). Still not built for codes and tokens. Registered clients were in memory for the same reasons until 2026-12-30, when losing them turned out to cost a new connector and not only a sign-in; those someone signed in through are now kept on disk (ADR-029) |
| Scopes beyond `read` | Every client needs the same full access |
| Admin UI for users or clients | A JSON file is enough for a handful of users |
| Client ID Metadata Documents | Draft spec; ChatGPT still uses dynamic registration. Building it early would mean two registration paths. Revisit when ChatGPT adopts it |
| OpenID Connect discovery | ChatGPT uses OAuth server metadata (RFC 8414) |
| JWT access tokens | Opaque tokens are simpler and can be revoked without a denylist. The SDK's `load_access_token()` already assumes a lookup |
| Per-user mailbox isolation | Every authorized user sees the same shared mailboxes |
| Audience validation of the `resource` indicator (RFC 8707) | Single server; a token in the store is already bound to it. This departs from the MCP spec, which says the server must validate it, and newer SDK versions start to enforce it; see [technical-notes.md](technical-notes.md#rules-the-code-depends-on) |
