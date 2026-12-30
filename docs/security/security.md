# Security

This is a single-node homelab on a public VPS (2 vCPU / 8 GB, 179.197.71.43) with a public git repo. The security model follows from those two facts: secrets must be safe to commit, traffic must be encrypted end to end at the edge, and internal surfaces must not be exposed publicly. This document describes the model, the host hardening already applied, and the honest tradeoffs of running on one node.

## Secrets: the sealed-secrets model

All secrets live in git as `SealedSecret` custom resources, encrypted so the public repo is safe. See [ADR-003](../adr/003-sealed-secrets-for-public-repo.md) for why.

### The key

The sealed-secrets controller (`sealed-secrets-controller` in `kube-system`) holds an asymmetric key pair. The public half encrypts (used by `kubeseal` on your laptop), the private half decrypts (only in-cluster). A `SealedSecret` can only be decrypted by the controller that holds the matching private key, so committing it exposes nothing.

### Sealing a secret

```bash
cp docs/examples/<app>-secrets.example.yaml /tmp/secrets.yaml
# edit /tmp/secrets.yaml with real values
kubeseal --controller-namespace kube-system --format yaml \
  < /tmp/secrets.yaml > apps/<app>/sealed-secrets.yaml
shred -u /tmp/secrets.yaml
```

Plaintext secrets must never be committed. Only the sealed output goes into git; the plaintext is shredded immediately.

### Key backup

Sealed secrets are bound to the controller's key. A rebuilt cluster generates a new key and cannot decrypt the existing sealed secrets unless the old key is restored. Back the key up out of band and store it in a password manager, never in git:

```bash
kubectl -n kube-system get secret \
  -l sealedsecrets.bitnami.com/sealed-secrets-key \
  -o yaml > sealing-key-backup.yaml   # store OUTSIDE git
```

The sealing key was copied off the VPS and shredded on the host after the off-box backup was made.

### Rotation

To rotate the sealing key, let the controller generate a new key (it does so on a schedule, or force it), then re-seal every secret with the new public key and commit the results. To rotate an individual application secret, change its value in the plaintext template, re-seal, and commit. The old sealed value stops being valid once the new one is applied.

## TLS everywhere

Every public host is served over HTTPS with a Let's Encrypt certificate issued and renewed automatically by cert-manager over HTTP-01 (see [ADR-004](../adr/004-cert-manager-http01-vs-dns01.md)). TLS terminates once at Traefik; backends run plain HTTP inside the cluster, which is safe because the only inbound path is through the ingress. WebSocket and `wss` ride the same TLS path. Port 80 exists only for the ACME challenge and the HTTP-to-HTTPS redirect.

## Public vs cluster-internal surfaces

Only what has an `Ingress` with a `host:` rule is reachable from the internet. Everything else is cluster-internal and reachable only from inside the pod network.

- **Application `/metrics`** are served on the servers' cluster-internal Service ports and scraped by Prometheus through `ServiceMonitor`s. They are deliberately excluded from the public ingress: the client nginx proxies only the API paths (`/api`, `/socket.io`, `/colyseus`), never `/metrics`. LiveKit's Prometheus endpoint (6789) is cluster-internal the same way.
- **Databases and caches** (PostgreSQL, Redis) have `ClusterIP` Services with no Ingress and are never public.
- **LiveKit media ports** (7882/udp, 7881/tcp) are the documented exception that must be reachable from clients because WebRTC media cannot traverse Traefik (see the [networking doc](../networking.md)). Signaling still goes through the TLS ingress.

## Google sign-in on the personal tools

ArgoCD, Grafana, the 9Router panel, Core and the streaming server open with a Google account: mine for all of them, and other people's only for the apps I choose. See [ADR-008](../adr/008-google-sign-in.md) and [ADR-009](../adr/009-access-per-person.md).

