# Backlog

What is known to be wrong, unfinished or never checked. Remove an item when
it is fixed. Unfixed security weaknesses are not listed here; see
[README.md](README.md#keeping-it-useful).

Each item was confirmed by reading the code on 2026-12-22 unless it says
otherwise.

## Known defects

### Refresh-token exchange has the wrong signature

`OAuthProvider.exchange_refresh_token()` accepts a client and a refresh token.
The SDK's token handler calls it with a third argument, the requested scopes.
Confirmed against SDK 1.26, 1.27 and 1.30.

- **Expected effect:** every refresh fails with a `TypeError`, so a ChatGPT
  session ends when its access token expires after one hour. Not reproduced
  against the live server.
- **Why the tests pass:** they call the method directly with two arguments.
  Nothing exercises `/token` with `grant_type=refresh_token`.
- **Fix:** accept `scopes: list[str]`, and add a test that goes through the
  SDK's handler.

### The vault example defines OAuth users in the wrong shape

`infra/ansible/vault.yml.example` shows `vault_oauth_users` as a list of
objects with a `username` key. The deploy role dumps the variable to
`oauth_users.json` unchanged, and the server only accepts an object keyed by
username (see `D-04` of phase 2). The playbook's assertion only checks that
the variable is not empty.

- **Effect:** anyone who follows the example gets a server where every OAuth
  login fails, with "Users file must be a JSON object" in the log.
- **Fix:** change the example to the keyed form.

### Daily reconciliation does nothing

`reconcile_account()` in `app/indexer/main.py` is scheduled once a day, but
the loop that should check each recent message against IMAP contains only
`pass`. The list of orphans is never filled.

- **Effect:** email deleted or moved to spam after being indexed stays in
  Qdrant and keeps appearing in results. ADR-012 assumed this cleanup existed.
- **Fix:** search each mailbox by Message-ID and delete the points not found.
  `get_recent_point_message_ids()` reads at most 10,000 points and would need
  paging.

### `get_thread` fallback only works for the first message of a thread

When the IMAP search finds nothing, `get_thread()` in
`app/mcp_server/tools.py` calls `get_thread_message_ids(message_id)`. That
method filters on `thread_id`, and it is given a Message-ID. The two are equal
only for the message that started the thread.

- **Effect:** the fallback returns nothing for replies.
- **Also:** when it does run, it calls `fetch_thread` for every message in
  every mailbox, each of which runs several IMAP searches.
- **Fix:** look up the message's stored `thread_id` first.

### Smaller defects

- **`resource` is dropped on refresh.** The value is stored with the
  authorization code and the first access token, but not passed to the tokens
  issued by a refresh. No effect with the current SDK, which does not enforce
  it.
- **A users file that is not valid UTF-8 crashes the login request.**
  `OAuthUsers` catches JSON and OS errors, not `UnicodeDecodeError`.
- **Messages that fail to parse are skipped for good.** The cursor advances
  past them at the end of the cycle.
- **A failed embedding batch aborts the rest of that account's cycle.**
  Nothing is lost; the next cycle retries from the old cursor.
- **Disclaimers are not removed before embedding,** although the function's
  docstring says so. Quoted lines and signatures are.

### Stale text in the code

- `app/indexer/main.py`: a docstring and a log message mention environment
  variables for accounts that are not read (ADR-024).
- `app/mcp_server/oauth_provider.py`: three comments call implemented methods
  "stubs for Plan 02".
- `.gitignore`: `app/.env.prod` is listed, but no such file is used.
- `app/docker-compose.override.yml.example`: sets `LOG_LEVEL=DEBUG`, which
  nothing reads. The log level is fixed at INFO.
- `infra/terraform/variables.tf`: `vm_gateway` and `dns_servers` are declared
  and never used.
- `zz-tools/devctl`: the architecture diagram in the info panel describes
  the system before OAuth.

## Verification that was never done, or left no record

### Checked in production on 2026-12-21

`zz-tools/test-oauth.sh` passed these steps:

- The server is reachable over HTTPS.
- Both metadata endpoints answer 200 with the expected fields.
- A full MCP session with the shared secret: `initialize`, then `tools/list`.
- Dynamic client registration returns 201 with a client ID and secret.

### Still unchecked

- Logging in through the form in a browser.
- Exchanging the authorization code for tokens at `/token`.
- Calling `/mcp` with an OAuth access token.
- Refreshing a token (expected to fail, see above).
- Connecting from ChatGPT itself and running a search.
- That routes not listed in Nginx are dropped, and that CORS and
  `WWW-Authenticate` headers arrive intact.
- That a 401 makes ChatGPT start the flow again after a restart.

### Multi-operator validation (planned, never run)

- Two operators configure Claude Desktop with the shared token and each runs
  the three tools.
- Both search at the same moment; check the server log for interference.
- Three or more simultaneous `get_thread` calls on one mailbox, to find the
  practical connection limit (see [technical-notes.md](technical-notes.md#imap)).
- A full drafting session: describe the email, let the assistant search and
  read the thread, check the draft makes sense in context.

### Performance targets

The targets of under 2 seconds for a search and under 5 for a thread were
never measured.

## Open question

**How credentials reach the operators.** Nothing defines how the shared token
is handed out for Claude Desktop, or how OAuth usernames and passwords are
handed out for ChatGPT. A password manager with a shared vault was the
suggestion when the question was raised.

## Technical debt

| Area | Issue | Direction |
|------|-------|-----------|
| MCP tools | Clients are lazy module-level globals in `tools.py`; hard to test in isolation | Use FastMCP's lifespan or inject them |
| Configuration | `/app/accounts.json` is hard-coded in the indexer and the tools | Read the path from an environment variable, as `OAUTH_USERS_FILE` does |
| Search | Every search calls the OpenAI API to embed the query | Cache recent query embeddings |
| Threads | Every `get_thread` opens a new IMAP connection | Pool or keep connections (`FI-06`) |
| Indexer | The duplicate check scrolls with a filter | Retrieve by point ID, which is derived from the Message-ID |
| Indexer | IMAP reconnection is tried once | Backoff with a retry count |
| Indexer | The main loop catches everything and carries on, so a permanent error logs forever | Count consecutive failures and back off |
| Indexer | Accounts are indexed one after another | Index in parallel if a cycle ever exceeds the poll interval |
| Indexer | `SIGTERM` can interrupt a batch | Handle the signal and finish the batch |
| Indexer | Qdrant calls are not retried (`NFR-REL-03`) | Backoff, then abort the cycle |
| IMAP client | `socket.setdefaulttimeout` is process-wide | Per-connection timeouts |
| Data | One Qdrant instance, no backup | Snapshot the volume |
| Dependencies | No lock files; image builds resolve versions at build time | Generate lock files |
| Dependencies | `dozzle:latest` is not pinned | Pin a version |
| Dependencies | Test dependencies of `app/mcp_server/tests` are declared nowhere | Add a dev requirements file |
| Dependencies | `imap-tools` has a single maintainer; `mcp` is pinned below 2 | Watch both |
| Operations | No lightweight health endpoint; the deploy check sends a full `initialize` | Add one with `custom_route()` |
| Operations | Plain-text logs, no metrics (`FI-05`, `HARD-04`) | Structured logs, then metrics |
| Operations | Token lifetimes are constants (`HARD-02`) | Read them from the environment |
| Search | The score threshold cannot be changed without a code change (`SEARCH-06`) | Environment variable |

## Test gaps

- `app/mcp_server/tools.py` and `main.py` have no tests.
- The indexer has no tests: state handling, batching, the main loop.
- `test_qdrant.py` checks point IDs and method signatures only. No test
  calls a search or an upsert.
- No test covers the mail pipeline end to end.
- OAuth: nothing goes through the SDK's `/authorize` and `/token`; the scope
  default for clients registered without scopes is untested; no test for a
  401 on a bad token.

Running the suites without a system Python:

```bash
cd app/mcp_server && uv run --no-project --python 3.12 \
  --with-requirements requirements.txt --with ../shared --with pytest \
  python -m pytest tests/
cd app/shared && uv run --no-project --python 3.12 --with . --with pytest \
  python -m pytest tests/
```

## Deferred improvements

| ID | Improvement | Note |
|----|-------------|------|
| FI-02 | Zero-downtime deployment | Rebuild only the changed service, or blue-green with Compose profiles |
| FI-03 | Automatic rollback | Tag images on a good deploy and fall back to the previous tag |
| FI-04 | Reconciliation of deleted email | The defect above |
| FI-05 | Monitoring and alerting | Metrics for indexing lag, search latency and errors |
| FI-06 | IMAP connection pooling | For `get_thread` under concurrent use |
| - | Remote Terraform state | Deferred on purpose, see ADR-021 |
| - | Document re-authentication after a restart | Operators are not told that a restart signs ChatGPT users out |
