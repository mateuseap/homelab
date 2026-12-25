# Operations

Core is where the homelab is run from: cleaning, backups, checks, updates, addresses and new projects. Core's own pod can only read. This page is about the two parts that act for it.

```mermaid
flowchart LR
    you([You]) -->|"Google, owner only"| core["<b>Core</b><br/>/api/ops"]
    core --> ops["<b>ops</b><br/>schedule, history, live"]
    agent["<b>homelab-agent</b><br/>on the server"] -->|asks for work| ops
    agent -->|works| server[Server and cluster]
    you -->|"Create, on GitHub"| issue[Request, as an issue]
    issue --> changes["<b>changes.yml</b>"] -->|"test, merge, release, watch"| git[(main)]
    git -->|ArgoCD| server
```

| Part | Code | Lives in |
|------|------|----------|
| `ops` | `platform/ops/ops.py` | Namespace `ops`, one pod, SQLite in a small volume |
| `homelab-agent` | `agent/` | A systemd service. Its code is `main`, in `/opt/homelab`, and it takes a new version when idle. A preview reads the newest `main` first |
| Requests | `changes/`, `.github/workflows/changes.yml` | GitHub Actions |

## Work and changes

**Work** happens on the server at once. It is a closed list, written in `agent/`:

| Routine | Usual time (UTC-3) | Leaves alone |
|---------|--------------------|--------------|
| `images`, `docker`, `transcodes`, `logs` | Weekly, monthly, daily, weekly | What is in use, what a manifest names, every volume |
| `packages` | When asked | k3s and Docker |
| `backup`, `projects`, `cluster` | When asked, daily, daily | The databases are only read |
| `restore` | Weekly | Restores into a temporary database |
| `vulnerabilities`, `checkup` | Weekly, daily | Everything. They only look |
| `rollout` | When asked | Restarts one app of ours with its newest image |
| `library-remove` | When asked | Every other title, and what somebody is watching |

**A change** goes through git, because git is what the server obeys. Core works it out on a copy of the repository, shows the lines, and opens a GitHub issue already written. Your click on **Create** is the permission. The workflow then works it out again from the few values in the issue, runs `tests/all.sh`, merges, releases, waits for the address to answer, and undoes it if it does not.

| Change | File |
|--------|------|
| Add, move, close or protect an address | `changes/domains.py` |
| New project, its settings, its end | `changes/apps.py` |
| Update chosen apps, and which updates go in alone | `changes/plan.py`, `changes/policy.py` |

## Limits

- Every value has a pattern, a list or a range. `ops` checks it, and the agent checks it again (`platform/ops/limits.py`).
- `/api/ops` answers only the addresses in `platform/ops/owner`. A person allowed to open Core gets "This part is the owner's".
- `ops` reads the cluster without permission for secrets, and has no way out to the internet.
- The agent opens no port. It asks for work, so nobody can call it.
- No key of GitHub lives on the server. Whoever got in could not change this repository.
- A request from any other GitHub account is ignored, and the workflow asks who sent it twice.

## A project created from Core

Its repository comes from a template (`template-site`, `template-app` or `template-api`), and here it is one file:

```yaml
# apps/reading-list/app.yaml
name: reading-list
title: Reading list
stack: app
size: small
database: true
hosts:
  - { host: reading-list.lab.mateuseap.com, access: google, index: false }
```

`charts/app` turns it into the deployment, service, routes, certificate, network rules, metrics and database, and `argocd/apps.yaml` finds every `apps/*/app.yaml` by itself. New images of these projects go live alone, a few minutes after the build.

## By hand, on the server

```bash
systemctl status homelab-agent
journalctl -u homelab-agent -f
cd /opt/homelab/agent && python3 agent.py preview images '{"keep": 1}'   # what it would do
bash /opt/homelab/agent/install.sh                                        # install or repair
```

`python3 tests/ops-test.py` and `python3 tests/changes-test.py` cover both sides without a server.