- **The gate** is oauth2-proxy (`platform/sso`), asked by Traefik ForwardAuth before any request reaches the app. Without a session the app never sees the request, except for its login page and the static files that page needs.
- **Then the access service** (`platform/sso/access.py`) says whether that address may open that host, on every request. The owner is in the `sso-emails` ConfigMap. The other addresses are edited in Core and live on a volume, not in this public repository. Unknown host, unknown address, unreadable list or service down: closed.
- **The address cannot be forged:** Traefik overwrites the header that carries it with the gate's answer, and a NetworkPolicy lets only Traefik and the streaming server's login service talk to the access service. The list has a port of its own, open only to Traefik. Google accounts with an unverified address are refused.
- **Only the owner changes the list**, and only from Core's own page (the request's origin is checked). Core's pod has no part in it.
- **The cookie** is `__Host-`, `Secure`, `HttpOnly` and valid for one host only. A second gate, with its own cookie key, serves the `media` namespace, so a cookie from one never opens the other.
- **Behind the gate the apps still check the user**: ArgoCD and Grafana through their own Google login, where the owner is an administrator and anyone else only reads, 9Router and Core through a NetworkPolicy that accepts only Traefik (and, for 9Router, the pod that starts its Google sign-in; for Core, Prometheus).
- **HTTPS only:** the gated hosts redirect plain HTTP, because the session cookie never travels over it. Sotto and TCC redirect too, because their login sends a password, and Drop because of its session.
- **Open on purpose:** `/v1` and `/api/health` of 9Router. API clients cannot follow a Google redirect; `/v1` requires an API key.
- **No password login:** ArgoCD's `admin` user is disabled, Grafana and 9Router accept only Google, and Traefik refuses the password endpoints of the streaming server.
- **If Google is down:** `kubectl` over SSH still works, and `kubectl port-forward` reaches every tool without the gate.

Sotto and TCC are shared with other people and keep their own login.

## Sotto: app-level login

- **One password, checked by the app** against the bcrypt hash `LOGIN_PASSWORD_HASH`, sealed in `apps/sotto/`. On success it creates a session with a random name, kept in the database only as a hash, in a cookie that is `HttpOnly`, `Secure` and `SameSite=Strict`. Too many wrong tries close the door for some minutes.
- **Changing the password ends every session**, because each one is tied to the hash that opened it.
- **Whoever has the password sees the same library.** There are no accounts yet. A conversation off the record leaves nothing on the server.
- **What it keeps is private:** the volume is read only by the pod, the nightly copy goes to the private bucket, and the pod runs as user 1000 with no capabilities.
- The rest is in the [Sotto guide](../operations/sotto-guide.md) and in the security page of its repository.

## Halden: who enters my computers

Its agents run on my own computers with every permission given, so this is the most sensitive door here.

- **Google first.** Only the owner's account, as in the other tools. Without it neither the page nor the socket answers.
- **Then a passkey, checked by the computer**, not by the server. A device is added only with a code that the computer shows, valid once and for ten minutes.
- **The server cannot read or write the messages.** The browser and the computer agree on a key that never passes here. The pod has no secret besides the one that pulls its image, no volume and no way out.
- **Files, Git and terminals only below the authorized folders**, a list kept on the computer. Links are followed before the check, what is deleted goes to the trash, and every order is in the log of the computer.
- **`/machine` has no Google sign-in**, because a computer cannot use it. Each computer signs with its own key, and only the public halves are in this repository.
- **`/meter` reads the usage of 9Router**, in a pod of its own with the token of the dashboard (sealed). It knows four questions, all of reading, answers only a signed computer, and reaches nothing but 9Router.
- **What stays open:** whoever takes over the whole server could change the page it delivers. `halden lock`, typed in the computer, ends every access at any time.

## Licitação na Mão: a public page with accounts

- **Who may have an account:** the owner and the addresses given `licitacao` in Core. The way in is the one of Drop: Google at `core.lab.mateuseap.com/enter/licitacao`, a port that only Traefik reaches, a question to the access service, and a code that works once, for a minute, in the browser that started. Who leaves the list loses the session in ten minutes, and the calendar at once.
- **What stays open:** the page and its demo, with a limit of questions per address and answers kept for five minutes. The calendar of each company opens with a secret address, because a calendar cannot sign in. Its owner can change it.
- **What it keeps:** e-mail, companies (public data of the register), words, decisions and notes, in a database of its own that enters the nightly backup.
- **What it reaches:** the DNS, its database, the access service, and https on the internet, never the private networks.

## Drop: files that the server cannot read

