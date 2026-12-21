# CLAUDE.md — Agent Instructions

## Project

pgvm-mcp-mailrag: MCP server that gives Claude Desktop semantic search access to shared IMAP mailboxes for email drafting assistance.

## Context Recovery

**Always start by reading these files in order:**

1. `.claude/.auto-planning/STATE.md` — Current position, blockers, next action
2. `.claude/.auto-planning/OPEN-QUESTIONS.md` — Unresolved items (may block progress)
3. `.claude/.auto-planning/ROADMAP.md` — Phase overview and progress
4. The phase plan for current work: `.claude/.auto-planning/phases/XX-name-PLAN.md`

**Before making any architectural change**, check `.claude/.auto-planning/DECISIONS.md` for existing decisions. Do not reverse accepted decisions without stakeholder approval.

## Key Decisions Summary

- **MCP transport:** Streamable HTTP (NOT SSE — SSE is deprecated)
- **Auth:** FastMCP native `TokenVerifier` with shared Bearer token
- **Embeddings:** OpenAI text-embedding-3-small, 1536 dims, 4000-6000 char input
- **Thread ID:** `References[0]` → `In-Reply-To` → self (JWZ algorithm)
- **Score threshold:** 0.3 (not 0.5)
- **Duplicate check:** Batch (not per-email)
- **Qdrant indexes:** date (datetime), account_id (keyword), from (keyword), thread_id (keyword), message_id (keyword)

## Development Rules

1. **Follow the phase order** in ROADMAP.md. Each phase must validate before moving to the next.
2. **Update STATE.md** at the start and end of each session.
3. **Mark phase status** in ROADMAP.md as work progresses (`[ ]` → `[~]` → `[x]`).
4. **Never commit `.env`** or `terraform.tfvars`. Check `.gitignore`.
5. **Pin MCP SDK version:** `mcp>=1.26,<2` (v2 is pre-alpha, breaking changes expected).
6. **app/shared/ is a proper Python package** with `pyproject.toml` — install with `pip install`.
7. **Test against real IMAP** in Phase 03+ (credentials from stakeholder, see OQ-005).

## Commands

```bash
# Local development (from repo root)
cd app && docker compose up -d qdrant           # Start Qdrant only for testing
cd app && docker compose up -d --build          # Full stack
cd app && docker compose logs -f indexer        # Watch indexer
cd app && docker compose logs -f mcp_server     # Watch MCP server

# Testing
cd app/shared && python -m pytest tests/        # Unit tests
curl -H "Authorization: Bearer $MCP_API_KEY" http://localhost:8765/mcp  # Test auth

# Deployment (manual — no CI/CD pipeline)
./zz-tools/tf apply                              # Provision/update VM
./zz-tools/ansible-playbook                      # Configure VM and deploy app
ssh debian@<VM_IP> "cd /opt/imap-rag/app && docker compose ps"
```

## File Layout

```
.
├── app/                              # Application code (runs in production)
│   ├── docker-compose.yml
│   ├── docker-compose.override.yml.example
│   ├── .env.example
│   ├── shared/                       # Python library (installed in both containers)
│   │   ├── pyproject.toml
│   │   ├── models.py, embeddings.py, imap_client.py, qdrant.py
│   │   └── tests/
│   ├── indexer/                      # IMAP → Qdrant daemon
│   │   ├── Dockerfile, main.py, requirements.txt
│   │   └── state/
│   └── mcp_server/                   # MCP HTTP server
│       ├── Dockerfile, main.py, auth.py, tools.py, requirements.txt
│
├── infra/                            # Infrastructure (VM creation + config)
│   ├── terraform/                    # Proxmox VM provisioning
│   ├── ansible/                      # VM configuration (roles: base, docker, nginx, deploy)
│   └── ssh/                          # Deploy key pair
│
├── zz-tools/                         # Repo-local scripts
│   └── tf                            # Terraform wrapper (downloads binary)
│
├── zz-tools/ansible-playbook          # Ansible wrapper (downloads binary)
├── .claude/.auto-planning/           # Agent planning docs
│   ├── PROJECT.md, DECISIONS.md, REQUIREMENTS.md, ROADMAP.md
│   ├── STATE.md, OPEN-QUESTIONS.md
│   └── phases/                       # Per-phase plans (01–15)
├── CLAUDE.md
└── README.md
```

