# pgvm-mcp-mailrag

MCP server that gives AI assistants (Claude Desktop, ChatGPT) semantic search access to shared IMAP mailboxes for email drafting assistance.

## How it works

An **indexer** daemon polls IMAP accounts, generates embeddings with OpenAI (`text-embedding-3-small`), and stores them in Qdrant. An **MCP server** exposes three tools over Streamable HTTP for AI assistants to query those emails:

- **search_emails** — hybrid semantic + metadata search across all indexed mailboxes
- **get_thread** — retrieve a full email thread with body text (live IMAP fetch)
- **get_recent_emails** — latest emails by date, filterable by account/sender/recipient

Auth supports both shared-secret Bearer tokens (Claude Desktop) and OAuth 2.1 (ChatGPT).

## Architecture

```
Claude Desktop / ChatGPT
        │
      HTTPS
        │
    Nginx (:443, Let's Encrypt)
        │
    MCP Server (:8765) ──── IMAP Servers (live thread fetch)
        │
    Qdrant (:6333)
        ▲
    Indexer ──── IMAP Servers ──── OpenAI API (embeddings)
```

All services run as Docker containers on a single Debian 12 VM (Proxmox). Nginx runs on the VM outside Docker. All container ports are bound to `127.0.0.1` — only Nginx is exposed to the internet.

## Prerequisites

- A Proxmox VE host with cloud-init support
- A public IP address (tested with OVH IP Failover)
- One or more IMAP accounts
- An OpenAI API key
- A domain name with DNS pointing to the VM IP

