# CLAUDE.md — Agent Instructions

## Project

pgvm-mcp-mailrag is an MCP server that gives AI assistants semantic search
over shared IMAP mailboxes, so operators can draft replies with the email
history as context. An indexer embeds email into Qdrant; the MCP server exposes
search tools over Streamable HTTP. Claude Desktop connects with a shared Bearer
token and ChatGPT connects with OAuth 2.1, both through the same server.

The repository is public. The system runs in production on a single VM.

## Reference material

`docs/IA/` holds what cannot be read from the code. Use it as reference, not
as a status tracker; there is no state or roadmap file.

| File | Read it when |
|------|--------------|
| `docs/IA/decisions.md` | Before any architectural change. `ADR-xxx` comments in the code point here |
| `docs/IA/oauth-decisions.md` | Working on `app/mcp_server/oauth_*.py`, `login.py` or `main.py`. `D-xx` comments point here, and the numbering restarts per source file |
| `docs/IA/requirements.md` | A comment or test cites an ID such as `PROV-03` or `TEST-04` |
| `docs/IA/technical-notes.md` | Touching the MCP SDK auth integration, Nginx, Docker mounts, bcrypt or Terraform |
| `docs/IA/backlog.md` | Looking for known defects, or before trusting that something works |

Do not reverse an accepted decision without the owner's approval. When a
decision changes, update its entry instead of deleting it.

`zz-private/` is gitignored and exists only on the owner's machine. It holds
private local notes, such as the reminder for the OAuth login, and archives
that must never be published. Look there before saying that something of
that kind is not recorded anywhere.

## Key decisions

- **MCP transport:** Streamable HTTP, not SSE (deprecated).
- **Auth:** one `OAuthProvider` passed to FastMCP as `auth_server_provider`.
  It checks the shared secret (`MCP_API_KEY`) first, then OAuth tokens.
  FastMCP rejects `auth_server_provider` together with `token_verifier`.
- **OAuth state:** codes and tokens live in memory, so restarting
  `mcp_server` signs every ChatGPT user out. A registered client is also
  written to `OAUTH_CLIENTS_FILE` once someone signs in through it, so
  that signing in again is enough after a restart, and is dropped after
  365 days without a token (ADR-029). Seen once in production;
  `docs/IA/backlog.md` has what is still unchecked. When the server does not
  know a client, its user has to delete the connector in ChatGPT and create
  it again; a browser that brings such a client to `/authorize` or `/login`
  gets a page that says so (ADR-030).
- **OAuth users:** `oauth_users.json`, an object keyed by username, with
  bcrypt hashes computed over a SHA-256 pre-hash. Generate hashes with
  `zz-tools/hash-password`.
- **Dependencies:** `app/constraints.txt` holds the exact version of every
  Python package; both images and both test suites install from it.
  `pyproject.toml` and `requirements.txt` only declare the accepted ranges.
- **Embeddings:** OpenAI `text-embedding-3-small`, 1536 dimensions, body
  truncated to 6000 characters.
- **Search:** hybrid. Vector search plus full-text search on `from`, `to` and
  `subject`, merged. Score threshold 0.3.
- **Thread ID:** `References[0]`, else `In-Reply-To`, else the message itself.
- **Point IDs:** UUID5 of the Message-ID, so upserts are idempotent.
- **Duplicate check:** per batch, not per email.
- **IMAP accounts:** `accounts.json`, mounted read-only.
- **Deployment:** manual, with Ansible. There is no CI/CD.

## Development rules

1. **Check `docs/IA/decisions.md` before an architectural change,** and
   record new decisions there with the next `ADR` number.
2. **Never commit real configuration or secrets:** `.env`, `accounts.json`,
   `oauth_users.json`, `oauth_clients.json`, `terraform.tfvars`, `vault.yml`,
   `group_vars/all.yml`, private keys. Only the `.example` files are tracked.
3. **Keep unfixed security weaknesses out of tracked files.** They go in
   `docs/IA/security-pending.local.md`, which is gitignored.
4. **Keep real names, domains and addresses out of tracked files,** including
   examples in docstrings and tests.
5. **Pin the MCP SDK:** `mcp>=1.26,<2`. Version 2 has breaking changes.
   After adding or changing a dependency, run `./zz-tools/lock-deps` and
   commit `app/constraints.txt` with it. A package missing from that file
   is installed unpinned, without any error.
