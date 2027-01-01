# Runbook

Operational procedures. Everything here assumes SSH access to the VPS and
`kubectl` = `k3s kubectl` (alias it: `alias kubectl='k3s kubectl'`).

## Bootstrap a fresh machine (or migrate)

1. **DNS**: point `*.lab.mateuseap.com` (A record, wildcard) at the new VPS IP.
   Also point chesskernel's own domain at it.
2. **Bootstrap**:
   ```bash
   git clone https://github.com/mateuseap/homelab && cd homelab
   sudo bash bootstrap/install.sh
   ```
   The bootstrap also hardens the host automatically and idempotently: 2 GB
   swap, fail2ban, the 9100/8472 host firewall, and SSH key-only auth
   (the last only activates once your public key is in `authorized_keys`, so a
   fresh box is never locked out; add your key and re-run to lock it down).
3. **Secrets** (first boot of a new cluster only, sealed secrets are bound to
   the cluster's key): re-seal and commit, see § Secrets below.
4. **Watch it converge**: `https://argo.lab.mateuseap.com`, all apps green.
   (Sign in with Google. If it is not set up yet, use the initial admin password from the install.sh output.)
5. **Restore data**: § Restore below.

Target: under 30 minutes end to end.

## Secrets (sealed-secrets)

Install the CLI once on your laptop: `brew install kubeseal` /
[releases](https://github.com/bitnami-labs/sealed-secrets/releases).

```bash
cp docs/examples/chesskernel-secrets.example.yaml /tmp/secrets.yaml
# edit /tmp/secrets.yaml with real values
kubeseal --controller-namespace kube-system --format yaml \
  < /tmp/secrets.yaml > apps/chesskernel/sealed-secrets.yaml
git add apps/chesskernel/sealed-secrets.yaml && git commit -m "chore: seal secrets" && git push
shred -u /tmp/secrets.yaml
```

**Back up the sealing key** (lets you reuse sealed secrets on a rebuilt cluster):

```bash
kubectl -n kube-system get secret -l sealedsecrets.bitnami.com/sealed-secrets-key \
  -o yaml > sealing-key-backup.yaml   # store OUTSIDE git (password manager)
```

## Backup retention and the R2 free tier

The nightly CronJob dumps each database into its own folder of the bucket:

| Database | R2 folder | Size cap |
|---|---|---|
| `chesskernel` | `chesskernel/` | 8 GiB |
| `capoaberto` (production) | `capoaberto/` | 256 MiB |
| `capoaberto_staging` | `capoaberto-staging/` | 512 MiB |

It keeps the bucket inside the Cloudflare R2 free tier (10 GB) by three
independent limits per folder, enforced before every upload: a 14-day age
cutoff, a maximum of 14 dumps, and the size cap above. If a new dump would push
its folder past the cap even after pruning the oldest, the upload is skipped and
a warning is logged. Losing one night's backup is preferred over exceeding the
free tier. Dumps are tiny today (kilobytes), so this only matters if the
database grows by orders of magnitude.

Sotto and the projects created from Core are saved by the agent instead, at 00:30: one file a day in the folder of each one, for 14 days ([Sotto guide](operations/sotto-guide.md) has how to restore its own). Drop is left out on purpose: a copy would keep the files it promises to delete ([Drop guide](operations/drop-guide.md)).

## Bem-casado backup

Bem-casado is not part of the nightly CronJob. Its photos are encrypted in the
app, and the owner's PC pulls the encrypted files every six hours with
`BACKUP_TOKEN`. Install, restore and drill:
[bemcasado `docs/deployment/backups.md`](https://github.com/originlabsbr/bemcasado/blob/main/docs/deployment/backups.md).

`bemcasado-keys` holds `MEDIA_KEYS`. **Nothing can read the photos or their
backup without it**, so keep its value in the password manager, apart from the
cluster and from the PC with the backup.

## Bem-casado sales

- The app publishes one Ingress per wedding address through its ServiceAccount.
  `apps/bemcasado/publisher.yaml` limits it with an admission policy: when
  another app gets a new domain, add the domain to `taken` there.
- `ASAAS_ENV` and the ASAAS secret change together: production reads
  `bemcasado-asaas`, a sandbox test reads `bemcasado-asaas-sandbox`, so a pod
  can never start with the key of the other environment.
- Prices, company details and opening or closing sales are settings in the
  operator console (`/super`), not manifests.

## Stagings of Bem-casado and Licitação na Mão

- Each merge to `develop` in their repositories publishes `ghcr.io/mateuseap/<app>-staging:latest`, and the agent starts it within five minutes. Nothing here is released by hand.
- **Keys.** `ASAAS_API_KEY` (of the sandbox) and `RESEND_API_KEY` are fields of the Secret `secrets` in each `apps/<app>-staging/sealed-secrets.yaml`. Both are optional: without the first nothing is charged, without the second no e-mail leaves. Seal with `kubeseal --raw --namespace <app>-staging --name secrets`, release, and restart the deployment.
- **Bem-casado:** the password of `/super` is on the server, in `/root/.bemcasado-staging-super`. The sales are closed to strangers, and who is signed in at `/super` opens `/comprar`. A Pix is paid in the panel of the sandbox.
- **Licitação na Mão:** only the owner enters. Its notices began as a copy of the public ones of production, and it reads only the direct purchases (`COLLECT`). To copy them again: `kubectl -n licitacao-na-mao exec postgres-0 -- pg_dump -U app -d app --data-only -t notice`, into an empty `notice` of the staging.
- Both answer `X-Robots-Tag: noindex, nofollow`, at `staging.<domain>` and at the `.lab` address.
- Neither has a backup. If one breaks beyond repair, delete its volume and it is born again.

## Restore a database backup

```bash
# list available dumps
aws s3 ls s3://homelab-backups/chesskernel/ --endpoint-url $R2_ENDPOINT
# download + restore into the running cluster
aws s3 cp s3://homelab-backups/chesskernel/chesskernel-YYYY-MM-DD.sql.gz . \
  --endpoint-url $R2_ENDPOINT
gunzip -c chesskernel-YYYY-MM-DD.sql.gz | \
  kubectl -n chesskernel exec -i statefulset/postgres -- \
    psql -U chesskernel chesskernel
```

For Capo Aberto, use the `capoaberto/` folder (files are named
`capoaberto-YYYY-MM-DD.sql.gz`) and the `capoaberto` database. The role that owns
its tables must exist first; it is created outside the dump.

The routine **Prove that the backups work** does this every week with the newest
dump of each database, in a temporary one, and counts what came back. Run it from
Core before a risky change. A backup that has never been restored is not a backup.

## Deploy a new version of an app

First-party app CI pushes `:latest` to GHCR on merge to main. Restart only the
Deployment names present in the affected namespace:

```bash
kubectl -n <app> rollout restart deploy/<deployment>
```

9Router uses the third-party `decolua/9router` image, pinned by digest: change the digest to update it.
Automating image rollouts with argocd-image-updater is a later milestone.

## Update k3s

One minor version at a time, with an exact version, and with a way back: k3s cannot return to an older minor version without the database it had. Containers keep running while k3s is stopped, but nothing is routed.

```bash
to=/var/backups/k3s-$(k3s --version | awk 'NR==1{print $3}'); mkdir -p -m 700 "$to"
systemctl stop k3s
cp -a /var/lib/rancher/k3s/server/{db,token} /usr/local/bin/k3s "$to"/
curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=v1.X.Y+k3s1 sh -
kubectl get nodes && kubectl -n argocd get applications
```

Then write the new version in `K3S`, in `updates/images.py`: the images that k3s brings are read and repaired from that list.

The way back:

```bash
k3s-killall.sh
rm -rf /var/lib/rancher/k3s/server/db
cp -a "$to"/{db,token} /var/lib/rancher/k3s/server/ && install -m 755 "$to"/k3s /usr/local/bin/k3s
systemctl start k3s
```

The routine **Copy the cluster itself** keeps the same two things every day, in `/var/backups/homelab`, with the small volumes and the settings of the streaming apps. To take one app back: stop it, unpack its folder of `streaming/` over `/var/lib/media-stack/config/`, start it.

## Add a new project

The short way is [New project](https://core.lab.mateuseap.com/new), in Core. By hand:


1. Create `apps/<name>/` with the Deployment, Service, Ingress, storage, and sealed secrets it needs. Choose the closest existing app shape; do not assume every app needs separate client and server Deployments.
2. Add `argocd/app-<name>.yaml`, using an existing application manifest as the base and changing its name, path, and namespace.
3. Push. ArgoCD picks it up; cert-manager issues TLS for its subdomain. Done, no DNS change needed (wildcard covers it), no SSH needed.

## Cutover from docker-compose (one-time, chesskernel)

1. Dump the live DB: `docker exec chesskernel_postgres pg_dump -U chesskernel chesskernel | gzip > pre-k3s.sql.gz`
2. `docker compose -f docker/docker-compose.prod.yml down` (frees ports 80/443)
3. Run bootstrap (§ above), seal secrets, wait for green.
4. Restore `pre-k3s.sql.gz` (§ Restore).
5. Verify: login + play a game on both domains, HTTPS valid.
6. Rollback if needed: `docker compose up -d` brings the old stack back.

## 9Router inference reliability

Claude Code uses `https://9router.lab.mateuseap.com/v1`. Traffic follows this path:

```text
Claude Code
-> public DNS
-> Traefik TLS ingress
-> 9Router Service
-> 9Router pod
-> selected provider
```

9Router is pinned to a reviewed image digest. `apps/9router/streaming.yaml` gives its Traefik backend long response-header and idle-connection timeouts. The Deployment gives upstream connection, first-chunk, and stream-stall timeouts enough room for long reasoning requests.

Check current state:

```bash
kubectl -n 9router get pod,svc,ingress
kubectl -n 9router rollout status deploy/9router
curl -fsS https://9router.lab.mateuseap.com/api/health
kubectl -n 9router exec deploy/9router -- wget -qO- http://127.0.0.1:20128/api/version   # the panel is behind Google
kubectl -n 9router logs deploy/9router --since=1h | \
  grep -Ei '499|429|502|503|504|ECONNRESET|ResponseAborted|timeout|fetch failed'
```

Interpret failures by boundary:

- `429` with `all accounts locked` is provider quota, not Traefik.
- `TOKEN_REFRESH` with `invalid_grant` means provider OAuth must be reconnected in 9Router.
- `ECONNRESET` or `ResponseAborted` in 9Router logs means provider or client stream disconnected.
- Traefik errors without matching 9Router request logs indicate ingress or network failure.
- An interrupted deploy is not successful until rollout, public health, streamed inference, and post-test logs pass.

Before upgrade or recovery, back up Deployment, Ingress, and `/data/db/data.sqlite*`. Roll back image or manifests with the saved YAML, then verify the same health and stream checks. Never write credentials or database copies into Git.

## Troubleshooting quickies

| Symptom | Check |
|---|---|
| App red in ArgoCD | `kubectl -n <ns> describe pod ...`, usually missing sealed secret |
| No TLS cert | `kubectl describe certificate -A`, DNS must already resolve for HTTP-01 |
| Node pressure | Grafana, the VPS section of the Homelab Overview dashboard; CPU throttling shows here first |
| ArgoCD UI slow | It shares 2 vCPUs with everything, normal during syncs |
| Every site refuses 443, `kubectl` times out, `k3s` still "active" | `systemctl status systemd-journald`. An unattended upgrade that re-executes systemd can leave journald stopped, which blocks k3s on its log stream. Run `systemctl reset-failed`, start `systemd-journald.socket systemd-journald-dev-log.socket systemd-journald`, then `systemctl restart k3s` and check `systemctl --failed` |
| Everything stops at once, SSH included, and the last line of `journalctl -b -1` is `guest-fsfreeze called` | Hostinger was copying the disk (every week, and in a snapshot) and the server never started to write again. Restart it in the Hostinger panel. `scripts/qemu/media-disk` of the media-stack repository keeps this from happening, and `/var/log/qga-fsfreeze-hook.log` shows each copy. It took everything down for 7 hours on 2026-12-25 |
| Every app is `Unknown` in ArgoCD, and the sites work | A part of the cluster describes its API wrong: `journalctl -u k3s \| grep 'Error in OpenAPI handler'`. On 2026-12-25 it was metrics-server, repaired with a newer Go than the one of its project |

## pixelhub voice (LiveKit)

- Secrets: seal `docs/examples/pixelhub-secrets.example.yaml` (same kubeseal flow as chesskernel) into `apps/pixelhub/sealed-secrets.yaml`. The `livekit-keys` entry is the combined `"key: secret"` string LIVEKIT_KEYS expects.
- Network: signaling is wss on `livekit.lab.mateuseap.com` through Traefik; WebRTC media bypasses the ingress via hostPorts `7882/udp` (mux) and `7881/tcp` (fallback). A new machine must allow those ports.
- Verify: `curl -s https://livekit.lab.mateuseap.com` returns LiveKit's OK page; livekit pod log shows "starting LiveKit server"; in the app, two browsers with voice enabled hear each other when avatars are adjacent.
