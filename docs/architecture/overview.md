# Platform Overview

This homelab is one VPS (2 vCPU, 8 GB, 179.197.71.43) running single-node k3s, declared entirely in this git repo. ArgoCD watches the repo and makes the cluster match it. Twenty-seven applications are self-hosted on top: ChessKernel, PixelHub, Mixtape, Radiola, Recife Entregas, Pega Boi, Gabarito, Sotto, 9Router, Core, Halden and its page, Drop, TCC, three products with production and staging (Capo Aberto, Bem-casado and Licitação na Mão), Origin Labs Landing, the Halora design system site, Bichos, Rabisco, Testemunha, the Compilers showcase, and HomeLab Landing. ArgoCD, Traefik, cert-manager, sealed-secrets, Prometheus, Grafana, exporters, data stores, and backup jobs are supporting infrastructure.

For the decisions behind this design, see the [ADRs](../adr/). For the original design note, see [docs/specs](../specs/). For step-by-step operations, see the [runbook](../RUNBOOK.md).

## Cluster components

```mermaid
graph TB
    subgraph Node["k3s node (2 vCPU / 8 GB VPS)"]
        Traefik["Traefik<br/>(bundled ingress, TLS termination)"]

        subgraph argocd["ns: argocd"]
            ArgoCD["ArgoCD<br/>(GitOps engine + UI)"]
        end
        subgraph cm["ns: cert-manager"]
            CertMgr["cert-manager<br/>(Let's Encrypt HTTP-01)"]
        end
        subgraph ks["ns: kube-system"]
            Sealed["sealed-secrets<br/>(controller)"]
        end
        subgraph mon["ns: monitoring"]
            Prom["Prometheus"]
            Graf["Grafana"]
            KSM["kube-state-metrics +<br/>node-exporter"]
        end
        subgraph chess["ns: chesskernel"]
            CClient["client (nginx)"]
            CServer["server (NestJS)"]
            CPG["PostgreSQL"]
            CRedis["Redis"]
            CBackup["backup CronJob"]
        end
        subgraph pixel["ns: pixelhub"]
            PClient["client (nginx)"]
            PServer["server (Colyseus)"]
            LiveKit["LiveKit SFU"]
        end
        subgraph mix["ns: mixtape"]
            MixApp["mixtape (node/express)"]
        end
        subgraph sotto["ns: sotto"]
            SClient["client (nginx)"]
            SServer["server (Node)<br/>English/Portuguese transcription<br/>AI summary via 9Router"]
        end
        subgraph drop["ns: drop"]
            DropApp["drop (node)<br/>sealed files, SQLite"]
        end
        subgraph lic["ns: licitacao-na-mao"]
            LicApp["licitacao-na-mao (node)"]
            LicPG["PostgreSQL"]
        end
        subgraph router["ns: 9router"]
            R9["9router<br/>authenticated AI gateway"]
            R9PVC["PVC"]
        end
    end

    ArgoCD -. reconciles .-> chess
    ArgoCD -. reconciles .-> pixel
    ArgoCD -. reconciles .-> mix
    ArgoCD -. reconciles .-> sotto
    ArgoCD -. reconciles .-> router
    ArgoCD -. reconciles .-> drop
    ArgoCD -. reconciles .-> lic
    ArgoCD -. reconciles .-> mon
    CertMgr -. issues certs .-> Traefik
    Prom -. scrapes .-> CServer
    Prom -. scrapes .-> PServer
    Prom -. scrapes .-> LiveKit
    Prom -. scrapes .-> DropApp
    Prom -. scrapes .-> KSM
    CBackup -. pg_dump .-> R2["Cloudflare R2"]
```

