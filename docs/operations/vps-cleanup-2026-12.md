# VPS cleanup, December 2026

What left the server on 2026-12-23 and 2026-12-24, and what was checked first. No production service depended on any of it. About 4.5 GB were freed.

## Removed

| What | Detail |
|------|--------|
| WireGuard hub | Gave a MacBook SSH and VNC access to the Omarchy desktop at home. Last used on 2026-12-19. See [ADR-007](../adr/007-host-wireguard-hub.md) for everything that went with it |
| Tailscale | Packages, apt repository, keys, state and firewall rules. HTTPS hosts behind Traefik replaced it |
| ChessKernel from before k3s | The Docker Compose volumes (Postgres, Redis, Caddy), the `docker-server` and `docker-client` images, `/srv/chesskernel`, the migration dump and the build cache of July |
| Capo Aberto staging dumps | Two manual dumps of 2026-09-10, one of them empty. The nightly backup already covers this database |
| Streaming server leftovers | Unused images, one network, one empty volume and temporary files |
| Public Docker images without a container | `caddy`, `node`, `postgres` and `redis`. The cluster does not use Docker's images |

## Checked before deleting the ChessKernel data

- Every row of the old database exists in the live one, compared by ID in the seven tables with application data.
- The row counts of the old volume matched the migration dump, so it had nothing newer.
- The uncommitted changes in `/srv/chesskernel` were already in the `main` branch of the ChessKernel repository.

## Kept on purpose

- `net.ipv4.ip_forward=1`, in `/etc/sysctl.d/90-ip-forwarding.conf`. The WireGuard setup created it, but k3s and Docker need it.
- The backup folders of projects in use.
