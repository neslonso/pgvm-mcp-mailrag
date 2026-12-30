# AI working notes

Reference material for people and AI agents working on this repository. It
records why the code is the way it is, what the identifiers in code comments
mean, and what is known to be unfinished.

It is a reference, not a status tracker. For what the system does and how to
run it, read the top-level `README.md`. For conventions, read `CLAUDE.md`.

## Contents

| File | Use it for |
|------|------------|
| [decisions.md](decisions.md) | Architecture decisions `ADR-001` to `ADR-029`, with rationale and current status |
| [oauth-decisions.md](oauth-decisions.md) | The `D-xx` decisions of the OAuth work, and which source file each `D-xx` comment refers to |
| [requirements.md](requirements.md) | Requirement IDs (`SEARCH-01`, `PROV-03`, `TEST-04`, ...) and whether the code meets them |
| [technical-notes.md](technical-notes.md) | Non-obvious behaviour of the MCP SDK, Nginx, Docker, bcrypt, Proxmox and IMAP that shaped the code; how clients connect; external references |
| [backlog.md](backlog.md) | Known defects, technical debt, deferred improvements and verification that was never done |

## Resolving an identifier found in the code

| You see | Look in |
|---------|---------|
| `ADR-012` | [decisions.md](decisions.md) |
| `D-07` | [oauth-decisions.md](oauth-decisions.md). The numbering restarts in every phase, so first find the phase from the file the comment is in |
| `STORE-`, `USER-`, `PROV-`, `LOGIN-`, `WIRE-`, `DOCK-`, `NGINX-`, `TEST-`, `HARD-` | [requirements.md](requirements.md), OAuth section |
| `SEARCH-`, `THREAD-`, `RECENT-`, `INDEX-`, `AUTH-`, `INFRA-`, `NFR-` | [requirements.md](requirements.md), original section |
| `FI-02` | [backlog.md](backlog.md), deferred improvements |
| `OQ-001` to `OQ-006`, `BLK-001`, `BLK-002` | Open questions and blockers of the original plan. All were settled (packaging in ADR-013, deleted email in ADR-012; three were requests for credentials or a DNS record) except `OQ-006`, how credentials reach the operators: see [backlog.md](backlog.md#open-question) |
| `Phase 14`, `Plan 02` | Historical build phases. The plans were not kept; the relevant outcome is in the files above |

## Where this came from

The project was built in two planned stages: the original system (18 phases,
March 2026) and OAuth support for ChatGPT (8 phases, April 2026). Each stage
produced planning documents that were never published. In December 2026 those
documents were audited against the code, and the parts that were still true
and not recoverable from the code were distilled into this folder.

Everything here was checked against the code on 2026-12-22. On 2026-12-23
the planning documents were read again in full against this folder, and what
was missing, incomplete or wrong was added or corrected. Statements marked
"not verified" could not be checked without a live deployment.

The planning documents came in part from research done before the code
existed, and some of their claims about the SDK turned out wrong. Where this
folder repeats such a claim without a check against the code or the SDK
source, it says so.

## Keeping it useful

- When a decision changes, edit its entry and set the status. Do not delete it:
  code comments keep citing the ID.
- New decisions get the next `ADR` number.
- Items in `backlog.md` are removed when fixed.
- Security weaknesses that are not yet fixed are kept out of this folder's
  published files. They live in `security-pending.local.md`, which is
  gitignored.