<!-- GSD:project-start source:PROJECT.md -->
## Project

**pgvm-mcp-mailrag — OAuth Support**

MCP server that gives AI assistants (Claude Desktop, ChatGPT) semantic search access to shared IMAP mailboxes for email drafting assistance. Currently supports shared-secret Bearer token auth for Claude Desktop; this milestone adds OAuth 2.1 so ChatGPT can connect too.

**Core Value:** Both Claude Desktop and ChatGPT can securely search shared mailboxes via the same MCP server, with zero auth friction for operators.

### Constraints

- **MCP SDK**: Must use `mcp>=1.26,<2` (v2 is pre-alpha, breaking). OAuth via SDK's built-in `OAuthAuthorizationServerProvider`
- **Coexistence**: Single `OAuthProvider` checks shared secret first, then OAuth store — FastMCP API limitation
- **Template engine**: Jinja2 for login form — lightweight, no frontend build needed
- **Token storage**: In-memory only — re-auth on container restart is acceptable
- **Nginx**: Least-privilege — only open specific OAuth routes, preserve namespace control
<!-- GSD:project-end -->

<!-- GSD:stack-start source:codebase/STACK.md -->
## Technology Stack

## Languages
- Python 3.12 - All application code (indexer, MCP server, shared library)
- HCL (Terraform) - Infrastructure provisioning (`infra/terraform/`)
- YAML (Ansible) - VM configuration and deployment (`infra/ansible/`)
- Jinja2 - Ansible templates (`infra/ansible/roles/*/templates/`)
## Runtime
- Python 3.12 (via `python:3.12-slim` Docker image)
- Docker containers in production (3 services + 1 log viewer)
- pip (no lock file; deps pinned via version ranges in `pyproject.toml` and `requirements.txt`)
- setuptools >= 68.0 as build backend for shared library
## Frameworks
- FastMCP (from `mcp>=1.26,<2`) - MCP protocol server with Streamable HTTP transport
- Pydantic >= 2.7, < 3 - Data models and validation (`app/shared/src/shared/models.py`)
- pytest >= 8.0 - Unit testing (dev dependency in `app/shared/pyproject.toml`)
- Docker Compose - Multi-container orchestration (`app/docker-compose.yml`)
- setuptools - Shared library packaging (`app/shared/pyproject.toml`)
- Terraform >= 1.5 - Proxmox VM provisioning (`infra/terraform/main.tf`)
- Ansible - VM configuration and app deployment (`infra/ansible/playbook.yml`)
## Key Dependencies
- `mcp>=1.26,<2` - MCP SDK providing FastMCP server, TokenVerifier auth, Streamable HTTP transport. Pinned below v2 (pre-alpha, breaking changes). Used in `app/mcp_server/`.
- `openai>=1.30,<2` - OpenAI Python SDK for text-embedding-3-small embeddings. Used in `app/shared/src/shared/embeddings.py`.
- `qdrant-client>=1.9,<2` - Qdrant vector database client. Used in `app/shared/src/shared/qdrant.py`.
- `imap-tools>=1.7,<2` - IMAP protocol client for fetching emails. Used in `app/shared/src/shared/imap_client.py`.
- `pydantic>=2.7,<3` - Data validation for AccountConfig, EmailRecord models. Used in `app/shared/src/shared/models.py`.
- `qdrant/qdrant:v1.17.1` - Vector database Docker image (pinned version)
- `amir20/dozzle:latest` - Log viewer Docker image (not pinned)
- `bpg/proxmox ~> 0.98` - Terraform provider for Proxmox VE
## Shared Library Architecture
- `app/shared/src/shared/models.py` - Pydantic models: `AccountConfig`, `EmailRecord`, `compute_thread_id()`
- `app/shared/src/shared/embeddings.py` - `EmbeddingClient` wrapping OpenAI API
- `app/shared/src/shared/qdrant.py` - `QdrantEmailClient` wrapping qdrant-client
- `app/shared/src/shared/imap_client.py` - `IMAPClient` wrapping imap-tools
- `app/shared/pyproject.toml` - Package definition with all Python dependencies
## Configuration
- `.env` file loaded by Docker Compose via `env_file: .env` directive
- Template at `app/.env.example` with all required variables and defaults
- IMAP account credentials stored separately in `app/accounts.json` (mounted read-only into containers)
- Production secrets managed via Ansible Vault (`infra/ansible/vault.yml`)
- `OPENAI_API_KEY` - OpenAI API key for embeddings
- `QDRANT_HOST` - Qdrant hostname (default: `qdrant` on Docker network)
- `QDRANT_PORT` - Qdrant port (default: `6333`)
- `MCP_API_KEY` - Shared Bearer token for MCP auth
- `MCP_SERVER_URL` - Public URL for MCP metadata endpoints
- `MCP_SERVER_HOST` - Bind address (default: `0.0.0.0`)
- `MCP_SERVER_PORT` - Listen port (default: `8765`)
- `INDEXER_POLL_INTERVAL_SECONDS` - Poll cycle (default: `300`)
- `INDEXER_LOOKBACK_DAYS` - Initial lookback window (default: `730`)
- `INDEXER_BATCH_SIZE` - Emails per embedding batch (default: `50`)
- `app/docker-compose.yml` - Service definitions (qdrant, indexer, mcp_server, dozzle)
- `app/docker-compose.override.yml.example` - Dev overrides template
- `app/indexer/Dockerfile` - Python 3.12-slim, installs shared + indexer deps
- `app/mcp_server/Dockerfile` - Python 3.12-slim, installs shared + MCP deps
## Platform Requirements
- Docker and Docker Compose
- Python 3.11+ (for running shared library tests locally)
- No Node.js, no frontend build tools
- Debian 12 VM on Proxmox VE (provisioned via Terraform)
- Docker CE (installed via Ansible `docker` role)
- Nginx reverse proxy with Let's Encrypt TLS (Ansible `nginx` role)
- Deployment via `git pull` + `docker compose up -d --build` (Ansible `deploy` role)
- No CI/CD pipeline; deployment is manual via `./zz-tools/ansible-playbook`
## Vector Database Details
- **Engine:** Qdrant v1.17.1
- **Collection:** `emails` (single collection)
- **Vector config:** 1536 dimensions, cosine distance
- **Payload indexes:** `date` (datetime), `account_id` (keyword), `from` (keyword), `thread_id` (keyword), `message_id` (keyword)
- **Full-text indexes:** `from`, `subject`, `to` (word tokenizer, min 2 chars, lowercase)
- **Point IDs:** Deterministic UUID5 from Message-ID (`uuid.uuid5(uuid.NAMESPACE_URL, message_id)`)
- **Persistence:** Docker named volume `qdrant_data`
## Embedding Configuration
- **Model:** `text-embedding-3-small` (OpenAI)
- **Dimensions:** 1536
- **Max body chars:** 6000 (truncated before embedding)
- **Max batch size:** 100 (OpenAI API limit)
- **Retry:** 3 attempts with exponential backoff
- **Score threshold:** 0.3 for semantic search results
<!-- GSD:stack-end -->

