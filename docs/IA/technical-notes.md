# Technical notes

Behaviour of the libraries and tools around this project that is not obvious
from reading the code, and that shaped it. Most of it was learned from the MCP
SDK source (v1.26) during the OAuth work. Check it again when upgrading.

## MCP SDK: authentication

### Who does what

The SDK serves the OAuth endpoints itself once FastMCP receives an
`auth_server_provider`. The project supplies storage and the login page.

| The SDK does | The project does |
|--------------|------------------|
| PKCE S256 verification at `/token` | Stores `code_challenge` with the authorization code |
| Both metadata endpoints, from `AuthSettings` | Sets `issuer_url` and `resource_server_url` |
| Client authentication at `/token` | Stores the client the SDK hands over |
| CORS on the token, register and revoke endpoints | Nothing |
| Authorization-code expiry check | Sets `expires_at` when creating the code |
| Redirect URI validation at `/authorize` | Stores the redirect URIs from registration |
| Generates `client_id` and `client_secret` on registration | Saves the client as received |
| 401 with `WWW-Authenticate` on unauthenticated requests | Nothing |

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
  provider keeps an access-to-refresh mapping to revoke both.
- **Exchange methods return `OAuthToken`; `load_access_token()` returns
  `AccessToken`.** They are different types: `access_token` and relative
  `expires_in` against `token` and absolute `expires_at`. Returning the wrong
  one gives a 500 with a Pydantic error at `/token`.
- **`exchange_refresh_token()` takes three arguments:** client, refresh token
  and the requested scopes. Confirmed in SDK 1.26, 1.27 and 1.30. The project's
  method takes two; see [backlog.md](backlog.md).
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
  way to add routes that are part of an auth flow or public. The Starlette app
  does not exist until `mcp.run()`, so routes cannot be inserted into it
  beforehand.
- **Registration requires both grant types.** The SDK rejects a registration
  whose `grant_types` lack `authorization_code` or `refresh_token`. Useful to
  know when a registration returns 400.
- **Do not bind to localhost.** When the host is `127.0.0.1` or `localhost`
  the SDK turns on DNS-rebinding protection and rejects requests whose origin
  is not localhost. The server binds to `0.0.0.0` inside the container; Docker
  publishes the port on the VM's loopback only.
- **`required_scopes` is unset.** Any valid token is accepted. Every token
  gets `read` anyway.

### Protected-resource metadata path

The SDK serves this document at `/.well-known/oauth-protected-resource`
followed by the path of `resource_server_url`. Here that URL is the server
root, so there is no suffix. The planning assumed a `/mcp` suffix; the
production endpoint answered at the unsuffixed path on 2026-12-21. The Nginx
prefix location covers either form.

### Testing the SDK integration

- A test client built from `mcp._custom_starlette_routes` contains only the
  custom routes. It has none of the SDK's middleware or OAuth endpoints, so
  the unit tests cannot exercise `/authorize` or `/token`. The automated flow
  test calls the provider and the store directly. The full stack is only
  covered by `zz-tools/test-oauth.sh` against a deployed server.
- Create the test client with `follow_redirects=False`, or redirect headers
  cannot be inspected.
- Use bcrypt with 4 rounds in tests; 12 rounds makes the suite slow.

## Login form

- **303 for the failure redirect, 302 for success.** After a POST, 303 forces
  the browser to switch to GET. A 302 lets some clients repeat the POST and
  resend the credentials.
- **Autoescape must stay on.** The form shows the client name and scopes,
  which come from dynamic registration and are attacker-controlled text.
- **Carry every query parameter through the failure redirect.** Rebuilding
  the query from a hand-picked subset loses `resource` or
  `redirect_uri_provided_explicitly`, and the retry then fails at token
  exchange.
- **The template path is relative to the module** (`Path(__file__).parent /
  "templates"`), so it resolves the same in the container and locally.

## Passwords

- **bcrypt 5.0 raises `ValueError` for passwords over 72 bytes;** 4.x
  truncated silently. The pin `<5` and the SHA-256 pre-hash both guard
  against this. With the pre-hash in place the pin is belt and braces.
- **Both sides must pre-hash.** A hash generated without the SHA-256 step
  never verifies. `zz-tools/hash-password` applies it and checks its own
  output.
- **bcrypt 4 builds with Rust, not C.** If pip cannot find a wheel it needs a
  Rust toolchain. Wheels exist for `python:3.12-slim` on x86-64, so the image
  needs no build tools.
- **Do not use `passlib`.** Unmaintained and incompatible with bcrypt 4.

## ChatGPT as a client

