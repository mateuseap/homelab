<div align="center">

# 🏗 HomeLab

**One VPS, declared in git. Everything else is a `git push`.**  
GitOps · k3s · ArgoCD · Run from one page · Reproducible in ~30 minutes

[![license](https://badgen.net/github/license/mateuseap/homelab?color=5ba3b0)](LICENSE)
[![stars](https://badgen.net/github/stars/mateuseap/homelab)](https://github.com/mateuseap/homelab/stargazers)
[![visitors](https://visitor-badge.laobi.icu/badge?page_id=mateuseap.homelab)](https://github.com/mateuseap/homelab)

</div>

---

## Why HomeLab?

Hand-configured servers rot: undocumented tweaks pile up, migrations become archaeology, and every new project means another SSH session. This repo is the single source of truth for my VPS. ArgoCD watches it and makes the cluster match, so the machine is disposable and the repo is forever.

- **Declarative.** Every workload, cert, secret, and backup job lives here as YAML.
- **Reproducible.** Fresh VPS to full platform in one script plus one DNS record.
- **Self-healing.** Drift gets reverted automatically; deleted resources come back.
- **Run from one page.** Cleaning, backups, updates, addresses, new projects and security fixes start from [Core](#core-where-it-is-run-from), and still end as commits here.
- **Public-safe.** Secrets are sealed with the cluster key, so the repo can stay open.

## Core, where it is run from

[Core](https://core.lab.mateuseap.com) says in one sentence what needs attention, and lets me act on it from the same page, on a computer or on the phone. It cannot break anything by itself: its own pod only reads. Work goes to a closed list on the server, and a change to the infrastructure is still a commit in this repository.

<div align="center">
<img src="docs/assets/core.webp" width="760" alt="Core's first page, with invented problems: two services need a look, every service as a green, amber or red cell, and what to do about each problem" />
</div>

| From Core | What happens |
|-----------|--------------|
| 🧹 **Clean and protect** | 9 routines with a schedule, a switch and a preview: old images, logs, leftovers, backups, a restore that proves them, and a look at the whole server. The exact things to be removed are shown first |
| 🛡 **Fix vulnerabilities** | Every running image is read every night. The ones of other projects are [repaired here](docs/operations/updates.md#repaired-images), with the same version and without waiting for anybody, and go in with one click. Our apps renew their packages, pass their tests and are built again. All of them are [read again](docs/operations/operations.md#known-vulnerabilities) |
| ⬆️ **Update** | 22 components, each with what runs, what exists and whether my settings fit it. An update is tested, released, watched for 12 minutes, and undone if something breaks ([updates](docs/operations/updates.md)) |
| 🌐 **Addresses** | Add, move or close one: DNS, certificate, who may enter, and whether search engines may list it |
| ✨ **New project** | From a name to an address that opens, with repository, image, database, certificate, metrics and backups |
| 🎬 **Library** | The films and series of the streaming server by the space they take, removed with their files, torrent and request |
| 💻 **Devices at home** | Suspend my notebook and wake it, from anywhere. An ESP32 at home calls it over the Wi-Fi. Both ask for orders and get a yes or a no, so nothing at home is open to the outside. While it is awake, its processor, memory, GPU, battery and the cost of the models that run on it are on the same page ([ADR-011](docs/adr/011-devices-at-home.md)) |
| 👥 **Access** | Which Google accounts open which apps |

```mermaid
flowchart LR
    you(["me"]) --> core["<b>Core</b><br/>only reads"]
    core -->|"clean, back up, check"| ops["<b>ops</b><br/>schedule and history"]
    agent["<b>homelab-agent</b><br/>closed list"] -->|asks for work| ops
    agent --> server["server and cluster"]
    home["<b>notebook and ESP32</b><br/>at home"] -->|"ask for a yes or a no"| ops
    core -->|"add, move, fix, update"| issue["request on GitHub<br/>I press Create"]
    issue --> actions["GitHub Actions<br/>test, release, watch, undo"]
    actions --> main[("main")] -->|ArgoCD| server
```

No key of GitHub lives on the server, so whoever got into it could not change this repository. The whole model, with its limits, is in [operations](docs/operations/operations.md).

### A new project, from its name to its address

A form in Core creates the repository from one of three templates and adds one file here, `apps/<name>/app.yaml`. The chart [`charts/app`](charts/app/) turns that file into everything the project needs, and ArgoCD, Core and Grafana find it by themselves.

| Template | What is born | Made with |
|----------|--------------|-----------|
| 🪧 **[template-site](https://github.com/mateuseap/template-site)** | A site, with no server to look after | React, Halora, nginx |
| 🧩 **[template-app](https://github.com/mateuseap/template-app)** | A page, an API and a database, as one container | React, Halora, Hono, PostgreSQL |
| 🔌 **[template-api](https://github.com/mateuseap/template-api)** | An API that documents, measures and migrates itself | FastAPI, Halora, PostgreSQL |

The three come on [Halora](https://designsystem.lab.mateuseap.com), so a project looks finished on its first day. One number, the hue, gives each one a colour of its own, and a test reads all 360 against the contrast of WCAG AA. They arrive with tests, a README, metrics, a container without root, and the workflow that lets Core repair their vulnerabilities.

## What runs on it

Thirty-three applications are self-hosted on the 2 vCPU / 8 GB VPS. Twenty-seven run in the cluster, one folder each under [`apps/`](apps/) and one Application each under [`argocd/`](argocd/); the three products on sale, Capo Aberto, Bem-casado and Licitação na Mão, count production and staging as two. Six are the [streaming server](#streaming-server) and one is Mythria, in Docker Compose on the same host.

| App | Purpose |
|-----|---------|
| ♟ **[ChessKernel](https://github.com/mateuseap/chesskernel)** | Chess platform at [chesskernel.com](https://chesskernel.com), with Postgres and Redis |
| 👾 **[PixelHub](https://github.com/mateuseap/pixelhub)** | Gather-style 2D world with proximity chat and voice through LiveKit ([pixelhub.lab.mateuseap.com](https://pixelhub.lab.mateuseap.com)) |
| 🎵 **[Mixtape](https://github.com/mateuseap/mixtape)** | Open library of interactive 3D sound equipment: MP3 player, CD player ([mixtape.lab.mateuseap.com](https://mixtape.lab.mateuseap.com)) |
| 📻 **[Radiola](https://github.com/mateuseap/radiola)** | Open source desktop app for the second monitor: a record player that shows what is playing in Spotify, YouTube Music or any player, and keeps every album heard on a shelf. Here runs its page, with the room live and the downloads for Linux, Windows and macOS ([radiola.lab.mateuseap.com](https://radiola.lab.mateuseap.com)) |
| 🛵 **[Recife Entregas](https://github.com/mateuseap/recife-entregas)** | A motorbike game in the real centre of Recife, built from OpenStreetMap: deliver, fill the garage with six bikes, or just ride. It runs whole in the browser, on computers and phones, so the server only hands out files ([recife-entregas.lab.mateuseap.com](https://recife-entregas.lab.mateuseap.com)) |
| 🐂 **[Pega Boi](https://github.com/mateuseap/pega-boi)** | Vaquejada in 3D in the countryside of Pernambuco: six vaqueiros, six breeds of horse and six of ox, four towns at six hours of the day, a northeastern announcer and original songs. It runs whole in the browser, on computers and phones, so the server only hands out files ([pegaboi.lab.mateuseap.com](https://pegaboi.lab.mateuseap.com)) |
| 🏰 **Mythria** | My own online role-playing game world, for friends and in closed test: a complete map, 72 hunts in a row, a site with accounts, characters and a map of every hunt, and a client for Windows and Linux. It runs in Docker Compose beside the cluster, with a memory ceiling of its own and a network that only talks to itself ([mythria.lab.mateuseap.com](https://mythria.lab.mateuseap.com)) |
| ✅ **[Gabarito](https://github.com/mateuseap/gabarito)** | Practice exams in the real test format, from the ETE-PE school selection to the AWS and Azure certifications ([gabarito.lab.mateuseap.com](https://gabarito.lab.mateuseap.com)) |
| 🎙 **Sotto** | Writes down meetings while they happen, keeps words and sound to search and play again, and summarizes them through 9Router ([sotto.lab.mateuseap.com](https://sotto.lab.mateuseap.com)) |
| 🎓 **TCC** | Private site for my undergraduate thesis behind an app-level login ([tcc.lab.mateuseap.com](https://tcc.lab.mateuseap.com)) |
| 🧩 **Core** | The first page and the control plane of this homelab, behind Google sign-in: what needs attention, and the button that takes care of it. [More below](#core-where-it-is-run-from) ([core.lab.mateuseap.com](https://core.lab.mateuseap.com)) |
| 🎛 **Halden** | Claude Code, Kiro and Antigravity of my own computers, commanded from any device: conversations with their subagents in a tree, missions shared by several agents, the hardware of the computer and what a local model costs, a workbench with editor, Git and terminals, the usage of 9Router, and notices on the phone. Google, then a passkey that the computer itself checks, and messages the server cannot read ([halden.lab.mateuseap.com](https://halden.lab.mateuseap.com)). Being prepared for other people: [the page and the waiting list](https://gethalden.lab.mateuseap.com) |
| 📦 **Drop** | Shares files for a short time, encrypted in the browser: the server cannot read them. 24 hours or one download by default, only invited Google accounts create, anyone with the link and the password downloads ([drop.lab.mateuseap.com](https://drop.lab.mateuseap.com), [guide](docs/operations/drop-guide.md)) |
| 📑 **Licitação na Mão** | Finds the public tenders that serve each company in Brazil, an Origin Labs product in closed test. It reads the national portal several times a day, about 26 thousand open at once, drawn as one light each on a map of the country. A CNPJ or a word shows the right ones, and each company has a panel with when they close, how much they add up to and where they are, tasks for each one and warnings in the calendar of the phone. The search is open to everyone ([licitacaonamao.com.br](https://licitacaonamao.com.br)) |
| 📑 **Licitação na Mão staging** | What is in `develop`, a few minutes after each merge, at [staging.licitacaonamao.com.br](https://staging.licitacaonamao.com.br) and [licitacaonamao.lab.mateuseap.com](https://licitacaonamao.lab.mateuseap.com): its own database, the sandbox of the payments, one kind of notice only, out of the search engines |
| 🧭 **9Router** | Self-hosted AI gateway providing authenticated rate-limit fallback for Claude Code ([9router.lab.mateuseap.com](https://9router.lab.mateuseap.com)) |
| 🎪 **Capo Aberto** | Production web app and API at [capoaberto.com.br](https://capoaberto.com.br) |
| 🎪 **Capo Aberto staging** | Separate staging environment at [staging.capoaberto.com.br](https://staging.capoaberto.com.br) |
| 🏢 **Origin Labs Landing** | Company landing page, with each product (Capô Aberto, Halden, Bem-casado, Licitação na Mão and Halora) in its own colors and a scene of what it does ([originlabs.lab.mateuseap.com](https://originlabs.lab.mateuseap.com)) |
| 🎨 **[Halora](https://github.com/originlabsbr/halora)** | The Origin Labs design system: documentation and versioned CDN at [designsystem.lab.mateuseap.com](https://designsystem.lab.mateuseap.com). The portfolio, the blog, Gabarito, the Compilers showcase, the Origin Labs and HomeLab landings, and every project born from the [templates](#a-new-project-from-its-name-to-its-address) are built on it |
| 🐞 **Bichos** | Interactive presentation with a battle screen and a 6-minute tournament ([bichos.lab.mateuseap.com](https://bichos.lab.mateuseap.com)) |
| ✏️ **Rabisco** | Drawing game for friends or the classroom, with phone-only rooms, round results and sounds, judged by a doodle classifier that runs on each phone ([rabisco.lab.mateuseap.com](https://rabisco.lab.mateuseap.com)) |
| 💍 **Bem-casado** | Private photo and video wall per wedding, sold as one-time Pix plans: guests join only through revocable QR invites (optional venue lock), post photos and videos with captions and likes; couples customize the site (photos, theme, typography), print QR cards and download everything; an operator console provisions weddings and tracks payments. Media stays encrypted at rest, with off-site backups. Hosts: [usebemcasado.com.br](https://usebemcasado.com.br) (lab host `bemcasado.lab.mateuseap.com`); code in the private [bemcasado](https://github.com/originlabsbr/bemcasado) repo |
| 💍 **Bem-casado staging** | What is in `develop`, a few minutes after each merge, at [staging.usebemcasado.com.br](https://staging.usebemcasado.com.br) and [bemcasado.lab.mateuseap.com](https://bemcasado.lab.mateuseap.com): its own volume and keys, the sandbox of the payments, never a real wedding, out of the search engines |
| 🕵 **Testemunha** | Static interactive site from the media-interaction repository ([testemunha.lab.mateuseap.com](https://testemunha.lab.mateuseap.com)) |
| ☕ **Compilers showcase** | CIN0150 Compiladores (CIn-UFPE, 2026.2) material built on Halora: the Featherweight Java seminar, the three R-Python class phases (parser, type checker, interpreter and TAC) and the R-Python technical documentation and presentation script rendered from the repository ([compilers.lab.mateuseap.com](https://compilers.lab.mateuseap.com)) |
| 🏗 **[HomeLab Landing](https://github.com/mateuseap/homelab-landing)** | This platform's public showcase at [homelab.mateuseap.com](https://homelab.mateuseap.com), redesigned and served by the cluster itself |

Removed over time: Forja-Mundo was deleted, Faz Aí was renamed Bichos, and the Featherweight Java presentation (`fj.lab.mateuseap.com`) moved into the Compilers showcase. The host-level WireGuard hub went away on 2026-12-23, unused ([ADR-007](docs/adr/007-host-wireguard-hub.md)).

<!-- made-by-core -->
### Created from Core

| App | Purpose |
|-----|---------|
| **Halden, the page** | The page that presents Halden, with the list of who wants to know when it opens ([gethalden.lab.mateuseap.com](https://gethalden.lab.mateuseap.com)) |

<!-- /made-by-core -->

### Streaming server

Personal movie and series library for the browser, the phone and the TV. It runs beside the cluster, in Docker Compose on the same host, because it needs its own network and storage rules. Traefik and cert-manager serve it from [`apps/media`](apps/media/), behind Google sign-in.

| App | Purpose |
|-----|---------|
| 🎬 **[Jellyfin](https://jellyfin.org)** | The player: streams the library and connects new devices with Quick Connect ([jellyfin.lab.mateuseap.com](https://jellyfin.lab.mateuseap.com)) |
| 🍿 **[Seerr](https://github.com/seerr-team/seerr)** | Where movies and series are requested ([seerr.lab.mateuseap.com](https://seerr.lab.mateuseap.com)) |
| 🎞 **[Radarr](https://radarr.video)** | Manages the movies ([radarr.lab.mateuseap.com](https://radarr.lab.mateuseap.com)) |
| 📺 **[Sonarr](https://sonarr.tv)** | Manages the series ([sonarr.lab.mateuseap.com](https://sonarr.lab.mateuseap.com)) |
| 🔎 **[Prowlarr](https://prowlarr.com)** | One place for the search sources, in sync with Radarr and Sonarr ([prowlarr.lab.mateuseap.com](https://prowlarr.lab.mateuseap.com)) |
| 💬 **[Bazarr](https://www.bazarr.media)** | Finds the subtitles made for the exact version of each file, and lines them up with the sound ([bazarr.lab.mateuseap.com](https://bazarr.lab.mateuseap.com)) |

Code and guide live in the private [media-stack](https://github.com/mateuseap/media-stack) repo.

### Platform

The platform layer is ten more ArgoCD Applications, and the routes of the streaming server are one more, for 31 in total:

| Service | Purpose |
|---------|---------|
| 🛰 **ArgoCD** | GitOps engine and live app dashboard ([argo.lab.mateuseap.com](https://argo.lab.mateuseap.com)) |
| 📈 **Grafana + Prometheus** | kube-prometheus-stack, seven dashboards about the homelab and one page per app ([grafana.lab.mateuseap.com](https://grafana.lab.mateuseap.com)) |
| 📜 **Loki + Alloy** | Container logs from the Capo Aberto, monitoring, logging and ArgoCD namespaces, 72 hours of retention |
| 🔐 **cert-manager** | Automatic Let's Encrypt TLS for every cluster host |
| 🔑 **Google sign-in** | oauth2-proxy in front of my personal tools: ArgoCD, Grafana, 9Router, Core and the streaming server open with a Google account and no password ([ADR-008](docs/adr/008-google-sign-in.md)). I choose in Core which apps each person may open ([ADR-009](docs/adr/009-access-per-person.md)) |
| 🎛 **Operations** | `ops` keeps the schedule and the history, and `homelab-agent`, a service of the system, does the work from a closed list ([operations](docs/operations/operations.md)) |
| ⬆️ **Updates** | Every third-party app is pinned to an exact version. New ones arrive as one-line pull requests, tested against my settings, only when they are not less safe than what runs, and undo themselves if they break something ([ADR-010](docs/adr/010-updates-by-pull-request.md)) |
| 🗝 **sealed-secrets** | Encrypted secrets, safe in public git |
| 💾 **Nightly backups** | `pg_dump` at 03:00 UTC to Cloudflare R2 for the chesskernel, capoaberto and capoaberto_staging databases, 14-day rotation. A copy of the cluster and of the small volumes goes along every day, and once a week the newest backups are restored into a temporary database and counted |

The host is hardened by `bootstrap/install.sh`: 2 GB swap, fail2ban, key-only SSH, a firewalled node-exporter port, and raised inotify limits. The [runbook](docs/RUNBOOK.md) also records the journald recovery steps.

## Architecture at a glance

**The server.** One k3s node runs the platform and twenty-seven apps, each one an ArgoCD Application defined in this repo. The streaming server and the game server of Mythria run beside it, in Docker Compose, and share the same entrance.

```mermaid
flowchart LR
    gh["GitHub<br/>mateuseap/homelab"]
    users(("browsers"))

    subgraph node["k3s node"]
        argo["ArgoCD<br/>syncs this repo"]
        traefik["Traefik<br/>TLS, host routing"]
        sso["Google sign-in<br/>personal tools"]
        products["<b>Products</b><br/>ChessKernel, PixelHub, Mixtape<br/>Gabarito, Radiola<br/>Recife Entregas, Pega Boi<br/>Capo Aberto, Bem-casado and<br/>Licitação na Mão (production, staging)"]
        tools["<b>Tools</b><br/>Core, 9Router, Sotto, Drop"]
        sites["<b>Sites and course work</b><br/>HomeLab, Origin Labs, Halora, TCC<br/>Compilers, Bichos, Rabisco, Testemunha"]
        platform["<b>Platform</b><br/>cert-manager, sealed-secrets<br/>Prometheus, Grafana, Loki, Alloy"]
        cron["Nightly pg_dump"]
    end

    subgraph media["Streaming server (Docker)"]
        seerr["<b>Seerr</b><br/>requests"]
        prowlarr["<b>Prowlarr</b><br/>search sources"]
        radarr["<b>Radarr</b><br/>movies"]
        sonarr["<b>Sonarr</b><br/>series"]
        bazarr["<b>Bazarr</b><br/>subtitles"]
        jelly["<b>Jellyfin</b><br/>player"]
    end

    r2[("Cloudflare R2<br/>14-day backups")]

    gh -->|poll| argo
    argo --> products & tools & sites & platform
    users -->|HTTPS| traefik
    traefik -.->|checks| sso
    traefik --> products & tools & sites
    traefik --> media
    seerr --> radarr & sonarr
    prowlarr --> radarr & sonarr
    radarr & sonarr --> bazarr
    radarr & sonarr & bazarr --> jelly
    cron --> r2

    click jelly "https://jellyfin.lab.mateuseap.com"
    click seerr "https://seerr.lab.mateuseap.com"
    click radarr "https://radarr.lab.mateuseap.com"
    click sonarr "https://sonarr.lab.mateuseap.com"
    click prowlarr "https://prowlarr.lab.mateuseap.com"
    click bazarr "https://bazarr.lab.mateuseap.com"
```

**The deploy loop.** Merging to `main` is the only deploy action. App code and platform config both flow through git.

```mermaid
flowchart LR
    dev(["push to main"])
    subgraph app["first-party app repos<br/>ChessKernel, PixelHub, Mixtape, Radiola,<br/>Recife Entregas, Pega Boi, Sotto, Drop"]
        ci["GitHub Actions<br/>build image"]
    end
    ghcr[("GHCR")]
    subgraph hl["homelab repo"]
        manifest["Application + manifests"]
    end
    argo["ArgoCD"]
    k8s["k3s cluster"]

    dev --> ci
    ci -->|push :latest and :sha| ghcr
    dev --> manifest
    manifest -->|detected| argo
    argo -->|sync: apply, prune, self-heal| k8s
    ghcr -.->|pulled on rollout| k8s
```

**The request path.** A browser reaches an app through one wildcard DNS record, TLS terminating at Traefik.

```mermaid
flowchart LR
    user(("browser"))
    dns["*.lab wildcard DNS"]
    traefik["Traefik ingress<br/>reads the Host header"]
    svc["Service"]
    pod["Pod"]

    user -->|"https://app.lab.mateuseap.com"| dns
    dns -->|resolves to the node| traefik
    traefik -->|"TLS via cert-manager, route by hostname"| svc
    svc --> pod
```

## Quick Start

```bash
git clone https://github.com/mateuseap/homelab && cd homelab
sudo bash bootstrap/install.sh
```

Point `*.lab.yourdomain.com` at the machine, seal your secrets, restore the latest backup. Full steps in the [runbook](docs/RUNBOOK.md).

> Adding a project: a form in Core, or by hand one folder in `apps/`, one Application manifest in `argocd/` and a push. No SSH, no DNS changes.

## Stack

| Layer | Technology |
|-------|-----------|
| Kubernetes | k3s (single node, Traefik, local-path storage) |
| GitOps | ArgoCD v3.6.7 (app-of-apps, sync waves, auto prune + self-heal) |
| TLS | cert-manager v1.22.0 + Let's Encrypt HTTP-01 |
| Monitoring | kube-prometheus-stack 96.9.5 (5-day retention, alertmanager off) |
| Logging | Loki 3.7 (chart 22.6.1) (single binary, 72h retention) + Alloy 1.17.0 |
| Sign-in | oauth2-proxy v7.15.6 + Google OAuth, through Traefik ForwardAuth |
| Secrets | sealed-secrets chart 2.22.0 |
| Backups | CronJob `pg_dump` to Cloudflare R2 (S3-compatible) |
| Registry | GHCR, images built by GitHub Actions in each app repo |

## Repository layout

| Path | What |
|------|------|
| [`bootstrap/`](bootstrap/) | `install.sh`: fresh VPS to full platform, idempotent and upgrade-safe |
| [`argocd/`](argocd/) | One Application manifest per deployed unit (app-of-apps) |
| [`platform/`](platform/) | Cluster plumbing: TLS issuer, namespaces, Google sign-in, dashboards, monitoring and logging values, ArgoCD ingress |
| [`apps/`](apps/) | Per-project manifests. The ones created from Core are a single `app.yaml` |
| [`charts/app`](charts/app/) | The chart behind each `app.yaml`: deployment, routes, certificate, network rules, metrics and database |
| [`agent/`](agent/) | `homelab-agent`: what the server does when Core asks, one task per function |
| [`changes/`](changes/) | What turns a request from Core into commits: addresses, projects, updates and repairs |
| [`updates/`](updates/) | The robot that looks for new versions, and the one that releases and watches them |
| [`tests/`](tests/) | Every manifest drawn and checked, the agent, the requests, access and the firewall |
| [`docs/RUNBOOK.md`](docs/RUNBOOK.md) | Operate, migrate, restore, add projects |
| [`docs/specs/`](docs/specs/) | Design decisions and their rationale |

## Documentation

| Doc | Description |
|-----|------------|
| [Platform Overview](docs/architecture/overview.md) | Whole platform with diagrams: components, GitOps flow, traffic, TLS, backups |
| [Architecture Decisions](docs/adr/) | Numbered ADRs: k3s, app-of-apps, sealed-secrets, cert-manager, DNS, backups |
| [Networking](docs/networking.md) | Wildcard DNS, Traefik SNI routing, hostname map, LiveKit media exception |
| [Security](docs/security/security.md) | Sealed-secrets model, TLS, host hardening, single-node tradeoffs |
| [Adding an App](docs/operations/adding-an-app.md) | Manifests, Application, sealed secret, ingress, ServiceMonitor, upgrades |
| [Runbook](docs/RUNBOOK.md) | Bootstrap, migrate, restore, deploy, troubleshoot |
| [Operations](docs/operations/operations.md) | How Core acts: the routines, the requests, repairs, templates and limits |
| [Dashboards](docs/operations/dashboards.md) | What each Grafana page answers, and how to change one |
| [Control plane](docs/sdd/control-plane/) | Requirements, architecture and decisions of what became Core's operations |
| [Updates](docs/operations/updates.md) | How new versions arrive, what keeps them safe, how to refuse or undo one |
| [VPS cleanup, December 2026](docs/operations/vps-cleanup-2026-12.md) | What was removed from the server and what was checked first |
| [Design Spec](docs/specs/) | Original platform design note and rationale |
| [References](docs/references.md) | Curated study links for every technology in the stack |

Grafana has seven dashboards about the homelab (Homelab, Server, Cluster, Traffic, Storage, Delivery, Logs) and 30 pages of apps, one for each, all drawn by one Python file ([dashboards](docs/operations/dashboards.md)). Requests, failures and speed come from Traefik, so every app has them without a line of code.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR. A merge to `main` deploys: ArgoCD watches the repo and reconciles automatically. Never commit plaintext secrets; seal them.

## Learn more

New to any part of the stack (Kubernetes, k3s, ArgoCD, cert-manager, sealed-secrets, Traefik, Prometheus, Grafana, R2)? The [references](docs/references.md) collect official study links grouped by topic.

## License

MIT, see [LICENSE](LICENSE).