6. **`app/shared/` is a Python package** with a `src/` layout. Changing it
   means rebuilding both images.
7. **Run both test suites** before finishing a code change.
8. **Do not deploy unless asked.** A deploy acts on production and can
   restart the MCP server.
9. **When code tied to an `ADR`, a `D-xx` or a requirement ID changes,**
   update the matching entry in `docs/IA/`.

## Git workflow

- **One branch per change,** named `<prefix>/<name>` with the prefix of the
  commit type (`fix/`, `docs/`, `chore/`, `revert/`). A trivial change with
  no behaviour to test, such as one ignore rule, may go straight to `main`.
- **Test before merging.** Before merging a branch that changes behaviour,
  give the owner a step-by-step guide to test it (each command and the
  result to expect) and merge only after they report back. A branch that
  changes only documents needs the owner's go-ahead, not a test.
- **Rename a merged branch** to `<prefix>/merged/<name>`: `fix/foo` becomes
  `fix/merged/foo`.
- **Do not push unless asked.** The repository is public, so the owner
  decides what is published and when.
- **Find out why something is missing before removing references to it.**
  A file that is absent locally may exist elsewhere, for example on the VM.

Personal instructions that must not be published go in `CLAUDE.local.md`,
which is gitignored and loaded next to this file.

## Commands

```bash
# Local development
cd app && docker compose up -d qdrant           # Qdrant only
cd app && docker compose up -d --build          # Full stack
cd app && docker compose logs -f indexer        # Watch the indexer
cd app && docker compose logs -f mcp_server     # Watch the MCP server

# Tests, with uv (no system Python needed)
cd app/shared && uv run --no-project --python 3.12 --with . \
  --with-requirements ../constraints.txt --with pytest \
  python -m pytest tests/
cd app/mcp_server && uv run --no-project --python 3.12 \
  --with-requirements requirements.txt \
  --with-requirements ../constraints.txt --with ../shared --with pytest \
  python -m pytest tests/

# Dependencies
./zz-tools/lock-deps                             # Rewrite app/constraints.txt, keeping pins
./zz-tools/lock-deps --upgrade-package mcp       # Move one package
./zz-tools/lock-deps --upgrade                   # Move everything

# OAuth helpers
./zz-tools/hash-password                         # bcrypt hash for oauth_users.json
MCP_DOMAIN=<domain> MCP_API_KEY=<key> ./zz-tools/test-oauth.sh   # checks a deployed server

# Infrastructure and deployment (production)
./zz-tools/tf plan                               # Terraform, via wrapper
./zz-tools/ansible-playbook --syntax-check "$PWD/infra/ansible/playbook.yml"
./zz-tools/ansible-playbook                      # Configure the VM and deploy
```

The wrappers in `zz-tools/` need `python3` or `uv`. The Ansible wrapper also
needs an `ssh` client. `ANSIBLE_VAULT_PASSWORD_FILE` avoids the vault prompt.

## File layout

```
.
├── app/                                # Application (runs in production)
│   ├── docker-compose.yml              # qdrant, indexer, mcp_server, dozzle
│   ├── .env.example, accounts.json.example, oauth_users.json.example
│   ├── constraints.txt                 # Exact versions of every Python package
│   ├── shared/                         # Python package used by both services
│   │   ├── pyproject.toml
│   │   ├── src/shared/                 # models, embeddings, imap_client, qdrant
│   │   └── tests/
│   ├── indexer/                        # IMAP -> Qdrant daemon
│   │   └── Dockerfile, main.py, requirements.txt
│   └── mcp_server/                     # MCP HTTP server
│       ├── main.py                     # FastMCP setup, tool registration
│       ├── tools.py                    # search_emails, get_thread, get_recent_emails
│       ├── auth.py                     # SharedSecretVerifier
│       ├── oauth_provider.py           # OAuthProvider (dual auth)
│       ├── oauth_store.py              # Codes, tokens in memory; clients also on disk
│       ├── oauth_users.py              # Username and password check
│       ├── login.py, templates/login.html
│       ├── unknown_client.py           # Page for an unknown client at /authorize
│       └── tests/
├── infra/
│   ├── terraform/                      # Proxmox VM
│   ├── ansible/                        # Roles: base, docker, nginx, deploy
│   ├── proxmox-snippets/               # VM network config example
│   └── ssh/                            # Public keys only
├── zz-tools/                           # tf, ansible-playbook, devctl,
│                                       # hash-password, lock-deps,
│                                       # test-oauth.sh
├── docs/IA/                            # Decisions, requirements, notes, backlog
├── CLAUDE.md
└── README.md
```

