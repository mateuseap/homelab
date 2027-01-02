# Networking

One node, one IP, many cluster hostnames. This document describes how names reach the node, how the node routes them, how certificates are issued, and the single exception to host-based routing (LiveKit media). Twenty-seven applications are self-hosted through this cluster: ChessKernel, PixelHub, Mixtape, Radiola, Recife Entregas, Pega Boi, Gabarito, Sotto, 9Router, Core, Halden and its page, Drop, TCC, three products with production and staging (Capo Aberto, Bem-casado and Licitação na Mão), Origin Labs Landing, the Halora design system site, Bichos, Rabisco, Testemunha, the Compilers showcase, and HomeLab Landing. Supporting hosts expose infrastructure services such as ArgoCD and Grafana. For the decisions behind this design, see [ADR-005](adr/005-wildcard-dns-traefik-sni-routing.md) and [ADR-004](adr/004-cert-manager-http01-vs-dns01.md).

## Wildcard DNS

A single wildcard A record, `*.lab.mateuseap.com`, points at the node IP. Any subdomain under `lab.mateuseap.com` resolves to the node with no further DNS change, so adding a service never touches DNS. ChessKernel's apex and `www` point at the same node with their own records.

### Creating the DNS records

The platform needs exactly one record to serve any number of `.lab` hosts, plus one apex record (and usually `www`) per custom domain.

| Record | Type | Value | Where to create it |
|--------|------|-------|--------------------|
| `*.lab` | A | node public IP | the `mateuseap.com` DNS provider |
| a custom apex, e.g. `chesskernel.com` | A | node public IP | that domain's DNS provider |
| `www` on the custom domain | A (or CNAME to the apex) | node public IP | same provider |
| `usebemcasado.com.br`, `www`, `*` (wedding subdomains, and `staging`) | A | node public IP | the domain's DNS provider (Hostinger) |
| `licitacaonamao.com.br` (`www` is a CNAME to it), `staging` | A | node public IP | the domain's DNS provider (Hostinger) |

The apex of `mateuseap.com` and its `www` stay outside this cluster, and `homelab.mateuseap.com` is a direct subdomain with its own A record that points at the node; only the `*.lab` label is delegated to the node, so the wildcard never collides with those public sites. Adding a `.lab` service needs no new record because the wildcard already covers it. A custom domain needs its own apex record because a wildcard for one registrable domain does not cover a different one. Keep the TTL low (300s) while setting up, and confirm resolution with `dig +short <host>` before expecting a certificate: cert-manager can only pass HTTP-01 once the host resolves to the node.

## Traefik ingress and SNI host routing

Traefik ships with k3s and is the single ingress controller. Every service declares an `Ingress` with `ingressClassName: traefik` and a `host:` rule. Ports 80 and 443 are shared by all hosts; Traefik terminates TLS, reads the SNI / `Host` header, and routes to the matching backend Service. HTTP, HTTPS, and WebSocket (`wss`) all route this way.

```mermaid
flowchart LR
    DNS["*.lab.mateuseap.com<br/>chesskernel.com"] --> Node["node :80 / :443"]
    Node --> Traefik["Traefik<br/>TLS termination + host routing"]
    Traefik -->|chesskernel.com, chesskernel.lab| CK["chesskernel client"]
    Traefik -->|pixelhub.lab| PH["pixelhub client"]
    Traefik -->|mixtape.lab| MIX["mixtape"]
    Traefik -->|radiola.lab| RAD["radiola"]
    Traefik -->|recifeentregas.lab| REC["recife-entregas"]
    Traefik -->|pegaboi.lab| PBO["pega-boi"]
    Traefik -->|sotto.lab| SOT["sotto"]
    Traefik -->|tcc.lab| TCC["tcc site"]
    Traefik -->|9router.lab| R9R["9router"]
    Traefik -->|core.lab| CORE["core"]
    Traefik -->|halden.lab| HAL["halden"]
    Traefik -->|gethalden.lab| HALP["halden-landing"]
    Traefik -->|drop.lab| DRP["drop"]
    Traefik -->|core.lab/enter/drop| DRP
    Traefik -->|licitacaonamao.com.br, core.lab/enter/licitacao| LIC["licitacao-na-mao"]
    Traefik -->|staging.licitacaonamao.com.br, licitacaonamao.lab| LICS["licitacao-na-mao-staging"]
    Traefik -->|usebemcasado.com.br| BEM["bemcasado"]
    Traefik -->|staging.usebemcasado.com.br, bemcasado.lab| BEMS["bemcasado-staging"]
    Traefik -->|argo.lab| ARG["argocd-server"]
    Traefik -->|grafana.lab| GRAF["grafana"]
    Traefik -->|jellyfin.lab, seerr.lab| MED["streaming server<br/>(Docker Compose on the host)"]
    Traefik -->|livekit.lab| LK["livekit :7880 (wss)"]
```

