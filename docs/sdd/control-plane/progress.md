# Control plane: progress

Updated: 2026-12-28

| Front | State |
|-------|-------|
| CP-1, CP-2 Core | live. The first new look was rejected and replaced: top bar, visible colours, phone first. One logo everywhere, operations that explain themselves |
| CP-3 Sign-in pages | live in Core and in the streaming apps |
| CP-4 Library | live |
| CP-5 Maintenance | live: `ops`, the agent, 9 routines on a schedule, `packages` when asked |
| CP-6 Domains | live. An address was added, moved and removed for real |
| CP-7 New project | live. Three templates on Halora. A project was created, turned off and removed for real |
| CP-8 Grafana | live: 7 pages of the homelab and 23 of apps. Each one fits about one screen, looked at in both themes and on a phone |
| CP-9 Sotto | live: rewritten, keeps the words and the sound of a meeting, with its database in the nightly backup. Google sign-in comes later; until then the shared password opens one library for everybody |
| CP-10 Documentation | Core, homelab, Sotto, the streaming server, the landing and the portfolio are up to date |
| Vulnerabilities | live: read every night, sorted by who can act. Our own apps are repaired from Core, and the repaired images of other projects are in |
| Devices at home | the door of `ops` for the notebook and the ESP32 (ADR-011). The page is in Core, and the smart plugs come next |

## Done on the server

- Container images that nothing used were removed: 419 to 52, 31.2 GB back. Every pod stayed ready.
- Jellyfin pauses a conversion 3 minutes ahead of the viewer and keeps only the last 12 minutes.
- Every routine ran for real, and the backups were restored and read.

- 2026-12-25: the copy of the disk by the hosting company froze the server for seven hours. Its cause and its repair are in the [runbook](../../RUNBOOK.md).
- 2026-12-25: metrics-server repaired with a newer Go spoiled the description of the Kubernetes API. Programs in Go are now built again with the line of Go of their own project.
- 2026-12-25: an update that was asked for is no longer offered again, a phone changes pages at once, and the daily look for new versions no longer stops when there is nothing to repair.
- 2026-12-27: Halora, Capô Aberto and Origin Labs are repaired from Core as well. They run fixed images, so a repair ends in a pull request here that moves them, and Capô Aberto passes through staging first.

## Next

1. The organization has to let GitHub Actions create pull requests. Until then a repair there renews the image, and stops when a package needs a new version.
2. Google sign-in in Sotto, and with it a library for each person.
3. Rules that protect `main` and `develop` of this repository, and a watch from outside that tells when the whole server is off.
