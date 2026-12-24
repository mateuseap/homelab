<div align="center">

# 🏗 HomeLab

**One VPS, declared in git. Everything else is a `git push`.**  
GitOps · k3s · ArgoCD · Reproducible in ~30 minutes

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
- **Public-safe.** Secrets are sealed with the cluster key, so the repo can stay open.

## What runs on it

Seventeen applications are self-hosted on the 2 vCPU / 8 GB VPS, one folder each under [`apps/`](apps/) and one Application each under [`argocd/`](argocd/). Capo Aberto counts production and staging as two.

| App | Purpose |
|-----|---------|
| ♟ **[ChessKernel](https://github.com/mateuseap/chesskernel)** | Chess platform at [chesskernel.com](https://chesskernel.com), with Postgres and Redis |
| 👾 **[PixelHub](https://github.com/mateuseap/pixelhub)** | Gather-style 2D world with proximity chat and voice through LiveKit (`pixelhub.lab.mateuseap.com`) |
| 🎵 **[Mixtape](https://github.com/mateuseap/mixtape)** | Open library of interactive 3D sound equipment (MP3 player, CD player) |
| ✅ **[Gabarito](https://github.com/mateuseap/gabarito)** | Practice exams in the real test format, starting with the ETE-PE 2027 selection |
| 🎙 **Sotto** | Bilingual English/Portuguese live transcription with AI-generated summaries through 9Router (`sotto.lab.mateuseap.com`) |
| 🎓 **TCC** | Private site for my undergraduate thesis behind an app-level login (`tcc.lab.mateuseap.com`) |
| 🧭 **9Router** | Self-hosted AI gateway providing authenticated rate-limit fallback for Claude Code (`9router.lab.mateuseap.com`) |
| 🎪 **Capo Aberto** | Production web app and API at [capoaberto.com.br](https://capoaberto.com.br) |
| 🎪 **Capo Aberto staging** | Separate staging environment at `staging.capoaberto.com.br` |
| 🏢 **Origin Labs Landing** | Company landing page (`originlabs.lab.mateuseap.com`) |
| 🎨 **[Halora](https://github.com/originlabsbr/halora)** | The Origin Labs design system: documentation and versioned CDN at [designsystem.lab.mateuseap.com](https://designsystem.lab.mateuseap.com). The portfolio, the blog, Gabarito, the Compilers showcase, and the Origin Labs and HomeLab landings are built on it |
| 🐞 **Bichos** | Interactive presentation with a battle screen and a 6-minute tournament (`bichos.lab.mateuseap.com`) |
| ✏️ **Rabisco** | Drawing game for friends or the classroom, with phone-only rooms, round results and sounds, judged by a doodle classifier that runs on each phone (`rabisco.lab.mateuseap.com`) |
| 💍 **Bem-casado** | Private photo and video wall per wedding, sold as one-time Pix plans: guests join only through revocable QR invites (optional venue lock), post photos and videos with captions and likes; couples customize the site (photos, theme, typography), print QR cards and download everything; an operator console provisions weddings and tracks payments. Media stays encrypted at rest, with off-site backups. Hosts: `usebemcasado.com.br` (lab host `bemcasado.lab.mateuseap.com`); code in the private [bemcasado](https://github.com/mateuseap/bemcasado) repo |
| 🕵 **Testemunha** | Static interactive site from the media-interaction repository (`testemunha.lab.mateuseap.com`) |
| ☕ **Compilers showcase** | CIN0150 Compiladores (CIn-UFPE, 2026.2) material built on Halora: the Featherweight Java seminar, the three R-Python class phases (parser, type checker, interpreter and TAC) and the R-Python technical documentation and presentation script rendered from the repository (`compilers.lab.mateuseap.com`) |
| 🏗 **[HomeLab Landing](https://github.com/mateuseap/homelab-landing)** | This platform's public showcase at [homelab.mateuseap.com](https://homelab.mateuseap.com), redesigned and served by the cluster itself |

Removed over time: Forja-Mundo was deleted, Faz Aí was renamed Bichos, and the Featherweight Java presentation (`fj.lab.mateuseap.com`) moved into the Compilers showcase. The host-level WireGuard hub went away on 2026-12-23, unused ([ADR-007](docs/adr/007-host-wireguard-hub.md)).

The platform layer is seven more ArgoCD Applications, and the routes of the streaming server below are one more, for 25 in total:

| Service | Purpose |
|---------|---------|
| 🛰 **ArgoCD** | GitOps engine and live app dashboard (`argo.lab.mateuseap.com`) |
| 📈 **Grafana + Prometheus** | kube-prometheus-stack with three dashboards: Homelab Overview and two for Capo Aberto (`grafana.lab.mateuseap.com`) |
| 📜 **Loki + Alloy** | Container logs from the Capo Aberto, monitoring, logging and ArgoCD namespaces, 72 hours of retention |
| 🔐 **cert-manager** | Automatic Let's Encrypt TLS for every cluster host |
| 🔑 **Google sign-in** | oauth2-proxy in front of my personal tools: ArgoCD, Grafana, 9Router and the streaming server open with one Google account and no password ([ADR-008](docs/adr/008-google-sign-in.md)) |
| 🗝 **sealed-secrets** | Encrypted secrets, safe in public git |
| 💾 **Nightly backups** | `pg_dump` at 03:00 UTC to Cloudflare R2 for the chesskernel, capoaberto and capoaberto_staging databases, 14-day rotation |

One service runs beside the cluster, in Docker Compose on the same host, because it needs its own network and storage rules:

| Service | Purpose |
|---------|---------|
| 🎬 **Streaming server** | Personal movie and series library: Jellyfin plays it in the browser, on the phone and on the TV (`jellyfin.lab.mateuseap.com`), and Seerr takes the requests (`seerr.lab.mateuseap.com`). Traefik and cert-manager serve them from [`apps/media`](apps/media/), behind Google sign-in. Code and guide live in the private [media-stack](https://github.com/mateuseap/media-stack) repo |

The host is hardened by `bootstrap/install.sh`: 2 GB swap, fail2ban, key-only SSH, a firewalled node-exporter port, and raised inotify limits. The [runbook](docs/RUNBOOK.md) also records the journald recovery steps.

## Architecture at a glance

**The cluster.** One k3s node runs the whole platform. Everything above the base layer is an ArgoCD Application defined in this repo.

```mermaid
flowchart TB
    gh["GitHub: mateuseap/homelab<br/>(source of truth)"]
    subgraph node["k3s node (2 vCPU / 8 GB VPS)"]
        argo["ArgoCD<br/>watches the repo, applies manifests"]
        traefik["Traefik ingress<br/>TLS termination, host routing"]
        cm["cert-manager<br/>Let's Encrypt certificates"]
        seal["sealed-secrets<br/>decrypts SealedSecrets in-cluster"]
        chess["ChessKernel<br/>client, server, postgres, redis"]
        pixel["PixelHub<br/>client, server, LiveKit"]
        mix["Mixtape<br/>server, storage"]
        sotto["Sotto<br/>English/Portuguese transcription, AI summary"]
        router["9Router<br/>authenticated AI gateway, storage"]
        mon["Prometheus + Grafana<br/>curated Homelab Overview dashboard"]
        cron["CronJob<br/>nightly pg_dump"]
    end
    media["Streaming server<br/>Jellyfin and Seerr, Docker Compose on the host"]
    r2[("Cloudflare R2<br/>backups, 14-day rotation")]
    ghcr[("GHCR<br/>container images")]
    users(("browsers"))

    gh -->|poll| argo
    argo --> chess
    argo --> pixel
    argo --> mix
    argo --> sotto
    argo --> router
    argo --> mon
    argo --> seal
    argo --> cm
    cm --> traefik
    users -->|HTTPS| traefik
    traefik --> chess
    traefik --> pixel
    traefik --> mix
    traefik --> sotto
    traefik --> router
    traefik --> argo
    traefik --> mon
    traefik --> media
    ghcr -.->|image pulls| chess
    ghcr -.->|image pulls| pixel
    ghcr -.->|image pulls| mix
    ghcr -.->|image pulls| sotto
    cron --> r2
    seal -.-> chess
    seal -.-> sotto
    seal -.-> router
```

**The deploy loop.** Merging to `main` is the only deploy action. App code and platform config both flow through git.

```mermaid
flowchart LR
    dev(["push to main"])
    subgraph app["first-party app repos<br/>ChessKernel, PixelHub, Mixtape, Sotto"]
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

> Adding a project: one folder in `apps/`, one Application manifest in `argocd/`, push. No SSH, no DNS changes.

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
| [`apps/`](apps/) | Per-project manifests |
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
| [VPS cleanup, December 2026](docs/operations/vps-cleanup-2026-12.md) | What was removed from the server and what was checked first |
| [Design Spec](docs/specs/) | Original platform design note and rationale |
| [References](docs/references.md) | Curated study links for every technology in the stack |

Monitoring ships three dashboards. The curated **Homelab Overview** has six sections (VPS, Kubernetes, ChessKernel, PixelHub, Sotto, 9Router). ChessKernel and PixelHub expose cluster-internal application `/metrics` through ServiceMonitors, LiveKit exposes its cluster-internal native metrics endpoint, and Kubernetes metrics provide resource and health panels for Sotto and 9Router.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR. A merge to `main` deploys: ArgoCD watches the repo and reconciles automatically. Never commit plaintext secrets; seal them.

## Learn more

New to any part of the stack (Kubernetes, k3s, ArgoCD, cert-manager, sealed-secrets, Traefik, Prometheus, Grafana, R2)? The [references](docs/references.md) collect official study links grouped by topic.

## License

MIT, see [LICENSE](LICENSE).