## 9Router streaming route

`9router.lab.mateuseap.com` is a direct public DNS A record to the VPS. No Cloudflare proxy, Cloudflare Tunnel, Nginx, or VPN hop is present. Traefik terminates TLS and sends requests to `router.9router.svc:80`, which targets the 9Router pod on port 20128. A service-scoped `ServersTransport` preserves long inference streams without changing timeout policy for unrelated applications.

## Link previews

When an address is pasted in a chat, a crawler opens it to draw a preview. Apps with their own repository carry the tags and the picture in their HTML. The ones behind the login, or that are not ours, would only show the login: `apps/landing/previews.yaml` sends those crawlers, by `User-Agent` and only for `GET`, to the landing, which answers with a title, a sentence and a picture for each host. It is above every rule of the login on purpose: nothing of the app is behind it, so a faked `User-Agent` only gets that card.

## Hostname map

| Host | Backend | Notes |
|------|---------|-------|
| `chesskernel.com` | ChessKernel client | Production domain; own Ingress + cert (`chesskernel-own-tls`) |
| `www.chesskernel.com` | ChessKernel client | Shares the production Ingress |
| `chesskernel.lab.mateuseap.com` | ChessKernel client | Separate Ingress + cert (`chesskernel-lab-tls`) |
| `pixelhub.lab.mateuseap.com` | PixelHub client | `pixelhub-tls` |
| `argo.lab.mateuseap.com` | ArgoCD server | TLS at Traefik; ArgoCD runs insecure internally; behind Google sign-in |
| `grafana.lab.mateuseap.com` | Grafana | Ingress defined in the monitoring chart values; behind Google sign-in |
| `livekit.lab.mateuseap.com` | LiveKit signaling | `wss` signaling only; media bypasses Traefik (see below) |
| `core.lab.mateuseap.com` | Core, the private portal to the homelab | `core-tls`; behind Google sign-in, only its login page is open |
| `halden.lab.mateuseap.com` | Halden, the page and the relay to my own computers | `halden-tls`; behind Google sign-in; `/machine` and `/meter` are open, and ask for the signature of a known computer; everything over WebSockets, except the usage of 9Router |
| `gethalden.lab.mateuseap.com` | The page that presents Halden, and its waiting list | From [`charts/app`](../charts/app/); open to everybody |
| `drop.lab.mateuseap.com` | Drop, temporary file sharing | `drop-tls`; open, because who receives has no account; who creates signs in with Google at `core.lab.mateuseap.com/enter/drop`, a path on the host that Google already knows |
| `licitacaonamao.com.br` (`www` goes to it) | Licitação na Mão, radar of public tenders | one for each: `licitacaonamao-com-br-tls`, `www-licitacaonamao-com-br-tls`; the page and its demo are open; accounts sign in with Google at `core.lab.mateuseap.com/enter/licitacao`, like Drop |
| `mixtape.lab.mateuseap.com` | Mixtape service | `mixtape-tls` |
| `radiola.lab.mateuseap.com` | The page of Radiola, a desktop app | made by `charts/app` |
| `recifeentregas.lab.mateuseap.com` | Recife Entregas, a game in the browser | made by `charts/app`. `recife-entregas.lab.mateuseap.com`, the address of before, only hands the saved game over and sends people here |
| `pegaboi.lab.mateuseap.com` | Pega Boi, a game in the browser | made by `charts/app` |
| `sotto.lab.mateuseap.com` | Sotto client and API | `sotto-tls`; app-level bcrypt login; meetings written down while they happen, over a WebSocket |
| `tcc.lab.mateuseap.com` | TCC site (thesis PDF, slides, notebooks) | `tcc-tls`; app-level bcrypt login, same model as Sotto; `noindex` headers |
| `capoaberto.com.br`, `www.capoaberto.com.br` | Capo Aberto web and API | Own A records for the `.com.br` hosts; `/api` stripped by a Traefik Middleware |
| `staging.capoaberto.com.br`, `capoaberto.lab.mateuseap.com` | Capo Aberto staging | Separate Ingress per host; `noindex` header Middleware |
| `staging.usebemcasado.com.br`, `bemcasado.lab.mateuseap.com` | Bem-casado staging | Same as above |
| `staging.licitacaonamao.com.br`, `licitacaonamao.lab.mateuseap.com` | Licitação na Mão staging | Same as above; the owner signs in with Google at `core.lab.mateuseap.com/enter/licitacao-staging` |
| `originlabs.lab.mateuseap.com` | Origin Labs landing | `originlabs-landing-tls` |
| `designsystem.lab.mateuseap.com` | Halora design system docs and CDN | `halora-site-tls`; `/cdn/halora@<version>/` paths are immutable and CORS-open |
| `jellyfin.lab.mateuseap.com` | Jellyfin, streaming server | Runs in Docker Compose on the host, outside the cluster; TLS and routing at Traefik (`apps/media`); its page has a Google button, TV and phone apps use Quick Connect |
| `seerr.lab.mateuseap.com` | Seerr, movie and series requests | Same as above, behind Google sign-in |
| `radarr`, `sonarr`, `prowlarr`, `bazarr` under `.lab.mateuseap.com` | Library and subtitle managers of the streaming server | Same as above, behind Google sign-in |
| `9router.lab.mateuseap.com` | Authenticated 9Router AI gateway | `9router-tls`; the panel is behind Google sign-in; `/v1` stays open to clients and requires an API key; OAuth tokens and issued API keys stored on its PVC |

