# Architecture decisions

Each entry keeps its original ID because code comments cite them. "Today"
describes what the code does as of 2026-12-22.

Status values: **in force**, **in force with changes**, **partly superseded**,
**superseded**, **not fully implemented**.

| ID | Decision | Status |
|----|----------|--------|
| ADR-001 | Claude Desktop + MCP as the client | In force with changes |
| ADR-002 | Streamable HTTP transport | In force |
| ADR-003 | Shared Bearer token via `TokenVerifier` | Partly superseded by ADR-023 |
| ADR-004 | Multiple IMAP accounts | In force with changes (ADR-024) |
| ADR-005 | Single Qdrant collection with `account_id` | In force with changes |
| ADR-006 | OpenAI `text-embedding-3-small` | In force |
| ADR-007 | Email body not stored in Qdrant | In force |
| ADR-008 | Point ID is UUID5 of the Message-ID | In force |
| ADR-009 | Thread ID from `References[0]` | In force |
| ADR-010 | Thread reconstruction with Qdrant fallback | In force with changes |
| ADR-011 | Batch duplicate check | In force |
| ADR-012 | Deleted email and spam handling | Not fully implemented |
| ADR-013 | `shared/` as an installable package | In force with changes |
| ADR-014 | Terraform with `bpg/proxmox` | In force |
| ADR-015 | Score threshold 0.3 | In force |
| ADR-016 | IMAP timeouts and concurrency | Not fully implemented |
| ADR-017 | Simple deployment, limitations accepted | Partly superseded by ADR-025 |
| ADR-018 | Manual Terraform to Ansible hand-off | Superseded by ADR-019 |
| ADR-019 | Wrapper passes the VM IP to Ansible | In force |
| ADR-020 | Conditional Nginx template for Certbot | In force |
| ADR-021 | Terraform state kept local | In force |
| ADR-022 | Dedicated SSH deploy key from the vault | In force with changes (ADR-026) |
| ADR-023 | OAuth 2.1 alongside the shared secret | In force with changes (ADR-029) |
| ADR-024 | IMAP accounts in a mounted `accounts.json` | In force |
| ADR-025 | Manual deployment, no CI/CD | In force |
| ADR-026 | Secrets rendered from the vault, real config unversioned | In force |
| ADR-027 | Hybrid search: semantic plus metadata | In force |
| ADR-028 | Exact dependency versions in one constraints file | In force |
| ADR-029 | OAuth clients someone signed in through kept on disk | In force |

---

## ADR-001: Client integration is Claude Desktop over MCP

- **Date:** 2026-03-16
- **Choice:** Operators work in Claude Desktop, connected by MCP. They draft
  there and paste into their mail client. A human always reviews and sends.
- **Why:** No client-side development at all.
- **Discarded:** A Roundcube plugin plus a Thunderbird add-on. Two client
  integrations and a backend were too much to maintain.
- **Today:** Still the main client. ChatGPT is a second client since ADR-023.

Non-goals set at the same time and still valid: not an automated responder,
not a mail-client plugin, not a multi-tenant service.

## ADR-002: MCP transport is Streamable HTTP over HTTPS

- **Date:** 2026-03-16
- **Choice:** Streamable HTTP with the official MCP Python SDK.
- **Why:** SSE was deprecated in the MCP spec of 2025-03-26. Streamable HTTP
  uses one endpoint, survives disconnections better and keeps tokens out of
  query strings.