<!-- GSD:conventions-start source:CONVENTIONS.md -->
## Conventions

## Naming Patterns
- Use `snake_case.py` for all Python modules: `imap_client.py`, `embeddings.py`, `models.py`
- Test files: `test_<module>.py` matching the module under test
- Entry points: `main.py` in each service directory (`app/indexer/main.py`, `app/mcp_server/main.py`)
- Configuration: `pyproject.toml` for the shared package, `requirements.txt` for service-specific deps
- Use `snake_case` for all functions and methods: `fetch_since()`, `embed_query()`, `compute_thread_id()`
- Private/internal functions prefixed with underscore: `_build_embedding_input()`, `_safe_text()`, `_msg_to_record()`, `_process_batch()`
- Module-level lazy singletons prefixed with underscore: `_qdrant`, `_embedder`, `_accounts` in `app/mcp_server/tools.py`
- Getter functions for lazy singletons: `_get_qdrant()`, `_get_embedder()`, `_get_accounts()`
- Use `snake_case` for local variables and parameters
- Use `UPPER_SNAKE_CASE` for module-level constants: `DEFAULT_MODEL`, `VECTOR_DIMS`, `MAX_BATCH_SIZE`, `POLL_INTERVAL`
- Type hints on all function signatures (parameters and return types)
- Use `PascalCase`: `AccountConfig`, `EmailRecord`, `EmbeddingClient`, `QdrantEmailClient`, `IMAPClient`, `SharedSecretVerifier`
- Classes wrap external SDK clients with a private `_client` attribute: `self._client = OpenAI(...)`, `self._client = QdrantClient(...)`
- Pydantic models for data: `AccountConfig`, `EmailRecord` in `app/shared/src/shared/models.py`
- Regular classes for service wrappers: `EmbeddingClient`, `QdrantEmailClient`, `IMAPClient`
## Code Style
- No explicit formatter config (no ruff, black, flake8, or prettier configs detected)
- Consistent 4-space indentation throughout
- Consistent use of double quotes for strings
- Line length appears to be ~88-100 characters (no hard limit enforced)
- Trailing commas used in multi-line function calls and dicts
- No linter config files detected
- Code uses `# noqa: E402` comments for necessary import-order violations in `app/mcp_server/main.py` (logging must be configured before other imports)
- All function signatures include type hints for parameters and return values
- Use `from __future__ import annotations` at top of every module for modern annotation syntax
- Use `X | None` union syntax (not `Optional[X]`)
- Use `list[str]` lowercase generic syntax (not `List[str]`)
## Import Organization
- Use `from X import Y` for specific names (preferred over `import X`)
- Group imports by category with blank lines between groups
- Alphabetical order within groups is loosely followed
- None. The shared package is installed as `shared` via pip, so imports use `from shared.models import ...`
- MCP server imports local modules directly: `from auth import SharedSecretVerifier`, `from tools import search_emails`
## Error Handling
## Logging
- Each module creates a module-level logger: `log = logging.getLogger(__name__)`
- Entry points (`main.py` files) use named loggers: `log = logging.getLogger("indexer")`, `log = logging.getLogger("mcp_server")`
- `logging.basicConfig()` called in entry points only, with format: `"%(asctime)s [%(levelname)s] %(name)s: %(message)s"`, output to `sys.stdout`
- `log.info()` for normal operations: connections, upserts, cycle starts
- `log.warning()` for recoverable issues: reconnects, API retries
- `log.error()` for configuration problems: missing accounts file
- `log.exception()` for unexpected failures (auto-includes traceback)
- `log.debug()` sparingly: skipped messages without Message-ID
- Use `%s`-style formatting (not f-strings) in log calls for lazy evaluation:
- Log at `info` when connecting, starting cycles, completing operations with counts
- Log at `warning` when retrying or recovering from errors
- Log at `exception` when catching unexpected errors in daemon loops
- Include structured context: `account=`, `fetched=`, `new=`, `skipped=`
## Comments
- Every `.py` file starts with a triple-quoted module docstring describing the file's purpose
- Format: `"""Module purpose — brief description."""`
- Examples:
- One-line class docstrings: `"""Configuration for a single IMAP account."""`
- Google-style with Args/Returns sections for public API functions (see `app/mcp_server/tools.py`):
- One-line docstrings for simpler methods: `"""Embed a single email record."""`
- MCP tool functions have detailed docstrings (they serve as tool descriptions for Claude Desktop)
- Reference ADR decisions: `# per ADR-009`, `# ADR-008`, `# ADR-012`
- Explain non-obvious behavior: `# Rename from_ -> from for Qdrant storage`
- `# TODO:` marks for unfinished work (see `app/indexer/main.py:167`)
## Function Design
- Functions are compact, typically 5-30 lines
- Largest functions are ~50 lines (e.g., `fetch_thread` in `app/shared/src/shared/imap_client.py`)
- Use keyword arguments with defaults for optional parameters
- Use `X | None = None` for optional filter parameters
- Consistent parameter ordering: required first, optional filters, then limit/config
- Return concrete types, not abstract: `list[dict]`, `list[float]`, `list[EmailRecord]`
- Use `X | None` return types for functions that may fail gracefully
- Use `tuple[int, int]` for multi-value returns (e.g., `_process_batch` returns `(new, skipped)`)
## Module Design
- `app/shared/src/shared/__init__.py` contains only a module docstring (no re-exports)
- Consumers import directly from submodules: `from shared.models import EmailRecord`
- Not used. Each module is imported individually.
- Module-level `_variable: Type | None = None` with `_get_variable() -> Type` lazy initializer (see `app/mcp_server/tools.py`)
- All config comes from environment variables via `os.environ[]` (required) or `os.getenv("KEY", "default")` (optional)
- IMAP accounts loaded from JSON file at `/app/accounts.json`
- Constants defined as module-level `UPPER_SNAKE_CASE` variables
<!-- GSD:conventions-end -->