## Technology stack

- **Python 3.12** in `python:3.12-slim` images. The ranges below are what
  `pyproject.toml` and `requirements.txt` declare; the versions installed
  are the ones in `app/constraints.txt` (ADR-028).
- **`mcp>=1.26,<2`:** FastMCP, Streamable HTTP, the OAuth authorization
  server provider.
- **`bcrypt>=4.1,<5`** and **`jinja2>=3.1,<4`:** OAuth users and the login
  form.
- **`openai>=1.30,<2`**, **`qdrant-client>=1.9,<2`**,
  **`imap-tools>=1.7,<2`**, **`pydantic>=2.7,<3`:** in the shared package.
- **Qdrant `v1.17.1`:** one collection `emails`, 1536 dimensions, cosine.
  Keyword indexes on `account_id`, `from`, `thread_id`, `message_id`; a
  datetime index on `date`; full-text indexes on `from`, `subject`, `to`.
- **Infrastructure:** Terraform with `bpg/proxmox`, Ansible, Nginx with
  Let's Encrypt, Debian 12, Docker Compose.
- **Tests:** pytest. 46 tests in `app/shared/tests`, 367 in
  `app/mcp_server/tests`.

## Configuration

Environment variables, loaded from `app/.env` by Docker Compose:

| Variable | Purpose | Default |
|----------|---------|---------|
| `OPENAI_API_KEY` | Embeddings | required |
| `MCP_API_KEY` | Shared Bearer token for Claude Desktop | none |
| `MCP_SERVER_URL` | Public URL, used in OAuth metadata and login redirects | required |
| `MCP_SERVER_HOST`, `MCP_SERVER_PORT` | Bind address and port | `0.0.0.0`, `8765` |
| `OAUTH_USERS_FILE` | Path of the OAuth users file | `/app/oauth_users.json` |
| `OAUTH_CLIENTS_FILE` | Path of the file of saved OAuth clients | `/app/state/oauth_clients.json` |
| `QDRANT_HOST`, `QDRANT_PORT` | Qdrant connection | `qdrant`, `6333` in Compose |
| `INDEXER_POLL_INTERVAL_SECONDS` | Poll cycle | `300` |
| `INDEXER_LOOKBACK_DAYS` | Initial lookback | `730` |
| `INDEXER_BATCH_SIZE` | Emails per embedding batch | `50` |
| `INDEXER_STATE_DIR` | Directory of the indexer's state files | `/app/state` |

`accounts.json` and `oauth_users.json` are mounted read-only and must exist
before the stack starts. In production Ansible renders all three files from
the vault.

The clients file is the only one `mcp_server` writes. It lives in the named
volume `mcp_server_state`, needs nothing to exist beforehand, and holds
client secrets: never copy it into the repository. If it cannot be written,
the server logs it, keeps the clients in memory and tries again at the next
token. If it does not load whole, the server logs it, starts with the
clients that loaded, or with none, and leaves the file as it is: no client
is saved until the file is repaired or removed and the server restarted.

A new environment variable goes in `app/.env.example` and in
`infra/ansible/roles/deploy/templates/env.j2`. The production `.env` is
rendered only from that template.

## Conventions

- **Modules:** `snake_case.py`, each starting with a one-line module
  docstring. Entry points are `main.py`. Tests are `test_<module>.py`.
- **Adding things:** a new MCP tool is implemented in `tools.py` and
  registered through a wrapper in `main.py`. A new payload index goes in
  `ensure_collection()`, which only the indexer calls.
- **Tests:** grouped in `Test<Unit>` classes with `test_<behaviour>` methods.
  `app/shared/tests` builds data with `_make_<type>(**overrides)` helpers;
  `app/mcp_server/tests` uses fixtures from `conftest.py`. Mock external
  clients where they are imported; never mock Pydantic models or pure
  helpers. There is no pytest configuration and no coverage target.
- **Names:** `snake_case` functions and variables, `PascalCase` classes,
  `UPPER_SNAKE_CASE` module constants, a leading underscore for internals.