- **Impact:** One `/mcp` endpoint. Nginx keeps `proxy_buffering off`.
- **Assumed, not recorded as tested:** that Claude Desktop connects to a
  Streamable HTTP server natively. See
  [technical-notes.md](technical-notes.md#connecting-clients).
- **Today:** Unchanged for MCP traffic. Nginx also proxies the OAuth routes.

## ADR-003: Authentication with a shared Bearer token via `TokenVerifier`

- **Date:** 2026-03-16
- **Choice:** Subclass the SDK's `TokenVerifier` and compare the Bearer token
  with `MCP_API_KEY`. Implemented as `SharedSecretVerifier` in
  `app/mcp_server/auth.py`.
- **Why:**
  - Built into the SDK from v1.26.0 in about 15 lines.
  - The `mcp-auth` library was beta and needed an external OAuth provider.
  - Custom Starlette middleware fights the SDK (python-sdk issues #702, #1367,
    #1168, #431): it loses auth context and causes redirect problems.
- **Known issue:** python-sdk #1414, reading the token inside a tool through
  `ctx` may not work. Irrelevant while every operator shares one token.
- **Today:** `SharedSecretVerifier` still exists and Claude Desktop still uses
  the shared token. It is no longer passed to FastMCP as `token_verifier`;
  `OAuthProvider` calls it first inside `load_access_token()`. See ADR-023.

## ADR-004: Multiple IMAP accounts

- **Date:** 2026-03-16
- **Choice:** Support several shared mailboxes.
- **Why:** The organisation has several shared mailboxes.
- **Today:** In force. The original text configured them through an
  `IMAP_ACCOUNTS` environment variable; that part was replaced by ADR-024.

## ADR-005: One Qdrant collection, accounts told apart by `account_id`

- **Date:** 2026-03-16
- **Choice:** A single `emails` collection. Every point carries `account_id`.
  The model field `from_` is stored as `from`.
- **Why:** Operators need to search across accounts. Payload indexes are
  required for `order_by` and for filtered search to perform.
- **Today:** In force. The index set grew: keyword indexes on `account_id`,
  `from`, `thread_id`, `message_id`, a datetime index on `date`, and full-text
  indexes on `from`, `subject` and `to` (ADR-027).

## ADR-006: Embeddings with OpenAI `text-embedding-3-small`

- **Date:** 2026-03-16
- **Choice:** 1536 dimensions, cosine distance.
- **Why:** No GPU on the servers and negligible cost.
- **Embedding input:** account, subject, sender and date as a header, then the
  cleaned body truncated to 6000 characters. The limit was raised from an
  initial 2000 to cover long emails. The model accepts 8191 tokens and 6000
  characters is roughly 1500 to 2000, so there is room. The body is cleaned of
  quoted replies and signatures before truncation.
- **Today:** In force. Removing legal disclaimers was planned and is not
  implemented.

## ADR-007: The full body is not stored in Qdrant

- **Date:** 2026-03-16
- **Choice:** Only a 500-character `body_preview` goes in the payload. The full
  body is fetched live from IMAP by `get_thread`.
- **Why:** Bodies are too large for payloads, and IMAP is the source of truth.
- **Today:** In force.

## ADR-008: Point ID is a UUID5 of the Message-ID

- **Date:** 2026-03-16
- **Choice:** `uuid.uuid5(uuid.NAMESPACE_URL, message_id)`.
- **Why:** Deterministic, so every upsert is idempotent and re-indexing is a
  no-op.
- **Today:** In force.

## ADR-009: Thread ID is `References[0]`, with fallbacks

- **Date:** 2026-03-16
- **Choice:**

  ```
  if References is present and non-empty:  thread_id = References[0]
  elif In-Reply-To is present:             thread_id = In-Reply-To
  else:                                    thread_id = own Message-ID
  ```

- **Why:** This is the JWZ threading approach used by Thunderbird and Dovecot.
  `References[0]` is the root Message-ID, so the thread ID is fixed from the
  first reply seen and never needs retroactive updates.
- **Today:** In force (`compute_thread_id()` in `shared/models.py`).

## ADR-010: Thread reconstruction from IMAP, with a Qdrant fallback

- **Date:** 2026-03-16
- **Choice:** Find the thread root, then search IMAP by `References`. If that
  finds nothing, use the `thread_id` stored in Qdrant to list the thread's
  messages and fetch them from IMAP.
- **Why:** Searching IMAP by `References` depends on server support. The
  fallback relies only on data already indexed.
- **Today:** In force with differences from the original text:
  - The root comes from the message's computed `thread_id`, not from walking
    the `In-Reply-To` chain.
  - The fallback lives in `mcp_server/tools.py`, not in `IMAPClient`.
  - Messages are fetched by Message-ID header, not by UID.
  - The thread is returned from the first mailbox that contains it; mailboxes
    are not merged.
  - The fallback has a defect, see [backlog.md](backlog.md).

## ADR-011: Duplicate check in batches

- **Date:** 2026-03-16
- **Choice:** One Qdrant `scroll` with a `MatchAny` filter on `message_id` for
  the whole batch.
- **Why:** One request per batch of 50 instead of one per email.
- **Today:** In force.

## ADR-012: Deleted email and spam, two layers

- **Date:** 2026-03-17
- **Choice:**
  1. Prevention: index only the configured mailboxes; never Spam, Junk or
     Trash. Each account lists its `mailboxes`.
  2. Cleanup: once a day, check points indexed in the last 7 days against IMAP
     and delete the orphans.
- **Why:** Prevention covers the bulk. Reconciliation catches spam that sat in
  INBOX briefly. Seven days keeps the job cheap.
- **Accepted trade-off:** Email deleted after 7 days stays in Qdrant.
- **Today:** Layer 1 is in force. Layer 2 is scheduled by the indexer but its
  body is an empty stub, so nothing is ever deleted. See
  [backlog.md](backlog.md).

## ADR-013: `shared/` is a Python package installed with pip

- **Date:** 2026-03-17
- **Choice:** A package with `pyproject.toml`, installed in each image.
- **Why:** Standard packaging, identical in development and production,
  dependencies declared once. Changing it requires rebuilding the containers,
  which was accepted.
- **Today:** In force. Details that differ from the original text: the package
  uses a `src/` layout (`app/shared/src/shared/`), the Dockerfiles copy it to
  `/tmp/shared/` and remove it after installing, and the example override file
  has no bind mounts.

## ADR-014: VM provisioning with Terraform and `bpg/proxmox`

- **Date:** 2026-03-16
- **Choice:** A VM with Docker Compose, provisioned with the `bpg/proxmox`
  provider.
- **Why:** A single VM is the right size for this system; Kubernetes was
  judged overkill. The provider was chosen because it is actively maintained.
- **Known gotchas:** see [technical-notes.md](technical-notes.md#proxmox-and-terraform).
- **Today:** In force. The lock file pins provider 0.99.0.

## ADR-015: Score threshold of 0.3

- **Date:** 2026-03-16
- **Choice:** Default `score_threshold` of 0.3 for cosine similarity.
- **Why:** The initial 0.5 was too strict for these embeddings on short
  Spanish email text. 0.3 was the starting point for empirical tuning.
- **Today:** In force as a default in `shared/qdrant.py`. It is not exposed as
  a tool parameter or an environment variable. Metadata matches bypass it.

## ADR-016: IMAP timeouts and concurrency

- **Date:** 2026-03-16
- **Choice:** 30 s connection timeout and 60 s operation timeout for IMAP
  calls from the MCP server. The mail server's per-user connection limit is a
  concurrency constraint.
- **Why:** Without timeouts a stalled IMAP server hangs MCP requests forever.
  Several operators at once open several IMAP connections.
- **Today:** Both constants exist in `shared/imap_client.py`, but only the
  30 s one takes effect: it stays on the connection's socket, and the 60 s
  value is set in a way that does not reach it. The 60 s overall budget
  planned for `get_thread` was never built. The connection limit is described
  in [technical-notes.md](technical-notes.md#imap); with the current code the
  server opens one IMAP connection at a time.

## ADR-017: Simple deployment with accepted limitations

- **Date:** 2026-03-16
- **Choice:** `git pull` plus `docker compose up --build`, from GitHub. An
  existing self-hosted GitLab was set aside as less simple. Accepted
  limitations:
  - No automatic rollback. If the build fails, the previous containers keep
    running. The gap is containers that start and then crash: nothing rolls
    those back.
  - Brief downtime while rebuilding.
  - The health check proves the containers run, not that Qdrant is reachable
    or the IMAP credentials work.
- **Today:** All three limitations still apply. Deployment is run by Ansible
  by hand, not by a pipeline (ADR-025). The deploy role now also sends an MCP
  `initialize` request locally and over HTTPS, which shows the server answers
  but touches no dependency, and its last step prints `docker compose ps`
  without failing on it. A crash-looping indexer or a bad `accounts.json`
  still passes a deploy.

## ADR-018: Manual Terraform to Ansible hand-off

- **Date:** 2026-03-16
- **Status:** Superseded by ADR-019.
- **Choice:** The operator copied the VM IP into the Ansible inventory.

## ADR-019: The Ansible wrapper reads the VM IP from Terraform

- **Date:** 2026-03-29
- **Choice:** `zz-tools/ansible-playbook` runs `terraform output -raw vm_ip`
  and passes it with `-e ansible_host=<IP>`.
- **Why:** Little code, no external dependency, consistent with `zz-tools/tf`.
- **Discarded:** A dynamic inventory plugin, which adds a Galaxy collection,
  and a Terraform `local-exec` provisioner that writes the inventory.
- **Today:** In force.

## ADR-020: One Nginx template, conditional on the certificate

- **Date:** 2026-03-29
- **Choice:** `mcp.conf.j2` checks whether the TLS certificate exists. First
  run: HTTP only. After Certbot obtains the certificate: full TLS config.
- **Why:** Fixes a deadlock where the TLS config was deployed before the
  certificate existed, so Nginx could not start and Certbot could not run.
- **Discarded:** Two templates (duplication) and Certbot standalone (requires
  stopping Nginx).
- **Today:** In force.

## ADR-021: Terraform state stays local

- **Date:** 2026-03-29
- **Choice:** No remote backend. The state file is gitignored.
- **Why:** One VM and one infrastructure operator. A remote backend adds a
  bucket, credentials and locking, out of proportion to the risk. The state
  holds secrets in plain text, and keeping it local avoids a remote store.
- **Accepted trade-off:** Losing the working copy loses the state. Re-importing
  two resources with `terraform import` is straightforward.
- **Today:** In force.

## ADR-022: A dedicated SSH deploy key, delivered from the vault

- **Date:** 2026-03-29
- **Choice:** A separate ed25519 key registered on GitHub as a read-only
  deploy key, stored in the Ansible vault and installed on the VM by the
  deploy role. It is not the key used to log in to the VM.
- **Why:** The repository was private at the time and a plain HTTPS clone
  from the VM failed. Separate keys mean separate compromise domains and
  independent rotation.
- **Discarded:** A personal access token (tied to a person, expires, broader
  scope), reusing the VM login key (violates least privilege), and making the
  repository public (it would expose code and history).
- **Today:** The mechanism is in force and the playbook still requires the
  key, with an SSH clone URL. Two premises changed on 2026-04-08: the
  repository became public, so the key is no longer needed to read it, and
  the vault stopped being versioned (ADR-026). A copy of the private key is
  also kept locally, gitignored, as a fallback.

---

The following decisions are visible in the code and in the planning of the
OAuth work, but were never written as ADRs. They were recorded on 2026-12-22.

## ADR-023: OAuth 2.1 alongside the shared secret

- **Date:** 2026-04-03
- **Choice:** Add OAuth 2.1 (authorization code with PKCE, dynamic client
  registration, refresh and revocation) using the SDK's built-in
  `OAuthAuthorizationServerProvider`. A single `OAuthProvider` checks the
  shared secret first and the OAuth token store second.
- **Why:**
  - ChatGPT only connects to MCP servers that offer OAuth 2.1.
  - The SDK provider adds no OAuth framework and stays spec-conformant.
  - FastMCP rejects `auth_server_provider` together with `token_verifier`, so
    one provider has to serve both kinds of client.
- **Related choices:** users in a JSON file with bcrypt hashes, tokens in
  memory only, a single scope `read`, a Jinja2 login form, least-privilege
  Nginx routes. Details in [oauth-decisions.md](oauth-decisions.md).
- **Discarded:** External identity servers (overkill for a handful of users),
  Authlib (a second OAuth stack competing with the SDK), JWT access tokens
  (key management for no benefit), persistent token storage.
- **Accepted trade-off:** Tokens are lost when the container restarts, and
  ChatGPT users must sign in again.
- **Today:** In force, with one change. Registered clients were kept in
  memory too, and on 2026-12-30 a restart showed the cost: ChatGPT kept
  using a client ID the server no longer knew, and signing in again was
  not possible until the connector was deleted and created again. Since
  ADR-029 a client someone signed in through is also kept on disk. Codes
  and tokens are still in memory only, and persistent token storage is
  still discarded.

## ADR-024: IMAP accounts in a mounted `accounts.json`

- **Choice:** Accounts are read from `/app/accounts.json`, mounted read-only
  into both containers, instead of an `IMAP_ACCOUNTS` environment variable.
- **Why:** Not recorded.
- **Note:** Some log messages in `indexer/main.py` still mention environment
  variables that are not read.

## ADR-025: Manual deployment, no CI/CD

- **Choice:** Deployment is `./zz-tools/ansible-playbook`, run by hand.
- **Why:** Not recorded. A GitHub Actions deploy workflow was built, not only
  planned: it existed from mid-March 2026 and was still being edited on
  2026-03-28 (pull, `compose up --build`, a pause, `compose ps`). The code
  review of 2026-04-03 already found no CI, and the OAuth work listed a
  pipeline as out of scope. Why it was removed is not recorded.

## ADR-026: Secrets rendered from the vault; real configuration unversioned

- **Date:** 2026-04-08 for the unversioned part.
- **Choice:** The deploy role renders `.env`, `accounts.json` and
  `oauth_users.json` on the VM from Ansible Vault variables. The vault, the
  real `group_vars/all.yml` and `terraform.tfvars` are gitignored; only
  `.example` templates are versioned.
- **Why:** The repository is public. Rendering from the vault removed the
  manual step of creating `.env` on the VM.

## ADR-027: Hybrid search, semantic plus metadata

- **Date:** 2026-03-28
- **Choice:** `search_emails` runs a vector search and a full-text search on
  `from`, `to` and `subject`, then merges and deduplicates. The `sender` and
  `recipient` filters match partially.
- **Why:** Vector search alone could not find email by a contact's name. The
  name often appears only in the address, not in the subject or body, so its
  embedding is far from the email's. The sender filter needed the exact full
  address. MCP clients cannot query Qdrant directly, so a name lookup that
  fails in the tools fails for the user.
- **Cost:** Still one embedding call per query; the metadata search uses no
  vector.
- **Ranking:** see [technical-notes.md](technical-notes.md#indexer-and-search).
- **Never validated on real data:** see [backlog.md](backlog.md).

## ADR-028: Exact dependency versions in one constraints file

- **Date:** 2026-12-29
- **Choice:** `app/constraints.txt` lists the exact version of every Python
  package, direct and transitive. Both Dockerfiles pass it to `pip install`
  with `-c`, and both test suites install from it. `pyproject.toml` and the
  `requirements.txt` files keep declaring ranges. `zz-tools/lock-deps`
  regenerates the file with `uv pip compile`, for Python 3.12 on x86-64
  Linux. Dozzle is pinned to `v10.2.1` in the Compose file.
- **Why:** There was no lock file, so a rebuild installed whatever was
  newest. On 2026-12-29 a deploy meant to change four lines of the MCP
  server found Docker's build cache gone, rebuilt both images and moved
  every library forward nine months at once. It worked, but nothing had
  tested that combination, and it started a version warning between
  `qdrant-client` and the Qdrant server.
- **Starting point:** the versions production ran after that deploy, which
  the day's checks had exercised. A fresh resolution gave exactly the same
  47 packages as `pip freeze` in the two containers.
- **Why one constraints file and not a lock file per image:** the indexer's
  packages are a subset of the MCP server's, at the same versions. One file
  cannot drift between the two images, and pip applies it to whatever each
  image actually installs.
- **Checked:** images built locally from the file hold the same packages as
  production; a lower pin in the file is what gets installed; a pin outside
  a declared range fails the build instead of being ignored.
- **Limit:** pip only constrains the packages the file names. A dependency
  added to `requirements.txt` or `pyproject.toml` without running
  `lock-deps` is installed at its newest version and nothing complains.
- **Not pinned, on purpose:** the base image tag `python:3.12-slim`, so
  rebuilds pick up security patches (a local cache had 3.12.13 the day
  production built on 3.12.16), and the build backend of the shared
  package, `setuptools>=68`. Package hashes are not recorded.
- **Left as it is:** `qdrant-client` 1.21.0 against the Qdrant `v1.17.1`
  server. Aligning them is a separate change, see [backlog.md](backlog.md).
- **Cost:** updates no longer happen by themselves. Nobody will notice a
  security fix in a library unless they run `lock-deps --upgrade`.

## ADR-029: OAuth clients someone signed in through are kept on disk

- **Date:** 2026-12-30
- **Choice:** A dynamically registered client lives in memory only until
  someone signs in through it with a correct password at `/login`. From
  that first sign-in it is also written to a JSON file and loaded again at
  start. A saved client is dropped after 365 days without being issued a
  token. Authorization codes, access tokens and refresh tokens stay in
  memory only. This changes ADR-023, where all OAuth state was in memory,
  for clients alone. The owner chose both rules, the 365 days and that the
  file keeps the date of the last token.
- **Why:** On 2026-12-30 a deploy restarted `mcp_server`. ChatGPT kept the
  client ID it had registered before, `/authorize` answered 400, "Client
  ID ... not found", and the owner had to delete the connector and create
  it again. The logs show that after a refresh failed with 500, with the
  client still known, ChatGPT came back to `/authorize` with the same
  client ID and one sign-in was enough; see
  [technical-notes.md](technical-notes.md#chatgpt-oauth). A restart should
  now cost each ChatGPT user one sign-in instead of a new connector.
- **Where:** `OAUTH_CLIENTS_FILE`, by default
  `/app/state/oauth_clients.json`, in the named volume `mcp_server_state`.
  It is the first writable mount of `mcp_server`.
- **What is saved:** per client, the registration as the SDK built it, the
  date of the sign-in that saved it and the date of the last token issued
  to it (UTC days). The file is rewritten whole when a client is saved,
  when a client is dropped, and at most once a day per client when a token
  is issued.
- **What is not saved:** codes and tokens, so after a restart every user
  signs in again once; and a client nobody signed in through, so a
  registration alone never writes to disk.
- **The 365-day rule:** `CLIENT_IDLE_DAYS` in `oauth_store.py`, judged by
  the date of the last token, or of the sign-in if no token was issued.
  It is applied lazily, as the TTLs are: when the client is looked up,
  when the file is loaded and before each write. A dropped client behaves
  like an unknown one, so its user has to delete the connector and create
  it again.
- **Client secrets:** the file holds them exactly as the SDK issued them,
  because the SDK compares them in clear. It is written with mode 600,
  through a temporary file and a rename, lives only in the volume and must
  never be committed.
- **Failure:** a missing, unreadable or unwritable file never stops the
  server; it logs and carries on in memory. A file that does not load
  whole, because it cannot be read, is not valid JSON, has another shape
  or holds an entry that does not validate or repeats a client ID, is
  left as it is: the server uses the entries that loaded and writes
  nothing to the file until it is repaired, or removed, and the server
  restarted. A mistake made editing the file by hand that keeps it from
  loading whole therefore does not cost the clients it held, but until it
  is corrected no new client is saved. A mistake that still loads is not
  caught: an entry whose dates read as more than 365 days old is dropped
  at the start and the file is rewritten without it. Renaming the bad
  file aside, or replacing it at the next write, were tried first and
  discarded: both could lose what the file held. A failed write is tried
  again with the next token issued to a saved client. Stopping the server
  and removing the file, or the volume, forgets every client, which is
  what every restart did before this decision.
- **Discarded:**
  - Keeping everything in memory, as before: every restart costs a new
    connector.
  - Saving refresh tokens too, so that a restart would cost nothing: more
    secrets on disk for a smaller gain, one sign-in per restart.
  - Writing the client at registration: registrations nobody signed in
    through would reach the disk.
  - No expiry, or recognising an abandoned client some other way: ChatGPT
    was not seen to send anything when a connector was deleted, and it
    calls `/revoke` when it reconnects too, so a revocation does not mean
    the client is gone.
  - Saving with each client the username of the sign-in, as an earlier
    proposal did: not taken up. The file holds no usernames.
  - A database such as SQLite or Redis, which the research suggested for
    a larger service: one small file rewritten whole is enough for a
    handful of clients.
  - A pre-registered client instead of dynamic registration: not pursued
    here.
- **Checked:** in-process on 2026-12-30, on the complete app, with a
  second store that reads the same file standing in for the restart. A
  refresh sent by a saved client answers 400 `invalid_grant` instead of
  401, `/authorize` with its client ID redirects to `/login`, and one
  sign-in gives new tokens.
- **Limits:** the first deploy of this change still loses the clients
  registered before it. `docker compose down` keeps the volume;
  `down -v` or replacing the VM loses it. The 365-day rule trusts the
  clock: a start with the clock more than 365 days ahead drops every
  saved client, and correcting the clock does not bring them back. That
  ChatGPT recovers with one sign-in after a restart with saved clients
  has not been seen in production, see [backlog.md](backlog.md).

## Choices in the code with no recorded rationale

- Dozzle as a log viewer, bound to localhost on the VM.
- Qdrant pinned to `v1.17.1`.
- VM network configured through a Proxmox snippet for a provider failover IP,
  instead of the cloud-init IP settings.

Smaller choices whose reason is on record:

- The repository is split into `app/`, `infra/` and `zz-tools/` because the
  root used to mix application, infrastructure and tooling (2026-03-28).
- One Compose file plus an auto-loaded override, the `deploy` role name and
  the `zz-` prefix: see [technical-notes.md](technical-notes.md).
