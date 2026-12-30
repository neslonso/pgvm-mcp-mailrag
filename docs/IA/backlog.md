# Backlog

What is known to be wrong, unfinished or never checked. Remove an item when
it is fixed. Unfixed security weaknesses are not listed here; see
[README.md](README.md#keeping-it-useful).

Each item was confirmed by reading the code on 2026-12-22, or on 2026-12-23
for the items added in the second review, unless it says otherwise.

## Known defects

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
  issued by a refresh. The store's refresh-token method has no `resource`
  parameter because SDK 1.26's `RefreshToken` has no such field, so the fix
  needs a change in the store, and either SDK 1.30 or a side map. No effect
  while the SDK does not enforce the value; that changes with
  `validate_token_resource`, see
  [technical-notes.md](technical-notes.md#rules-the-code-depends-on).
- **The 60 s IMAP operation timeout is never applied.** The connection keeps
  the 30 s it was opened with, and `get_thread` has no overall deadline. See
  [technical-notes.md](technical-notes.md#imap).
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
- `app/mcp_server/oauth_provider.py`: two comments call implemented methods
  "stubs for Plan 02", and a third describes the token-pair map as one-way.
- `app/mcp_server/tests/test_oauth_flow.py`: passes
  `code_challenge_method="S256"` to SDK models that have no such field; it is
  ignored.
- `app/indexer/requirements.txt` and `app/mcp_server/requirements.txt`: the
  first line says the shared package is installed from `/app/shared/`. The
  Dockerfiles install it from `/tmp/shared/`.
- `.gitignore`: `app/.env.prod` and `app/accounts.prod.json` are listed, but
  no such files are used. They date from before ADR-026, when the production
  configuration was a pair of local files.
- `app/docker-compose.override.yml.example`: sets `LOG_LEVEL=DEBUG`, which
  nothing reads. The log level is fixed at INFO. It also publishes ports 6333
  and 8765 on top of the base file's loopback bindings; Compose merges port
  lists, so this may fail with a port conflict. Never tried.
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

### Checked in production on 2026-12-29

The first deploy since the repository was published, carrying the
refresh-token fix. Evidence: the playbook's output and the MCP server's
log, read on the VM.

- The playbook finished with no failure, and both of its checks passed: an
  `initialize` with the shared secret on the loopback port and over HTTPS.
- The indexer restarted, kept its state and ran clean cycles against all
  configured accounts.
- ChatGPT connected with a new connector: discovery, `/register`,
  `/authorize`, a successful login through the form in a browser, the code
  exchange at `/token`, and `/mcp` with the OAuth access token.
- ChatGPT called the three tools without error: recent email, four
  searches (the embedding call and both Qdrant queries answered 200) and
  two threads fetched over IMAP.
- Refresh: 63 minutes after the tokens were issued, ChatGPT sent the
  refresh grant, `/token` answered 200, the provider logged the rotation
  and the next tool calls succeeded with no new login.

### Checked in production on 2026-12-30

Two deploys that day.

**Morning:** the deploy that carried the `/login` parameter check
(`LOGIN-06`). Evidence: the owner's report of what the browser and ChatGPT
showed, and the Nginx and container logs, read later that day.

- The deployed server answers 400 to a `/login` request for a client that
  is not registered. Before the deploy it answered 200.
- The restart cleared the registered clients. ChatGPT sent a refresh to
  `/token`, which answered 401, then asked to reconnect and sent
  `/authorize` with the client ID it held from before the restart; the
  SDK answered 400, "Client ID ... not found". This happens before
  `/login` and is the same without the change. ADR-029 came out of it.
- After the connector was deleted and created again in ChatGPT, it
  registered as a new client, the login went through the form and the
  owner reported it working.

**Evening:** the deploy that carried ADR-029 and ADR-030, and a deliberate
restart of `mcp_server` after it. Evidence: the playbook's output, the
owner's report of what the browser and ChatGPT showed, and the container
log and listings of the state directory, read on the VM that evening.
All of it with one ChatGPT account and one connector at a time.

- The playbook finished with no failure. `mcp_server` and the indexer
  were recreated; Qdrant and Dozzle were not touched. Compose created the
  volume `app_mcp_server_state`, with no Ansible task for it, and the
  server started with `No saved clients yet`.
- The page of ADR-030, in the browser window ChatGPT opens to reconnect.
  The deploy lost the client registered that morning, as the first deploy
  of ADR-029 had to. ChatGPT's refresh got 401 at `/token`, the owner
  pressed reconnect, and the window showed the page: "Connection no
  longer valid" and both paragraphs, word for word the template's. The
  answer was 400 and the log has
  `Authorize request rejected invalid=client_id`. So that window asks
  for HTML.
- Registration alone writes nothing. The owner deleted the connector and
  created it again; `/register` answered 201, and the state directory was
  still empty.
- The first sign-in writes the clients file. The log has
  `Client kept across restarts client=<id>` at the instant of the
  successful login. `/app/state/oauth_clients.json` then existed with
  mode 600, owned by root, with no temporary file beside it. It held one
  entry with the keys `client`, `signed_in` and `last_token`, both dates
  that day.
- The client ChatGPT registered is stored with
  `token_endpoint_auth_method` `client_secret_post` and a client secret;
  its `client_name` is "ChatGPT". Read from the saved entry. So ChatGPT
  did not ask for `none`. Whether it sent `client_secret_post` or left
  the field out is not shown: the SDK stores that value in both cases.
- After a restart with the client saved, one sign-in was enough. The
  owner ran `docker compose restart mcp_server` on the VM. The server
  logged `Loaded saved clients count=1` and did not rewrite the file.
  ChatGPT's next `POST /mcp` got 401; the access token it held was nine
  minutes old. It sent no refresh and no `/revoke`, and asked to
  reconnect.
  `/authorize` with the same client ID answered 302, the form came up,
  and after one sign-in `/token` answered 200 and `/mcp` 200. Nothing
  was sent to `/register`, and the owner did not touch the connector.
  This was one restart, and that access token had not expired; the
  other case is under "Still unchecked".
- The `mcp_server` log has no `ERROR` line and no traceback from the
  deploy to the end of these checks.

What ChatGPT was seen to do is in
[technical-notes.md](technical-notes.md#chatgpt-oauth).

### Still unchecked

Against the deployed server:

- A real Claude Desktop connecting with the shared token and calling a tool
  since the switch to OAuth. The check on record is a curl session, and the
  server now advertises OAuth metadata. How the client is configured is in
  [technical-notes.md](technical-notes.md#connecting-clients).
- A failed login through the form in a browser: the URL should end at
  `/login?error=...`, the browser should not offer to resubmit, and the
  error banner should be readable.
- That `/revoke` revokes. ChatGPT has called the route when
  reconnecting, though not every time, and it answered 200 twice on
  2026-12-22, but nobody checked that the tokens stopped working. The
  script has no step for it and no test goes through the route.
- That routes not listed in Nginx are dropped, and that CORS and
  `WWW-Authenticate` headers arrive intact.
- That ChatGPT recovers with one sign-in after a restart with a saved
  client (ADR-029) whose access token has expired, that is, after more
  than an hour without use. The recovery seen on 2026-12-30 was with an
  access token that had not expired: the 401 came from `/mcp` and
  ChatGPT sent no refresh. With an expired one ChatGPT refreshes first,
  and the server answers 400 `invalid_grant` (checked in-process and in
  Docker locally); what ChatGPT does next has not been seen. The only
  recoveries on record after a failed refresh were after a 500, with the
  client still known. Two refreshes that were answered 400, on
  2026-04-06 and 2026-12-27, were followed by no `/authorize` in the
  log. It will show at the first restart or deploy that finds the
  connector unused for more than an hour: ChatGPT should ask to
  reconnect and one sign-in should be enough, with no `POST /register`
  in the log.
- The page of ADR-030 at `/login`, in a browser. It was seen in
  production only at `/authorize`; at `/login` it is covered by tests.

On real data:

- Hybrid search (ADR-027) has no recorded acceptance run. Searches from
  ChatGPT completed without error on 2026-12-29, but nobody compared the
  results with what was expected. The checks planned
  were: a query with only a surname returns email from or to that contact;
  the sender filter matches part of an address; a query about content still
  works; previews are not empty. Three Qdrant behaviours were marked "verify"
  and have no result: full-text matching on the list-valued `to` field, a
  `should` clause combined with `must` not returning everything, and how
  addresses are tokenized.
- Whether the mail server supports `SEARCH HEADER References`, which the
  thread lookup depends on. If it does not, every thread goes through the
  fallback, which is defective for replies (see above).

### Multi-operator validation (planned, never run)

- Two operators configure Claude Desktop with the shared token and each runs
  the three tools.
- Both search at the same moment. The plan expected to look for
  interference; since tool calls run one at a time in the server, what this
  would show is the second request waiting for the first.
- Three or more simultaneous `get_thread` calls on one mailbox, to find the
  practical connection limit (see [technical-notes.md](technical-notes.md#imap)).
- A full drafting session: describe the email, let the assistant search and
  read the thread, check the draft makes sense in context.

### Performance targets

The targets of under 2 seconds for a search and under 5 for a thread were
never measured. The only figures are estimates from the code review of April
2026: embedding the query adds roughly 200 to 500 ms to each search, and the
IMAP TLS handshake and login cost roughly 1 to 3 s for each `get_thread`.

## Open question

**How credentials reach the operators.** Nothing defines how the shared token
is handed out for Claude Desktop, or how OAuth usernames and passwords are
handed out for ChatGPT. A password manager with a shared vault was the
suggestion when the question was raised.

## Technical debt

| Area | Issue | Direction |
|------|-------|-----------|
| MCP tools | Clients are lazy module-level globals in `tools.py`; hard to test in isolation | Use FastMCP's lifespan or inject them |
| MCP tools | The tools are sync functions and block the event loop, so one slow call delays every request | Make them async, or run the blocking work in a thread |
| Configuration | `/app/accounts.json` is hard-coded in the indexer and the tools, so neither runs outside Docker unless that path exists | Read the path from an environment variable, as `OAUTH_USERS_FILE` does |
| Configuration | The server does not check at start-up that `oauth_users.json` is a file; the failure appears at the first login | Check at start-up and log clearly |
| Search | Every search calls the OpenAI API to embed the query | Cache recent query embeddings |
| Threads | Every `get_thread` opens a new IMAP connection | Pool or keep connections (`FI-06`) |
| Indexer | The duplicate check scrolls with a filter | Retrieve by point ID, which is derived from the Message-ID |
| Indexer | IMAP reconnection is tried once | Backoff with a retry count |
| Indexer | The main loop catches everything and carries on, so a permanent error logs forever | Count consecutive failures and back off |
| Indexer | Accounts are indexed one after another | Index in parallel if a cycle ever exceeds the poll interval |
| Indexer | `SIGTERM` can interrupt a batch | Handle the signal and finish the batch |
| Indexer | Qdrant calls are not retried (`NFR-REL-03`) | Backoff, then abort the cycle |
| IMAP client | `socket.setdefaulttimeout` is process-wide | Per-connection timeouts |
| IMAP client | `clean_body()` is a pure function that lives in the IMAP module; the embeddings module imports it from there | Move it to a utilities module |
| Data | One Qdrant instance, no backup | Snapshot the volume. For scale, Qdrant's cluster mode or its hosted service |
| Dependencies | Versions are pinned (ADR-028), so nothing updates by itself, security fixes included | Run `./zz-tools/lock-deps --upgrade` from time to time, test and deploy |
| Dependencies | The base image tag `python:3.12-slim` and the shared package's build backend still float | Pin them if a rebuild ever breaks because of them |
| Dependencies | Since the deploy of 2026-12-29 `qdrant-client` is 1.21.0, now pinned, against a Qdrant v1.17.1 server. The client warns at start-up that the versions are incompatible, because the minor versions differ by more than one. Every call seen so far answered 200 | Pin the client to the server's minor version in `app/constraints.txt`, or upgrade Qdrant |
| Dependencies | Test dependencies of `app/mcp_server/tests` (`anyio`, `httpx`, and `uvicorn` since ADR-030) are declared nowhere | Add a dev requirements file |
| Dependencies | `starlette`, `pydantic` and `python-multipart` are used directly but only installed through `mcp` | Declare them |
| Dependencies | The code calls Qdrant's `query_points`, while the declared floor is `qdrant-client>=1.9`. Whether 1.9 has that method was not checked; the pinned version is 1.21.0, which has it | Check and raise the floor if needed |
| Dependencies | `imap-tools` has a single maintainer; `mcp` is pinned below 2 | Watch both. Without `imap-tools` the fallback is `imaplib` with hand-written parsing, a large job |
| Operations | No health endpoint that checks dependencies. The deploy check sends an `initialize`, which touches neither Qdrant nor IMAP, and the last step only prints `docker compose ps` | Add one with `custom_route()` that checks Qdrant; fail the play on a container that is not running |
| Operations | An unknown access token is rejected without a log line, so 401s after a restart are hard to tell apart | Log it, mentioning a possible restart |
| Operations | There is no `.dockerignore`, and each image copies its whole service folder and `app/shared`, tests included. A commit that changes only tests therefore changes the image, and the next deploy recreates the container; for `mcp_server` that signs every ChatGPT user out. Seen locally on 2026-12-30: with any file under `app/mcp_server` changed, `docker compose up -d --build` recreated the container; with nothing changed it left it running. Not checked on the VM | Add `app/.dockerignore` that leaves out `tests/`, `__pycache__` and `.pytest_cache`, or copy only the modules each service runs |
| Operations | Plain-text logs, no metrics (`FI-05`, `HARD-04`) | Structured logs, then metrics |
| Operations | Token lifetimes are constants (`HARD-02`) | Read them from the environment |
| Search | The score threshold cannot be changed without a code change (`SEARCH-06`) | Environment variable |

## Test gaps

- `app/mcp_server/tools.py` has no tests, and `main.py` only three, in
  `test_main.py`: two on where it keeps the clients file and one on the
  page of ADR-030. A `test_wiring.py` with four tests was planned
  (provider wired, registration options, metadata routes, shared secret)
  and never written.
- The indexer has no tests: state handling, batching, the main loop.
- `test_qdrant.py` checks point IDs and method signatures only. No test
  calls a search or an upsert. The metadata search and the merge of ADR-027
  were to have tests; none exists.
- The IMAP client is tested only through its pure helpers. Connecting,
  `fetch_since`, `fetch_thread` and the reconnect path have no tests.
- No test covers the mail pipeline end to end, and none runs against a real
  IMAP server, although that was promised from an early phase. The
  reconciliation stub's TODO waits for exactly that.
- OAuth, in general: only the refresh tests (`TestRefreshOverHttp`), the
  registration tests (`TestDynamicRegistrationOverHttp`) and the restart
  tests (`TestClientsSurviveARestart`) go through the SDK's `/register`,
  `/authorize`, `/token` and `/mcp`. Those of the page of ADR-030
  (`test_unknown_client.py`) use the SDK's `/register` and `/authorize`
  and no token. The scope default for clients
  registered without scopes is asserted only on refreshed tokens. A 401
  from `/mcp` is checked for an access token replaced by a refresh and
  for one issued before a restart; a 401 from `/token` only for a wrong
  client secret. No test sends an unknown client to `/token` or
  `/revoke`, and none covers PKCE rejection or `/revoke` over HTTP.
- OAuth, the login form: one flow test sends `resource` but none asserts
  that the code keeps it, and losing it in the failure redirect would go
  unnoticed. Losing `redirect_uri_provided_explicitly` there is caught
  since 2026-12-30 by the flows that retry after a wrong password. The
  form's `action` URL is never inspected; no test checks that a hostile
  client name is escaped.
- OAuth, the provider: no test checks that the `authorize()` URL carries
  `redirect_uri_provided_explicitly`, `scope` or `resource`.
- `zz-tools/hash-password` has no automated test.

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
| FI-01 | Terraform to Ansible hand-off without manual steps | Done, see ADR-019 |
| FI-02 | Zero-downtime deployment | Rebuild only the changed service, or blue-green with Compose profiles |
| FI-03 | Automatic rollback | Tag images on a good deploy and fall back to the previous tag |
| FI-04 | Reconciliation of deleted email | The defect above |
| FI-05 | Monitoring and alerting | A Prometheus metrics endpoint on both services, a Grafana dashboard, alerts on indexer failure or prolonged lag. Metrics: indexing lag, search latency, errors |
| FI-06 | IMAP connection pooling | For `get_thread` under concurrent use |
| - | Remote Terraform state | Deferred on purpose, see ADR-021 |
| - | Document re-authentication after a restart | Operators are not told that a restart signs ChatGPT users out. Since ADR-029 signing in again is enough when the server kept the client: seen once in production, on 2026-12-30, with an access token that had not expired (the other case is under "Still unchecked"). The connector has to be deleted and created again only when the server no longer knows its client: one registered before ADR-029 was deployed, one that nobody signed in through before a restart, one unused for 365 days, one whose sign-in never reached the clients file (logged as `Client not kept across restarts`), or any after the `mcp_server_state` volume is lost. Since ADR-030 the server's page says so in the browser when it happens, as it did in the window ChatGPT opened on 2026-12-30; a document for operators is still missing |
| - | A way to decline on the login form | The form has no cancel action, so the client never receives `access_denied` |
| - | Document how operators connect a client | The client entry exists only in [technical-notes.md](technical-notes.md#connecting-clients), and was not tried with Claude Desktop |
