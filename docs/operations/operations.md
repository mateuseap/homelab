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
| `vulnerabilities`, `checkup` | Daily, daily | Everything. They only look |
| `repairs` | When asked | Only the apps that were chosen start again, one at a time, with the same version |
| `rollout` | When asked | Restarts one app of ours with its newest image |
| `library-remove` | When asked | Every other title, and what somebody is watching |

**A change** goes through git, because git is what the server obeys. Core works it out on a copy of the repository, shows the lines, and opens a GitHub issue already written. Your click on **Create** is the permission. The workflow then works it out again from the few values in the issue, runs `tests/all.sh`, merges, releases, waits for the address to answer, and undoes it if it does not.

| Change | File |
|--------|------|
| Add, move, close or protect an address | `changes/domains.py` |
| New project, its settings, its end | `changes/apps.py` |
| Update chosen apps, and which updates go in alone | `changes/plan.py`, `changes/policy.py` |
| Fix known vulnerabilities | `changes/fixes.py`, `.github/workflows/repair.yml` |

## Known vulnerabilities

Every night the agent reads the packages inside every running image with Trivy and tells Core how many are known, which ones have a fix, and what takes them out. You choose, and Core shows what would happen before it happens.

| The image is | What happens | You confirm |
|---|---|---|
| Of another project | The robot repairs it without waiting for the project, with the same version, and tries it ([how](updates.md#repaired-images)). The agent puts it to work | In Core |
| Of another project, with a newer version that has fewer | It moves to that version, like any update | On GitHub |
| Ours, on `latest` | Its own `fix.yml` runs `repair.yml` of this repository there: the packages move to the versions with the fix, inside the ranges the project accepts, its tests run, it is released, and the image is built from nothing on a base of today | On GitHub |
| Ours, on a fixed image (`PINNED` in `changes/fixes.py`) | The same repair. Then a pull request here moves the app to the new image, and it is reverted if an address stops answering | On GitHub |
| Ours, with a staging | The repair only goes to staging. A second request takes the same image to production, with a backup of today | On GitHub, twice |
| Any of them, with nothing left that has a fix | It stays, and the page says why it can | |

The new images are started, read again, and the run ends with the numbers of before and after. What only a new major version fixes is a change in the code: it stays, and the page stops offering it.

The first repair asks for a key, once: a fine-grained token with **Actions: write** and nothing else, kept as the secret `REBUILD_TOKEN` of this repository. It can press a button in each repository and cannot write code. What a repair may do is decided by the `permissions` of each `fix.yml`.

A key covers one owner, so the organization has its own: `REBUILD_TOKEN_ORIGINLABS`, limited to the repositories that are repaired from here. GitHub ends it after a year at most, and a repair says so when it happens: make another, and keep it under the same name. `KEYS` in `changes/fixes.py` says which key opens which owner.

A repository joins with that file, `workflow_dispatch` in its tests, and `no-cache` when its image is published by hand:

```yaml
name: Fix vulnerabilities
on: workflow_dispatch
permissions: { contents: write, pull-requests: write, actions: write }
concurrency: fix
jobs:
  fix:
    uses: mateuseap/homelab/.github/workflows/repair.yml@main
    with: { publish: publish-images.yml, tests: ci.yml }
```

`tests` runs in the branch of the repair, before anybody merges it. When it is the same workflow that publishes, it must publish only from `main` (and `develop`, for a staging).

An app on a fixed image also publishes a tag of its own for each run, `${{ github.sha }}-${{ github.run_id }}`, and has a line in `PINNED`. A repair only goes in when what runs is what is in `main`, so it never carries other work with it.

It also needs **Settings, Actions, Allow GitHub Actions to create pull requests**, in the organization too when there is one. The projects made from the templates have the file already.

### Putting a repaired image to work

`agent/repairs.py` does it, for the apps that were chosen and no other:

1. It downloads the repaired image. If it does not arrive, nothing changes for that app.
2. It writes which image is given for which in the ConfigMap `kube-system/safe-images`. The policy in `platform/safe/policy.yaml` gives it to every pod that asks for the original, so no manifest, chart or file of k3s changes.
3. It starts the app again and waits until it is ready and every public address still answers. ArgoCD, `kube-system` and 9Router go last.
4. If it does not work in six minutes, it writes the digest in the annotation `homelab.mateuseap.com/refused` of that namespace, the original image comes back, and that repair is not offered again.
5. It reads the images again. The run ends with the numbers of before and after.

The streaming server runs outside Kubernetes and reads the same ConfigMap. It has its own test and way back, and Jellyfin waits until nobody is watching.

The policy never stops a pod: without the ConfigMap, or with a mistake in it, the original image runs. To take every repaired image out, delete the ConfigMap and start the apps again:

```bash
kubectl -n kube-system get configmap safe-images -o yaml   # what is given for what
kubectl -n kube-system delete configmap safe-images
```

## Limits

- Every value has a pattern, a list or a range. `ops` checks it, and the agent checks it again (`platform/ops/limits.py`).
- `/api/devices/next` and `/api/devices/report` are open to the internet and limited to 120 requests a minute for each token. Without a token it answers 403, before anything else is looked at.
- `/api/ops` answers only the addresses in `platform/ops/owner`. A person allowed to open Core gets "This part is the owner's".
- `ops` reads the cluster without permission for secrets, and has no way out to the internet.
- The agent opens no port. It asks for work, so nobody can call it.
- No key of GitHub lives on the server. Whoever got in could not change this repository.
- A request from any other GitHub account is ignored, and the workflow asks who sent it twice.

## Devices at home

`/api/devices/next` and `/api/devices/report` are the only addresses of `ops` outside the Google gate. What is at home has no Google account to show, so each device sends a token of its own, and the answer is yes (200) or no (204). See [ADR-011](../adr/011-devices-at-home.md).

| Device | Asks | What it does with a yes |
|--------|------|-------------------------|
| `notebook` | Waits on the line for up to 20 seconds, again and again | `systemctl suspend` |
| `gateway`, an ESP32 | Every 5 seconds | Sends the Wake-on-LAN packet |

- **What a device does is written in the device**, in the folder `gateway/` of the private Core repository. Whoever took `ops` over could suspend a notebook, and nothing more.
- **A run ends by what happened.** Asleep means that it went quiet after the order, awake means that it spoke again. An order to sleep that nobody takes in 10 seconds is dropped, or the notebook would sleep the moment it woke.
- **The notebook also says how its hardware is** (`/api/devices/report`, only with its token): processor, memory, GPU, battery and the programs that use them. A yes in the answer means that somebody is looking at the page, and the next report comes in 3 seconds instead of 20. `ops` keeps the last one and no series. It has no name of a session, a folder or a command.
- **The tokens** are in the secret `ops-devices`, one key each. Without the secret nothing at home gets in, and the rest of `ops` works. To change one, seal it again and put the same value in the device. `ops` reads them each time, so the old one stops working about a minute after the secret changes.

## A project created from Core

Its repository comes from a template, and here it is one file:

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

### The templates

| Template | Stack in `app.yaml` | What is inside |
|----------|---------------------|----------------|
| [template-site](https://github.com/mateuseap/template-site) | `site` | React 19 and Halora, built to files and served by nginx |
| [template-app](https://github.com/mateuseap/template-app) | `app` | React 19 and Halora, with an API in Hono and PostgreSQL in the same container image |
| [template-api](https://github.com/mateuseap/template-api) | `api` | FastAPI and PostgreSQL, with a first page on Halora that lists the routes read from the code |

- **The look is [Halora](https://designsystem.lab.mateuseap.com).** Light and dark, components as plain classes, and nothing to design before the first useful page. `site` and `app` carry it in their own build, `api` takes a fixed version from the CDN with a checksum.
- **The colour is one number**, `hue` in `project.json`. It is born from the name, the first page has a slider to choose another, and a test tries the 360 of them against WCAG AA.
- **The first push finishes the job.** `template/setup.mjs` writes the name, the colour and the README of the project, and the folder `template/` disappears. GitHub Actions tests the image, publishes it, and the server takes it.
- **They stay repairable.** `fix.yml` is there from the first day, so Core can take known vulnerabilities out of them.

To change what a new project starts with, change the template. The ones that exist are not touched.

## By hand, on the server

```bash
systemctl status homelab-agent
journalctl -u homelab-agent -f
cd /opt/homelab/agent && python3 agent.py preview images '{"keep": 1}'   # what it would do
bash /opt/homelab/agent/install.sh                                        # install or repair
```

`python3 tests/ops-test.py` and `python3 tests/changes-test.py` cover both sides without a server.