Reported by others or observed during the work. Only the scope item is
confirmed by this project's own code history.

- It registers a new client on every connection, so a client ID is not a
  stable identity for a user or a device.
- It registers without scopes. `/authorize` then rejected `scope=read`; the
  provider now assigns `read` to clients registered without scopes.
- It needs `code_challenge_methods_supported: ["S256"]` in the server
  metadata, which the SDK provides.
- Community reports say it expects a `client_secret` in the registration
  response even when it asked for `token_endpoint_auth_method: none`. Not
  observed here.
- After a container restart its token is unknown to the server. A plain 401
  may not make it start the flow again; the user may have to disconnect and
  reconnect the server in ChatGPT. Not verified.

## Nginx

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
- **Location order in the file is for reading only.** Nginx picks exact
  matches, then the longest prefix, then regexes.
- **The 300 s read timeout is only on `/mcp`,** for long tool calls. OAuth
  requests finish in milliseconds and use the 60 s default.
- **The proxy settings are repeated in each location on purpose.** The
  template is small and a macro would hide what each route does.
- **The conditional template** (ADR-020) deploys twice on a first run: HTTP
  only, then again after Certbot obtains the certificate.

## Docker

- **A bind mount of a missing file creates a directory.** If
  `oauth_users.json` or `accounts.json` does not exist on the host when the
  stack starts, Docker creates a directory with that name. Logins then fail
  with a read error in the log.
- **A single-file bind mount follows the file's inode.** Tools that replace a
  file by writing a new one and renaming it, as Ansible's `template` module
  does, leave the running container looking at the old content. The users file
  is re-read on every login, but after a deploy that only rewrites it the
  `mcp_server` container must be restarted to see the change. This is standard
  Docker behaviour; it was not tested on this deployment.
- **`oauth_users.json` is mounted unconditionally,** although `.env.example`
  calls OAuth optional. The file must exist even when OAuth is unused.
- **Restarting `mcp_server` clears all OAuth state.** Clients, codes and
  tokens live in memory. ChatGPT users sign in again; Claude Desktop is not
  affected.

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
  built its records without the body. The fetch now includes it.

## IMAP

- **The mail server limits simultaneous connections per user.** Dovecot's
  default is 10 per user and IP (`mail_max_userip_connections`). Every
  `get_thread` call opens its own connection, so several operators opening
  threads on the same mailbox at once can hit the limit. The practical limit
  was never measured.
- **`socket.setdefaulttimeout` is process-wide.** The IMAP client sets and
  resets it around its calls. Harmless while each process does one thing at a
  time; it would leak into other clients under concurrency.
- **Reconnection is attempted once,** and only in `fetch_since`.

## Proxmox and Terraform

- **Debian 12 cloud images panic on disk resize without a serial device.** The
  VM definition adds one.
- **Do not enable the QEMU guest agent** unless the image has it installed.
- **LVM-backed datastores cannot hold snippets or uploaded files.** Use a
  directory-based datastore for them.
- **The provider can need SSH access to the Proxmox host** for some
  operations, not only the API token.
- **`required_version >= 1.5`** was chosen as a floor because 1.5 introduced
  `import` blocks and is widely available. The wrapper pins the version
  actually used.
- **The provider lock file is versioned on purpose,** as HashiCorp recommends.

## Ansible

- **`reset_connection` after adding the user to the `docker` group.** Without
  it the same SSH session keeps the old group list and `docker compose` fails
  with permission denied.
- **The readiness check is a real MCP `initialize` request,** retried for up
  to 150 s, instead of a fixed pause.
- **`host_key_checking = False`** is acceptable here because the VM is freshly
  provisioned and single-tenant. Reconsider in a shared environment.
- **The wrapper passes `--private-key`,** which overrides `private_key_file`
  in `ansible.cfg`. It copies the key first because bind mounts under WSL do
  not preserve Unix permissions.
- **Check mode still contacts GitHub from the VM.** `--check --diff` fetches
  the new commit into the VM's clone to compute the diff. The deployed files
  do not change.

## Local tooling

- The wrapper scripts need `python3` or `uv`. `zz-tools/hash-password` runs
  through `uv`.
- The Ansible wrapper needs an `ssh` client; it stops with a clear message if
  there is none. `zz-tools/tf` skips its DNS check, with a warning, when `dig`
  is missing. That check is what blocks `tf apply` when the domain does not
  point at the VM.
- With `uv`, the Ansible virtualenv is created with Python 3.13, the version
  the previous virtualenv ran on. Newer interpreters were not tried with this
  Ansible release.
