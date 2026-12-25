# Control plane: progress

Updated: 2026-12-24

| Front | State |
|-------|-------|
| CP-1, CP-2 Core | new interface built and checked in the browser; branch `feature/one-cell` in `core` |
| CP-3 Sign-in pages | Core done; Grafana and the streaming apps next |
| CP-4 Library | page in Core, removal in `agent/library.py` |
| CP-5 Maintenance | live: `ops`, agent, 12 routines. Schedules off until Core is released |
| CP-6 Domains | `changes/domains.py` released; first real request pending |
| CP-7 New project | `changes/apps.py` and `charts/app` released; template repositories pending |
| CP-8 Grafana | research running |
| CP-9 Sotto | research done, design in progress |
| CP-10 Documentation | `docs/operations/operations.md`; READMEs pending |

## Done on the server

- 367 container images that nothing used were removed: 77 GB to 36 GB used. Every pod stayed ready.
- Jellyfin pauses a conversion 3 minutes ahead of the viewer and keeps only the last 12 minutes. 7.5 GB of leftovers removed. Tested with a real film: pause, jump forward, jump back.
- `ops` and the agent run. Logs, Docker, packages, backup, restore, checkup and vulnerabilities ran for real.

## Next

Release Core, then send one real request for an address and one for a project, and remove both.