### Why ChessKernel has two Ingress objects

Traefik drops an Ingress's entire TLS configuration if any referenced certificate Secret is missing. Before the `*.lab.mateuseap.com` wildcard existed, the lab host could not pass HTTP-01, so its certificate could not issue. Splitting the production domain and the lab host into two separate Ingress objects means a pending lab certificate never takes down TLS for `chesskernel.com`. This is the general pattern to follow whenever one host resolves and another does not yet.

## Adding a custom domain to an app

To serve an app on its own domain, the way ChessKernel runs on `chesskernel.com`:

1. **DNS.** Create an apex `A` record for the domain pointing at the node IP, and usually a `www` record too (see the records table above). Confirm both resolve with `dig +short yourdomain.com` and `dig +short www.yourdomain.com`.
2. **Ingress.** Add the hostnames to the app. If the app also serves a host that might not resolve yet, put the custom domain in its own `Ingress` so a pending certificate on the other host cannot drop its TLS (the two-Ingress pattern above). Otherwise add the host rules and a matching `tls:` entry to the existing Ingress:

   ```yaml
   spec:
     rules:
       - host: yourdomain.com
         http: &routes
           paths:
             - path: /
               pathType: Prefix
               backend:
                 service:
                   name: client
                   port: { number: 80 }
       - host: www.yourdomain.com
         http: *routes
     tls:
       - hosts: [yourdomain.com, www.yourdomain.com]
         secretName: <app>-own-tls
   ```

3. **App config.** Update any origin or CORS setting to the new domain. ChessKernel sets `CLIENT_ORIGIN: https://chesskernel.com` in `apps/chesskernel/server.yaml`.
4. **Push.** ArgoCD applies it and cert-manager issues the certificate over HTTP-01 as soon as the domain resolves. Watch it: `kubectl -n <app> get certificate`. The host is live once the certificate is `Ready`.

No node access is needed. It is all git plus the DNS records.

## cert-manager

A single `ClusterIssuer`, `letsencrypt-prod`, solves ACME HTTP-01 through Traefik (`platform/config/cluster-issuer.yaml`). Each Ingress requests a certificate with the `cert-manager.io/cluster-issuer: letsencrypt-prod` annotation and a `tls:` block naming the Secret to store it in. Certificates are per host and issue on first request once the host resolves; the wildcard record covers resolution, not certificates. No DNS provider token is used. See [ADR-004](adr/004-cert-manager-http01-vs-dns01.md).

## The LiveKit media exception

Traefik proxies HTTP, HTTPS, and WebSocket by host, but it cannot proxy arbitrary UDP. LiveKit's WebRTC media therefore does not go through the ingress. Only the signaling channel (`wss` on `livekit.lab.mateuseap.com`, port 7880) uses Traefik; media uses node `hostPort`s directly (`apps/pixelhub/livekit.yaml`):

| Port | Protocol | Purpose | Path |
|------|----------|---------|------|
| 7880 | TCP (wss) | Signaling | Through Traefik ingress (`livekit.lab.mateuseap.com`) |
| 7882 | UDP | WebRTC media (single mux port) | `hostPort` directly on the node |
| 7881 | TCP | WebRTC media TCP fallback | `hostPort` directly on the node |
| 6789 | TCP | Prometheus metrics | Cluster-internal only, scraped by ServiceMonitor |

Because the LiveKit pod binds host ports, only one replica can run, so its Deployment uses `strategy: Recreate` and `enableServiceLinks: false` (the injected `LIVEKIT_PORT` service-link env would otherwise crash the server). `use_external_ip: true` makes LiveKit advertise the node's public IP for media.

A new or migrated node must allow `7882/udp` and `7881/tcp` in any provider-level firewall, alongside 80 and 443. See the [security doc](security/security.md) for the recommended firewall posture.