- **Who may create:** the owner and the addresses given `drop` in Core. They sign in with Google at `core.lab.mateuseap.com/enter/drop`, which leads to a port of Drop that only Traefik reaches, and Drop asks the access service if that address may. It asks again while the session lasts, so removing someone ends it in about ten minutes.
- **Who may download:** anyone with the link and, if there is one, the password. No account.
- **What the server cannot see:** file contents, names, messages and passwords. They are encrypted in the browser, and what opens them never reaches the server. It does see sizes, times, how many downloads and the address of whoever made a share by signing in.
- **What stays open:** `drop.lab` is on the internet without the gate. Whoever gets a link without a password gets the files. Whoever took over the server could change the page it delivers and capture what is typed or chosen from then on.
- **Gone means gone:** the volume has no backup, on purpose. The limits and how to close or empty it are in the [Drop guide](../operations/drop-guide.md).

## Namespace isolation and Prune=false

Each workload lives in its own namespace (`chesskernel`, `pixelhub`, `monitoring`, `cert-manager`, `argocd`), which bounds blast radius and scopes RBAC. Every managed namespace carries `argocd.argoproj.io/sync-options: Prune=false` (`platform/config/namespaces.yaml`), so ArgoCD's automated prune can never delete a live namespace and everything in it, even if its declaration is removed. This is a deliberate guardrail against a destructive one-line change (see [ADR-002](../adr/002-argocd-app-of-apps-sync-waves.md)).

## Host hardening already applied

The following was applied directly on the VPS on 2026-07-23:

- **SSH is key-only.** Password authentication was enabled and the root password had been exposed, so `/etc/ssh/sshd_config.d/00-security-hardening.conf` now sets `PasswordAuthentication no`, `PermitRootLogin prohibit-password`, and `KbdInteractiveAuthentication no`. Key authentication was verified still working and password authentication confirmed disabled. (Was: HIGH. Fixed.)
- **node-exporter (9100) and flannel VXLAN (8472/udp) are blocked from outside the node.** `bootstrap/install-firewall.sh` installs `homelab-firewall.service`, which loads its own nftables table (`inet homelab_host`, input hook priority `-10`) for IPv4 and IPv6 on every boot. Only `lo` (kubelet probes) and `cni0` (Prometheus scrape) may reach them. This replaces the iptables rules from 2026-07-23, which covered IPv4 only and were lost on the 2026-10-23 boot, when `netfilter-persistent` failed to restore them. Port 9100 was public again until 2026-12-23. Check with `sudo bash bootstrap/install-firewall.sh check` plus a probe from another network. (Was: MEDIUM. Fixed.)
- **fail2ban** is installed with an sshd jail (4 retries, 1 hour ban) as defense in depth.

## Pending items

- **Rotate the Cloudflare R2 token.** It transited an external channel during setup. Rotate it in the Cloudflare dashboard and re-seal `r2-backup-credentials`.
- **Rotate the old VPS root password.** It was exposed before SSH went key-only. Even with password login disabled, rotate it.

## Single-node tradeoffs (accepted)

On a single-NIC VPS the node IP equals the public IP, so the kubelet (10250) and the k3s API (6443) are reachable from the internet. Both are authenticated and return `401` without credentials, so this is a low-severity exposure, not an open door. Host-level blocking is risky here because the same interface carries the control plane, so blocking it wrong can lock out the cluster.

The recommended defense in depth is a **provider-level firewall** (the cloud panel), restricting 6443 and 10250 to known admin IPs while leaving 80, 443, and the LiveKit media ports open. This is the one meaningful hardening step left that does not risk the control plane, and it is the honest cost of running Kubernetes on one public node rather than a private control plane. There is no HA, a conscious tradeoff for a 2 vCPU homelab. NetworkPolicies are enforced by the controller that ships with k3s, but only some namespaces declare them.

## TCC site: app-level login

The TCC site (`tcc.lab.mateuseap.com`) follows the Sotto model: a bcrypt hash (`login-password-hash`, cost 12) in `apps/tcc/sealed-secrets.yaml`, an `httpOnly`, `SameSite=Strict`, `Secure` session cookie, a per-IP login rate limit, and no Traefik `BasicAuth`. Only `/login`, its stylesheet, and `/healthz` are reachable without a session; every response carries `X-Robots-Tag: noindex, nofollow`. The container runs non-root with a read-only root filesystem and all capabilities dropped. See [the TCC guide](../operations/tcc-guide.md).
