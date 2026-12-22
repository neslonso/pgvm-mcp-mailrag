# Requirements

Requirement IDs appear in code comments, test names and `zz-tools/test-oauth.sh`.
This file says what each one asks for and whether the code meets it.

Status was checked by reading the code on 2026-12-22. Both unit test suites
pass (76 tests in `app/mcp_server/tests`, 46 in `app/shared/tests`). "Not
verified" means it needs a live deployment to check.

## Original system

### SEARCH: semantic email search

| ID | Requirement | Status |
|----|-------------|--------|
| SEARCH-01 | Search by natural-language query across all indexed accounts | Met |
| SEARCH-02 | Results include message ID, date, subject, sender, account, body preview and score | Met. The tools return the whole stored payload, not a fixed field list |
| SEARCH-03 | Filter by account IDs | Met |
| SEARCH-04 | Filter by sender | Met, with partial matching (ADR-027) |
| SEARCH-05 | Results limited: default 10, cap 20 | Met |
| SEARCH-06 | Minimum score 0.3, configurable | Partial. 0.3 is a code default; no tool parameter or environment variable changes it |

### THREAD: thread retrieval

| ID | Requirement | Status |
|----|-------------|--------|
| THREAD-01 | Given a message ID and account, return the full thread with body text | Met |
| THREAD-02 | Reconstruction by `References`, with a Qdrant fallback | Partial. See ADR-010 and the fallback defect in [backlog.md](backlog.md) |
| THREAD-03 | Sorted oldest first | Met |
| THREAD-04 | Full plain-text body, fetched live from IMAP | Met |

### RECENT: time-based retrieval

| ID | Requirement | Status |
|----|-------------|--------|
| RECENT-01 | Recent email by time window, default 7 days | Met |
| RECENT-02 | Filter by accounts and sender | Met, plus recipient |
| RECENT-03 | Newest first | Met |
| RECENT-04 | Body preview only, default limit 20 | Met |

### INDEX: indexing

| ID | Requirement | Status |
|----|-------------|--------|
| INDEX-01 | Continuous background indexing of every configured account | Met |
| INDEX-02 | Configurable polling interval, default 5 minutes | Met |
| INDEX-03 | Configurable initial lookback, default 2 years | Met |
| INDEX-04 | Embedding in batches of 50 | Met |
| INDEX-05 | Idempotent re-indexing | Met (ADR-008) |
| INDEX-06 | State kept per account across restarts | Met |
| INDEX-07 | Skip a failed account or batch and continue | Partial. A failed account is skipped; a failed batch aborts the rest of that account's cycle |

### AUTH: authentication

| ID | Requirement | Status |
|----|-------------|--------|
| AUTH-01 | Bearer token required on every MCP connection | Met for `/mcp`. The OAuth endpoints and `/login` are public by design |
| AUTH-02 | One shared token for all operators | Superseded by ADR-023. The shared token remains for Claude Desktop; OAuth users and tokens exist alongside it |
| AUTH-03 | HTTP 401 for a missing or invalid token | Enforced by the SDK. No test covers it; not verified |

### INFRA: infrastructure

| ID | Requirement | Status |
|----|-------------|--------|
| INFRA-01 | Terraform provisions the VM on Proxmox | Met |
| INFRA-02 | Ansible configures the VM: SSH hardening, Docker, Nginx, TLS, app deployment | Met |
| INFRA-03 | GitHub Actions deploys on push to `main` | Dropped (ADR-025) |
| INFRA-04 | All external traffic through Nginx on 443 with TLS | Met once the certificate exists |
| INFRA-05 | Qdrant and MCP server ports bound to 127.0.0.1 | Met |

### Non-functional

| ID | Requirement | Status |
|----|-------------|--------|
| NFR-SEC-01 | SSH by key only | Met |
| NFR-SEC-02 | `.env` with mode 600 and never committed | Met |
| NFR-SEC-03 | IMAP over TLS, port 993 | Met |
| NFR-SEC-04 | UFW allows 22, 80 and 443 only | Met |
| NFR-SEC-05 | Unattended security upgrades | Met |
| NFR-PERF-01 | Semantic search answers in under 2 seconds | Not verified |
| NFR-PERF-02 | Thread retrieval answers in under 5 seconds | Not verified |
| NFR-PERF-03 | IMAP timeouts: 30 s to connect, 60 s per operation | Met (ADR-016) |
| NFR-REL-01 | The indexer survives IMAP connection errors | Met: the account is skipped and retried next cycle |
| NFR-REL-02 | OpenAI errors: exponential backoff, 3 retries | Partial: 3 attempts in total, not 3 retries |
| NFR-REL-03 | Qdrant errors: exponential backoff, 3 retries, then abort the cycle | Not met. Qdrant calls are not retried |
| NFR-REL-04 | Unhandled exception: log, sleep 60 s, retry the main loop | Partial: it logs, sleeps 60 s and exits; the container restart policy brings it back |
| NFR-OPS-01 | Every service runs under Docker Compose | Met |
| NFR-OPS-02 | State survives restarts in named volumes | Met |
| NFR-OPS-03 | Logs available through `docker compose logs` | Met |