<!-- GSD:architecture-start source:ARCHITECTURE.md -->
## Architecture

## Pattern Overview
- Daemon + request/response split: indexer runs continuously, MCP server handles on-demand queries
- Shared Python library (`app/shared/`) installed as a pip package in both containers
- Vector-based RAG: emails are embedded with OpenAI `text-embedding-3-small` (1536 dims) and stored in Qdrant for cosine similarity search
- Hybrid search: combines semantic vector search with full-text metadata search
- Thread reconstruction via JWZ-style algorithm using `References[0]` / `In-Reply-To` headers
- Multi-account: supports multiple IMAP mailboxes configured via `accounts.json`
## Layers
- Purpose: Common models, clients, and utilities used by both indexer and MCP server
- Location: `app/shared/src/shared/`
- Contains: Pydantic models (`models.py`), IMAP client (`imap_client.py`), Qdrant client (`qdrant.py`), OpenAI embeddings client (`embeddings.py`)
- Depends on: `pydantic`, `openai`, `qdrant-client`, `imap-tools`
- Used by: `app/indexer/main.py`, `app/mcp_server/tools.py`
- Installed via: `pip install /tmp/shared/` in each Dockerfile
- Purpose: Continuously polls IMAP servers, embeds new emails, upserts into Qdrant
- Location: `app/indexer/main.py`
- Contains: Daemon loop, batch processing, state management, reconciliation
- Depends on: `shared.models`, `shared.imap_client`, `shared.embeddings`, `shared.qdrant`
- Used by: Nothing (standalone daemon)
- Purpose: Exposes email search tools to AI assistants via MCP Streamable HTTP protocol
- Location: `app/mcp_server/main.py`, `app/mcp_server/tools.py`, `app/mcp_server/auth.py`
- Contains: FastMCP server setup, tool definitions, auth verification, query logic
- Depends on: `shared.models`, `shared.imap_client`, `shared.embeddings`, `shared.qdrant`, `mcp` SDK
- Used by: Claude Desktop, ChatGPT (via MCP protocol)
- Purpose: VM provisioning (Terraform) and configuration (Ansible)
- Location: `infra/terraform/`, `infra/ansible/`
- Contains: Proxmox VM definition, Ansible roles for base setup, Docker, nginx, deployment
- Depends on: Proxmox API, GitHub (deploy key)
- Used by: Operators running `zz-tools/tf` and `zz-tools/ansible-playbook`
## Data Flow
- Indexer state: JSON files in `app/indexer/state/` (Docker volume `indexer_state`), one per account, containing `last_indexed` ISO timestamp
- Qdrant data: Docker volume `qdrant_data`, persistent across restarts
- No application database; Qdrant is the sole data store
- Module-level singletons in `tools.py` (`_qdrant`, `_embedder`, `_accounts`) initialized on first use
## Key Abstractions
- Purpose: Pydantic model representing an IMAP account configuration
- Fields: `id`, `host`, `port`, `user`, `password` (SecretStr), `mailboxes`
- Loaded from `accounts.json` at startup by both indexer and MCP server
- Purpose: Pydantic model representing a parsed email with metadata and body
- Key fields: `message_id`, `uid`, `account_id`, `date`, `subject`, `from_`, `to`, `cc`, `thread_id`, `body_plain`, `body_preview`
- `to_qdrant_payload()` converts to dict for Qdrant storage (renames `from_` to `from`, excludes `body_plain`)
- `compute_body_preview()` auto-generates 500-char preview from `body_plain`
- Purpose: Wraps all Qdrant operations: collection management, upserts, search, thread lookups
- Pattern: Stateful client initialized with host/port, lazy collection creation via `ensure_collection()`
- Key method: `point_id()` generates deterministic UUID5 from `message_id` (ensures idempotent upserts)
- Purpose: Wraps OpenAI embeddings API with retry logic and batch splitting
- Pattern: Builds structured embedding input from email metadata + cleaned body (max 6000 chars)
- Purpose: Wraps `imap-tools` for fetching emails and threads from Dovecot/IMAP servers
- Pattern: Connect/disconnect lifecycle, auto-reconnect on connection errors, streaming iterator for `fetch_since()`
## Entry Points
- Location: `app/indexer/main.py:main()`
- Triggers: Container start (`CMD ["python", "main.py"]`)
- Responsibilities: Load accounts, init clients, run infinite indexing loop
- Location: `app/mcp_server/main.py` (bottom-level `if __name__ == "__main__"`)
- Triggers: Container start (`CMD ["python", "main.py"]`)
- Responsibilities: Configure FastMCP with auth, register tools, start Streamable HTTP server on port 8765
- `tool_search_emails`: Hybrid semantic + metadata search across indexed emails
- `tool_get_thread`: Retrieve full email thread with body text (live IMAP + Qdrant fallback)
- `tool_get_recent_emails`: Recent emails by date (Qdrant scroll with date filter)
## Error Handling
- Indexer catches exceptions per-account in the main loop, logs with `log.exception()`, continues to next account
- Fatal indexer errors sleep 60s then exit (container restart policy handles recovery)
- IMAP client auto-reconnects once on `ConnectionError`/`OSError`/`socket.timeout`
- OpenAI embeddings client retries up to 3 times with exponential backoff (2^attempt seconds)
- MCP tools return `[{"error": "..."}]` dicts on failure (e.g., unknown account_id, thread not found)
- Qdrant index creation silently catches `UnexpectedResponse` for idempotent index creation
## Cross-Cutting Concerns
## Deployment Architecture
- Single Proxmox VM provisioned via Terraform (`infra/terraform/main.tf`)
- Debian 12 cloud image, configured via cloud-init
- VM configured via Ansible playbook with 4 roles: `base`, `docker`, `nginx`, `deploy`
```
```
- `qdrant`: Qdrant v1.17.1 vector database, data in Docker volume
- `indexer`: Python 3.12, depends on qdrant (healthcheck), connects to external IMAP servers
- `mcp_server`: Python 3.12, depends on qdrant (healthcheck), exposed on 127.0.0.1:8765
- `dozzle`: Log viewer UI on port 8080 (reads Docker socket)
<!-- GSD:architecture-end -->

<!-- GSD:workflow-start source:GSD defaults -->
## GSD Workflow Enforcement

Before using Edit, Write, or other file-changing tools, start work through a GSD command so planning artifacts and execution context stay in sync.

Use these entry points:
- `/gsd:quick` for small fixes, doc updates, and ad-hoc tasks
- `/gsd:debug` for investigation and bug fixing
- `/gsd:execute-phase` for planned phase work

Do not make direct repo edits outside a GSD workflow unless the user explicitly asks to bypass it.
<!-- GSD:workflow-end -->

<!-- GSD:profile-start -->
## Developer Profile

> Profile not yet configured. Run `/gsd:profile-user` to generate your developer profile.
> This section is managed by `generate-claude-profile` -- do not edit manually.
<!-- GSD:profile-end -->
