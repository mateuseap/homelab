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
| Vulnerabilities | live: read every night, sorted by who can act. Our own apps are repaired from Core. About 34 images of other projects have a repaired one, and wait for the click that puts them to work |

## Done on the server

- Container images that nothing used were removed: 419 to 52, 31.2 GB back. Every pod stayed ready.
- Jellyfin pauses a conversion 3 minutes ahead of the viewer and keeps only the last 12 minutes.
- Every routine ran for real, and the backups were restored and read.

## Next

1. The repaired images of other projects go in, by the click of the owner. Tried before on a cluster that was thrown away: ArgoCD, CoreDNS, Traefik and the others of k3s started with them, and one made to fail went back by itself.
2. What has no repair yet: the site of Halora, Capô Aberto, the landing of Origin Labs, Bem-casado, and the images of the antivirus of the streaming server.
3. A new reading of everything, with the final numbers.
4. Sotto.
5. The second look at Grafana, when all the rest is closed.

After that, rules that protect `main` and `develop` of this repository.
