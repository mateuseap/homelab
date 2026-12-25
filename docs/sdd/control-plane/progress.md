# Control plane: progress

Updated: 2026-12-25

| Front | State |
|-------|-------|
| CP-1, CP-2 Core | live. The first new look was rejected and replaced: top bar, visible colours, phone first. One logo everywhere, operations that explain themselves |
| CP-3 Sign-in pages | live in Core and in the streaming apps |
| CP-4 Library | live |
| CP-5 Maintenance | live: `ops`, the agent, 9 routines on a schedule, `packages` when asked |
| CP-6 Domains | live. An address was added, moved and removed for real |
| CP-7 New project | live. Three templates on Halora. A project was created, turned off and removed for real |
| CP-8 Grafana | live: 7 pages of the homelab and 23 of apps. A second look at the pages in the light theme and on a phone is open |
| CP-9 Sotto | design decided, code started, nothing published |
| CP-10 Documentation | Core, homelab, the streaming server and the landing are up to date. Sotto's comes with its new version |
| Vulnerabilities | live: read once a week, sorted by who can act, repaired from Core. The repair of our own apps waits for the key `REBUILD_TOKEN` and for one pull request in each repository |

## Done on the server

- Container images that nothing used were removed: 419 to 52, 31.2 GB back. Every pod stayed ready.
- Jellyfin pauses a conversion 3 minutes ahead of the viewer and keeps only the last 12 minutes.
- Every routine ran for real, and the backups were restored and read.

## Next

Sotto, then the second look at Grafana, then rules that protect `main` and `develop` of this repository.