The control plane and the kubelet run inside a single k3s process. Traefik, CoreDNS, and local-path storage ship with k3s. Namespaces carry a human-readable `homelab.mateuseap.com/description` annotation and are protected from pruning (see [Namespaces](#namespaces)). Sotto streams bilingual English/Portuguese transcription through Deepgram and requests AI-generated summaries through 9Router. 9Router is an authenticated AI gateway with PVC-backed OAuth token and API key storage.

### Beside the cluster

The personal streaming server (Jellyfin and Seerr) runs in Docker Compose on the same host, not in k3s, because it needs network and storage rules of its own. Traefik still terminates TLS and routes to it: the hosts, the certificate and the Google sign-in are in `apps/media`, managed by ArgoCD. The containers are not: the private `media-stack` repository manages them.

## GitOps flow and sync waves

`bootstrap/install.sh` installs k3s and ArgoCD, then applies a single object: the `root` app-of-apps. `root` watches `argocd/`, and every Application there is reconciled continuously with automated prune and self-heal. Ordering is expressed with sync waves.

```mermaid
graph LR
    Git["git repo<br/>github.com/mateuseap/homelab"]
    Root["root<br/>(app-of-apps)"]

    Git --> Root

    subgraph w0["wave 0"]
        CM["cert-manager"]
        SS["sealed-secrets"]
    end
    subgraph w1["wave 1"]
        PC["platform-config<br/>(ClusterIssuer, ArgoCD ingress)"]
        MON["monitoring<br/>(kube-prometheus-stack)"]
    end
    subgraph w2["wave 2"]
        CK["chesskernel"]
        PH["pixelhub"]
        MIX["mixtape"]
        RAD["radiola"]
        REC["recife-entregas"]
        PBO["pega-boi"]
        SOT["sotto"]
        R9R["9router"]
        DRP["drop"]
        LIC["licitacao-na-mao"]
    end

    Root --> w0 --> w1 --> w2
```

- **Wave 0**: cert-manager (CRDs) and sealed-secrets (secret decryption). Everything else depends on these.
- **Wave 1**: platform-config (the `letsencrypt-prod` ClusterIssuer and the ArgoCD UI ingress) and monitoring. Both need wave-0 CRDs.
- **Wave 2**: the applications, once the platform is healthy.

Adding a project is a form in [Core](../operations/operations.md#a-project-created-from-core), which writes one `apps/<name>/app.yaml` that the ApplicationSet `apps` finds, or by hand one folder in `apps/` and one Application in `argocd/`, then a push. See [operations/adding-an-app](../operations/adding-an-app.md).

## Traffic path

Cluster hostnames resolve to the node through the `*.lab.mateuseap.com` wildcard record, plus ChessKernel's own domain. Traefik terminates TLS once and routes by `Host` header to the right backend Service. WebSocket (`wss`) rides the same path. The one exception is LiveKit's WebRTC media, which cannot go through Traefik because it is UDP. HomeLab Landing is served by the same path at `homelab.mateuseap.com`, a direct subdomain with its own A record.

```mermaid
flowchart LR
    User["Browser"]

    User -- "HTTPS / WSS :443<br/>Host header" --> Traefik["Traefik<br/>(TLS + host routing)"]

    Traefik -- "chesskernel.com<br/>chesskernel.lab" --> CClient["chesskernel client"]
    Traefik -- "pixelhub.lab" --> PClient["pixelhub client"]
    Traefik -- "mixtape.lab" --> MClient["mixtape"]
    Traefik -- "radiola.lab" --> RClient["radiola"]
    Traefik -- "recife-entregas.lab" --> RECC["recife-entregas"]
    Traefik -- "pegaboi.lab" --> PBOC["pega-boi"]
    Traefik -- "sotto.lab" --> SClient["sotto client"]
    Traefik -- "9router.lab" --> R9C["9router"]
    Traefik -- "drop.lab" --> DROPC["drop"]
    Traefik -- "core.lab/enter/drop (Google)" --> DROPC
    Traefik -- "licitacaonamao.com.br" --> LICC["licitacao-na-mao"]
    Traefik -- "core.lab/enter/licitacao (Google)" --> LICC
    Traefik -- "core.lab" --> COREC["core"]
    Traefik -- "halden.lab (wss)" --> HALD["halden"]
    Traefik -- "halden.lab/meter (signed)" --> HALM["halden-meter"]
    HALM -- "4 questions, read only" --> R9R
    Traefik -- "argo.lab" --> Argo["argocd-server"]
    Traefik -- "grafana.lab" --> Graf["grafana"]
    Traefik -- "livekit.lab (wss signaling)" --> LK["livekit :7880"]
    Traefik -- "homelab" --> Landing["landing"]

    CClient -- "/api, /socket.io" --> CServer["server :3001"]
    PClient -- "/colyseus" --> PServer["server :2567"]
    SClient -- "/api" --> SServer["server :3001"]

    User -- "WebRTC media<br/>7882/udp, 7881/tcp<br/>(bypasses Traefik)" --> LK
```

Each client is an nginx container that serves the static bundle and proxies its API path to the in-cluster server Service (`/api` and `/socket.io` to `server:3001` for ChessKernel; `/colyseus` to `server:2567` for PixelHub). See the [networking doc](../networking.md) for the full host table and the LiveKit hostPort exception.

## TLS issuance

```mermaid
sequenceDiagram
    participant Ing as Ingress (new host)
    participant CM as cert-manager
    participant LE as Let's Encrypt
    participant TR as Traefik

    Ing->>CM: annotation cert-manager.io/cluster-issuer
    CM->>LE: request cert (ACME order)
    LE-->>CM: HTTP-01 challenge token
    CM->>TR: serve token at /.well-known/acme-challenge
    LE->>TR: GET challenge over the live host
    TR-->>LE: token
    LE-->>CM: issue certificate
    CM->>Ing: store cert in TLS Secret
```

The single `letsencrypt-prod` ClusterIssuer solves HTTP-01 through Traefik, so no DNS provider token is needed. Certificates are per host and issue on first request once the host resolves. See [ADR-004](../adr/004-cert-manager-http01-vs-dns01.md).

## Backup flow

```mermaid
flowchart LR
    Cron["CronJob postgres-backup<br/>0 3 * * * (03:00 UTC)"]
    PG["PostgreSQL<br/>(chesskernel, capoaberto,<br/>capoaberto_staging)"]
    R2["Cloudflare R2<br/>(S3-compatible)"]

    Cron -- "pg_dump | gzip" --> Dump["one DATABASE-DATE.sql.gz<br/>per database"]
    PG --> Cron
    Dump -- "aws s3 cp" --> R2
    Cron -- "prune keys older than 14 days" --> R2
```

Credentials come from the sealed `r2-backup-credentials`. Restore is a manual `gunzip | kubectl exec ... psql` documented in the runbook, and the routine `restore` proves the newest backups every week: it restores them into a temporary database and counts what came back. See [ADR-006](../adr/006-nightly-backups-to-cloudflare-r2.md).

## Namespaces

| Namespace | What runs there |
|-----------|-----------------|
| `argocd` | GitOps control plane and UI (`argo.lab.mateuseap.com`) |
| `cert-manager` | TLS automation (Let's Encrypt HTTP-01) |
| `kube-system` | k3s system components and the sealed-secrets controller |
| `monitoring` | Prometheus, Grafana, exporters (`grafana.lab.mateuseap.com`) |
| `chesskernel` | Client, NestJS server, PostgreSQL, Redis, backup CronJob |
| `pixelhub` | Client, Colyseus server, LiveKit SFU |
| `mixtape` | Single node/express service, PVC-backed storage, multiple 3D sound-equipment UIs |
| `radiola` | The page of Radiola: static files in nginx, through `charts/app`; the app itself runs on the computer of who downloads it |
| `recife-entregas` | Recife Entregas: static files in nginx, through `charts/app`; the game and its progress live in the browser of who plays |
| `pega-boi` | Pega Boi: static files in nginx, through `charts/app`; the game and its progress live in the browser of who plays |
| `gabarito` | Static Vite site behind nginx, no backend; student progress lives in the browser |
| `sotto` | Client (nginx) + Node server; writes down meetings with Deepgram, keeps words and sound in SQLite and Opus on a PVC, summarizes through 9Router |
| `drop` | Drop: one Node server that keeps sealed pieces of files in SQLite and on a PVC that is not backed up, and asks `sso` who may create; no key, no way out besides that question |
| `licitacao-na-mao` | Licitação na Mão: one Node server that reads the open tenders of the national portal into its own PostgreSQL, saved every night with the others, and asks `sso` who may have an account; reaches the internet only by https |
| `bemcasado-staging`, `licitacao-na-mao-staging` | What is in `develop` of each product, started by the agent a few minutes after each merge. Data and keys of their own, the sandbox of the payments, no backup, and no way to the production of the same product |
| `core` | Core, the private portal to the homelab: one small Node server that reads availability, load and history from Prometheus, and tells it whether the streaming server answers; no Kubernetes token, no PVC. Its page is also where the homelab is run from, through `ops` |
| `halden` | Halden: delivers its page and carries sealed messages between a browser and the agents of my own computers, which call it from outside; no key, no PVC, no way out. `halden-meter`, beside it: reads from 9Router what is left of each plan and the calls of now, and answers only a signed computer |
| `ops` | Schedule, history and live progress of the routines and requests, for Core and for `homelab-agent` on the host: see [operations](../operations/operations.md). SQLite on a small PVC, reads the cluster without permission for secrets, no way out to the internet |
| `sso` | oauth2-proxy and the service that knows who may open which app |
| `9router` | Authenticated self-hosted AI gateway (Deployment + PVC); holds subscription OAuth tokens and issued API keys on its PVC |

Each application and platform namespace carries a `homelab.mateuseap.com/description` annotation and `argocd.argoproj.io/sync-options: Prune=false`, so removing a namespace declaration never deletes a running namespace and its data (`platform/config/namespaces.yaml`).

## Monitoring model

kube-prometheus-stack (chart 96.9.5) is trimmed for the node: 5-day / 2 GB retention, Alertmanager disabled (Core shows what fires), the chart's dashboards and rules replaced by our own, and nothing collected twice. Traefik gives requests, failures and speed for every app, cert-manager the certificates, ArgoCD what is away from Git. ChessKernel, PixelHub, Capô Aberto and Drop expose `/metrics` on their cluster-internal Service ports, never through public ingress, and `ServiceMonitor`s scrape them every 60 seconds. LiveKit exposes its native endpoint on port 6789, also cluster-internal. Loki keeps the logs of every app for three days.

Grafana has seven dashboards about the homelab and one page per app, all drawn by `platform/dashboards/build.py`: see [dashboards](../operations/dashboards.md).

See [operations/adding-an-app](../operations/adding-an-app.md) for the ServiceMonitor pattern and the monitoring/upgrade notes.
