# Control plane: progress

Updated: 2026-12-24

| Front | State |
|-------|-------|
| CP-1, CP-2 Core | research running |
| CP-3 Sign-in pages | not started |
| CP-4 Library | not started |
| CP-5 Maintenance | architecture written |
| CP-6 Domains | architecture written |
| CP-7 New project | architecture written |
| CP-8 Grafana | research running |
| CP-9 Sotto | research running |
| CP-10 Documentation | not started |

## Done on the server

- 367 container images that nothing used were removed: 77 GB to 36 GB used. Every pod stayed ready.
- Jellyfin pauses a conversion 3 minutes ahead of the viewer and keeps only the last 12 minutes. 7.5 GB of leftovers removed. Tested with a real film: pause, jump forward, jump back.

## Next

Write `platform/ops` and `agent/`, with tests.