## OAuth support

The original planning tracked these as checkboxes. Eight of them (`PROV-01`
to `PROV-08`) were left marked as pending although the code was written; the
status below is the real one.

### STORE: token store (`oauth_store.py`)

| ID | Requirement | Status |
|----|-------------|--------|
| STORE-01 | In-memory clients with create, get and delete | Met |
| STORE-02 | Authorization codes with a 10-minute TTL | Met |
| STORE-03 | Access tokens with a configurable TTL, 1 h by default | Met. The TTL is a method parameter, not an environment variable |
| STORE-04 | Refresh tokens with a configurable TTL, 24 h by default | Met, same remark |
| STORE-05 | The store generates opaque random tokens and codes | Met |

### USER: users (`oauth_users.py`)

| ID | Requirement | Status |
|----|-------------|--------|
| USER-01 | Users loaded from `oauth_users.json` with bcrypt hashes | Met. The hash is bcrypt over a SHA-256 pre-hash |
| USER-02 | Authenticate a username and password against the hash | Met |
| USER-03 | File path configurable through `OAUTH_USERS_FILE` | Met |

### PROV: provider (`oauth_provider.py`)

| ID | Requirement | Status |
|----|-------------|--------|
| PROV-01 | Implement the 9 methods of `OAuthAuthorizationServerProvider` | Partial. All nine exist; `exchange_refresh_token` has the wrong signature, see [backlog.md](backlog.md) |
| PROV-02 | `load_access_token()` checks the shared secret, then the OAuth store | Met |
| PROV-03 | `register_client()` stores dynamic client registrations | Met. It keeps the SDK-generated IDs and adds `scope="read"` when the client sent none |
| PROV-04 | `authorize()` returns a URL to the login page | Met |
| PROV-05 | `exchange_authorization_code()` returns access and refresh tokens | Met |
| PROV-06 | `exchange_refresh_token()` rotates tokens | Partial, same defect as PROV-01. The `resource` value is also dropped on refresh |
| PROV-07 | `revoke_token()` removes both tokens of a pair | Met |
| PROV-08 | Authorization codes keep `code_challenge`, `redirect_uri` and `resource` | Met, in `login.py` and the store rather than in the provider |

### LOGIN: login flow (`login.py`, `templates/login.html`)

| ID | Requirement | Status |
|----|-------------|--------|
| LOGIN-01 | Login form at `/login`, a Jinja2 template with username and password | Met |
| LOGIN-02 | The form shows the client name and requested scopes | Met |
| LOGIN-03 | Inline error on failed authentication | Met |
| LOGIN-04 | On success, create a code and redirect with `code` and `state` | Met |
| LOGIN-05 | OAuth parameters survive the form submission | Met |

### WIRE: FastMCP integration (`main.py`)

| ID | Requirement | Status |
|----|-------------|--------|
| WIRE-01 | Pass `OAuthProvider` as `auth_server_provider` | Met |
| WIRE-02 | Client registration enabled with `valid_scopes=["read"]` | Met |
| WIRE-03 | The SDK generates both metadata endpoints | Met. Both answered 200 in production on 2026-12-21 |
| WIRE-04 | The shared secret keeps working for Claude Desktop | Met. Checked in production on 2026-12-21 with the test script |

### DOCK: Docker and configuration

| ID | Requirement | Status |
|----|-------------|--------|
| DOCK-01 | The image contains `templates/` | Met |
| DOCK-02 | `oauth_users.json` mounted read-only | Met |
| DOCK-03 | `.env.example` documents `OAUTH_USERS_FILE` | Met |
| DOCK-04 | `requirements.txt` includes `jinja2` and `bcrypt` | Met |

### NGINX: reverse proxy

| ID | Requirement | Status |
|----|-------------|--------|
| NGINX-01 to 04 | Proxy `/authorize`, `/token`, `/register`, `/revoke` | Met |
| NGINX-05, 06 | Proxy both `/.well-known/` metadata endpoints | Met |
| NGINX-07 | Proxy `/login` | Met |
| NGINX-08 | Pass CORS and `WWW-Authenticate` headers through untouched | No directive strips them. Not verified against live responses |

### TEST: testing

| ID | Requirement | Status |
|----|-------------|--------|
| TEST-01 | Unit tests for the store | Met, 25 tests |
| TEST-02 | Unit tests for users | Met, 13 tests |
| TEST-03 | The shared secret still works after the OAuth switch | Met: unit tests, and the script passed in production on 2026-12-21 |
| TEST-04 | Full OAuth flow tested by hand in a browser | Partly evidenced. On 2026-12-21 the script passed client registration and PKCE generation in production. Login, code exchange, a call with an OAuth token and refresh have no recorded run |
| TEST-05 | ChatGPT connection tested on the deployed endpoint | No recorded run. The script only prints instructions |

### HARD: hardening, deferred

| ID | Requirement | Status |
|----|-------------|--------|
| HARD-02 | Token lifetimes configurable by environment variable | Not built |
| HARD-04 | Structured logging of OAuth events | Partial: plain log lines for some events |

`HARD-01` and `HARD-03` are tracked in the private security notes.