- **Types:** hints on every signature. `from __future__ import annotations`
  at the top of each module. `X | None`, `list[str]`.
- **Style:** four spaces, double quotes, trailing commas in multi-line calls,
  lines of about 88 to 100 characters. No formatter or linter is configured.
- **Imports:** `from x import y`, grouped by origin. The shared package is
  imported as `shared`; the MCP server imports its own modules directly
  (`from auth import SharedSecretVerifier`).
- **Wrappers:** classes that wrap an external client keep it in a private
  attribute. Pydantic models hold data.
- **Singletons:** `tools.py` creates its clients lazily through `_get_*()`
  functions. `main.py` creates the OAuth store, users, provider and the
  server (`MailragFastMCP`, a `FastMCP` subclass) at module level.
- **Logging:** `log = logging.getLogger(__name__)` per module; named loggers
  and `basicConfig` only in entry points. `%s` formatting, never f-strings.
  `info` for normal operation, `warning` for recoverable problems, `error`
  for configuration problems, `exception` for unexpected failures in daemon
  loops. Messages carry `key=value` context (`account=`, `fetched=`). In
  `mcp_server/main.py` logging is configured before the other imports, which
  is why they carry `# noqa: E402`.
- **Settings:** required ones are read with `os.environ[...]`, optional ones
  with `os.getenv(..., default)`.
- **Docstrings:** one line for simple functions, Google style with `Args`
  and `Returns` for public ones. MCP tool docstrings are shown to the
  assistant as tool descriptions, so they are written for it.
- **Comments:** cite the decision or requirement a line implements
  (`# per ADR-009`, `# D-07`, `# PROV-03`).
- **Functions:** short, required parameters first, then optional filters,
  then limits. Return concrete types.
- **Errors:** MCP tools return `[{"error": "..."}]` instead of raising.
  Parse failures log and return `None`; OpenAI calls retry with exponential
  backoff (Qdrant calls do not); index creation ignores "already exists".

## Architecture

### Services

| Service | Role | Exposure |
|---------|------|----------|
| `qdrant` | Vector database, data in the `qdrant_data` volume | `127.0.0.1:6333` |
| `indexer` | Polls IMAP, embeds new email, upserts into Qdrant | none |
| `mcp_server` | MCP tools and OAuth endpoints, clients in `mcp_server_state` | `127.0.0.1:8765` |
| `dozzle` | Log viewer | `127.0.0.1:8080` |

Nginx runs on the VM outside Docker and is the only public entry point. It
proxies `/mcp`, `/.well-known/`, `/authorize`, `/token`, `/register`,
`/revoke` and `/login`, and drops everything else.

### Indexing

Per account and per configured mailbox: read the last-indexed timestamp from
the state file, fetch email since then, skip what is already in Qdrant, embed
in batches, upsert, save the timestamp taken at the start of the cycle. The
loop sleeps and repeats. A failing account is logged and skipped until the
next cycle. State files live in the `indexer_state` volume.

### Tools

- `tool_search_emails`: hybrid search across indexed email.
- `tool_get_thread`: a full thread with bodies, fetched live from IMAP.
- `tool_get_recent_emails`: recent email by date, from Qdrant.

Bodies are never stored in Qdrant, only a 500-character preview.

### Authentication

Every request to `/mcp` carries a Bearer token. `OAuthProvider.load_access_token()`
accepts it if it equals `MCP_API_KEY`, or if it is a live OAuth access token.

The OAuth flow for ChatGPT: the client registers itself at `/register`; the
SDK validates `/authorize` and calls `OAuthProvider.authorize()`, which
redirects to `/login` with the OAuth parameters in the query string; the
login handler checks those parameters again, then the password, saves the
client to disk the first time someone signs in through it (ADR-029) and
redirects back with an authorization code; the SDK verifies PKCE at `/token`
and the provider issues the tokens.
The SDK serves every endpoint except `/login`. The project puts a page in
front of one of its answers: a browser that brings a client ID the server
does not know to `/authorize` gets a 400 page that says to delete the
connector and create it again, in place of the SDK's JSON error (ADR-030).
A program still gets the JSON, and `/login` shows the same page for such a
client.

### Deployment

Terraform creates the VM. Ansible configures it with four roles (`base`,
`docker`, `nginx`, `deploy`); the deploy role pulls the repository, renders
the configuration from the vault and runs `docker compose up -d --build`.