No local runtime dependencies beyond `bash`, `curl`, `unzip`, and either `python3` or [uv](https://docs.astral.sh/uv/). Terraform and Ansible are downloaded automatically by the wrapper scripts.

## Setup

### 1. Configuration files

Copy each example and fill in your values:

```bash
cp infra/terraform/terraform.tfvars.example  infra/terraform/terraform.tfvars
cp infra/ansible/group_vars/all.yml.example  infra/ansible/group_vars/all.yml
cp infra/ansible/vault.yml.example           infra/ansible/vault.yml
```

| File | Contains | Gitignored |
|------|----------|------------|
| `terraform.tfvars` | Proxmox credentials, VM specs, network config | Yes |
| `group_vars/all.yml` | Domain, repo URL, polling intervals | Yes |
| `vault.yml` | API keys, IMAP passwords, deploy key, OAuth users | Yes |

### 2. Encrypt the vault

```bash
ansible-vault encrypt infra/ansible/vault.yml
```

You'll be prompted to set a password. Store it in `.vault_pass` (gitignored) for non-interactive use:

```bash
echo 'your-vault-password' > .vault_pass
```

To edit later: `ansible-vault edit infra/ansible/vault.yml`

### 3. Cloud-init network snippet (OVH /32 only)

OVH IP Failover uses `/32` addresses where the gateway is outside the subnet, requiring an explicit on-link route that Proxmox cloud-init cannot configure. A network-config snippet must be uploaded to the Proxmox node once:

1. Copy `infra/proxmox-snippets/mailrag-network-config.yaml.example` and fill in your IP, MAC, and gateway.
2. Upload to the Proxmox node via its web shell:
   ```bash
   cat > /var/lib/vz/snippets/mailrag-network-config.yaml << 'EOF'
   <paste contents>
   EOF
   ```
3. Reference the snippet in `terraform.tfvars`:
   ```
   network_config_file_id = "local:snippets/mailrag-network-config.yaml"
   ```

The snippet persists on Proxmox across VM recreations. If your provider gives you a normal subnet (not `/32`), you can skip this step and use Proxmox's built-in cloud-init network configuration.

### 4. SSH deploy key

A dedicated Ed25519 key pair in `infra/ssh/` is used for cloud-init injection and Ansible provisioning. Only the public keys are tracked; the private keys are gitignored.

To generate a new pair:

```bash
ssh-keygen -t ed25519 -C "mailrag-deploy" -f infra/ssh/mailrag -N ""
```

After generating, update `ssh_public_key` in `terraform.tfvars` with the contents of `infra/ssh/mailrag.pub`.

A separate deploy key is needed for GitHub access from the VM (so Ansible can `git clone` the repo). Generate it the same way and add the public key to the GitHub repo under Settings → Deploy Keys (read-only).

### 5. Deploy

```bash
./zz-tools/tf init            # Download Terraform + Proxmox provider
./zz-tools/tf apply           # Provision the VM
./zz-tools/ansible-playbook   # Configure VM + deploy app (prompts for vault password)
```

Ansible connects to the VM via SSH, clones this repo, renders `.env`, `accounts.json`, and `oauth_users.json` from the vault variables, and runs `docker compose up`.

### 6. Subsequent updates

```bash
git push                       # Push code changes
./zz-tools/ansible-playbook   # Re-deploy (idempotent, preserves data volumes)
```

## Wrapper scripts

Terraform and Ansible are not installed globally. Repo wrappers download and cache the exact versions needed:

| Script | What it does |
|--------|-------------|
| `./zz-tools/tf` | Downloads Terraform, runs DNS check, executes in `infra/terraform/` |
| `./zz-tools/ansible-playbook` | Installs Ansible in a venv (with `python3`, or with `uv` if there is no `python3`), resolves VM IP from Terraform state, runs playbook |
| `./zz-tools/hash-password` | Generates a bcrypt hash for `oauth_users.json`. Runs through `uv`; without it, `pip install bcrypt` and run `python3 zz-tools/hash-password` |
| `./zz-tools/test-oauth.sh` | Manual OAuth flow check against a deployed server (uses `python3`, or `uv` as fallback) |
| `./zz-tools/devctl` | TUI that wraps deploy, SSH, dashboards, status, and project info |

All binaries and venvs are cached in `zz-tools/.cache/` (gitignored). `devctl` downloads [gum](https://github.com/charmbracelet/gum) on first use.

## SSH access

```bash
ssh -i infra/ssh/mailrag debian@<VM_IP>
```

Or use `./zz-tools/devctl` → SSH.

## Dashboards

All dashboards are bound to localhost on the VM. Access via SSH tunnels:

```bash
# Dozzle — container log viewer
ssh -i infra/ssh/mailrag -N -L 8080:localhost:8080 debian@<VM_IP>
# → http://localhost:8080

# Qdrant — vector DB dashboard
ssh -i infra/ssh/mailrag -N -L 6333:localhost:6333 debian@<VM_IP>
# → http://localhost:6333/dashboard
```

Or use `./zz-tools/devctl` → Dashboards.

## Local development

Requires Docker and Docker Compose.

```bash
cp app/.env.example             app/.env
cp app/accounts.json.example    app/accounts.json
cp app/oauth_users.json.example app/oauth_users.json    # Required even without OAuth: the stack mounts it
```

Edit each file with real values, then:

```bash
cd app
docker compose up -d qdrant           # Start Qdrant only
docker compose up -d --build          # Full stack
docker compose logs -f indexer        # Watch indexer
docker compose logs -f mcp_server     # Watch MCP server
```

## Running tests

Shared library tests:

```bash
cd app/shared
pip install -c ../constraints.txt -e ".[dev]"
python -m pytest tests/
```

MCP server tests (requires shared library installed first):

```bash
cd app/mcp_server
pip install -c ../constraints.txt -r requirements.txt
python -m pytest tests/
```

`app/constraints.txt` lists the exact version of every Python package. The
Docker images install from it too, so the tests run on what production runs.
After changing a dependency, regenerate it with `./zz-tools/lock-deps`
(needs [uv](https://docs.astral.sh/uv/)).

## Project structure

```
app/
  docker-compose.yml              # 4 services: qdrant, indexer, mcp_server, dozzle
  shared/                         # Python library (pip-installed in both containers)
    src/shared/
      models.py                   # EmailRecord, AccountConfig (Pydantic)
      embeddings.py               # OpenAI embedding client
      imap_client.py              # IMAP fetch + thread reconstruction
      qdrant.py                   # Qdrant vector DB client
    tests/
  indexer/                        # IMAP → embeddings → Qdrant daemon
    main.py
  mcp_server/                     # MCP Streamable HTTP server
    main.py, tools.py, auth.py    # Core server + tool definitions + auth
    oauth_provider.py             # OAuth 2.1 provider (ChatGPT support)
    login.py, oauth_store.py      # Login flow + client and token storage
    oauth_users.py                # User credential verification
    unknown_client.py             # Page for an unknown OAuth client at /authorize
    templates/login.html          # OAuth login form and error pages (Jinja2)
    tests/

infra/
  terraform/                      # Proxmox VM provisioning
    main.tf, variables.tf, outputs.tf
  ansible/                        # VM configuration + app deployment
    playbook.yml                  # 4 roles: base, docker, nginx, deploy
    vault.yml.example             # Template for encrypted secrets
    group_vars/all.yml.example    # Template for non-secret config
  ssh/                            # Deploy key pair (only .pub tracked)

docs/
  IA/                             # Decisions, requirement IDs, technical notes, backlog

zz-tools/
  devctl                          # TUI for all operations
  tf                              # Terraform wrapper
  ansible-playbook                # Ansible wrapper
  hash-password                   # Bcrypt hash generator for OAuth users
  test-oauth.sh                   # OAuth flow test script
```

## Key decisions

| Decision | Choice |
|----------|--------|
| MCP transport | Streamable HTTP (SSE is deprecated) |
| Auth | Shared Bearer token + OAuth 2.1 |
| OAuth state | Tokens in memory; clients kept in a Docker volume once someone signs in through them |
| Embeddings | OpenAI `text-embedding-3-small`, 1536 dimensions |
| Vector DB | Qdrant, cosine distance, score threshold 0.3 |
| Thread reconstruction | JWZ algorithm (References → In-Reply-To → self) |
| Point IDs | Deterministic UUID5 from Message-ID (idempotent upserts) |
| Email bodies | NOT stored in Qdrant — fetched live from IMAP |
| TLS | Let's Encrypt via Certbot, auto-renewal |
| Deployment | Manual: `tf apply` + `ansible-playbook` (no CI/CD) |
| Terraform state | Local (no remote backend) |
