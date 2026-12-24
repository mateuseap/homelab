# Control plane: requirements

Core stops being a page that only shows the homelab and becomes the place where it is run. Asked for on 2026-12-24.

## Goals

| Id | Front | Done when |
|----|-------|-----------|
| CP-1 | **Core, look and feel** | Top bar instead of the sidebar. Motion with a purpose in every page: state changes, runs, navigation, hover, entry and exit. Works from 320 px to 2200 px, in both themes, and with reduced motion |
| CP-2 | **Core, information** | Home answers "is everything well, and what is happening now". Each service has a page of its own. Every operation, automatic or not, appears in one timeline |
| CP-3 | **Sign-in pages** | Core has an animated, interactive page. Grafana and the streaming apps are improved within what each one allows, and an update of the app never breaks its sign-in |
| CP-4 | **Library** | Films and series of the streaming server with poster, size of each file and total space |
| CP-5 | **Maintenance** | Routines that clean, back up, check and update. Each one can be read, configured, scheduled, previewed and run from Core, says what it will touch before it does, how much space it recovered after, and keeps its history |
| CP-6 | **Domains** | Change, add and remove the address of an app from Core. Public, behind Google or without an address are one choice. Indexed or not is another |
| CP-7 | **New project** | A project from a template to a public address with few clicks: repository, image, manifests, database if wanted, secrets, certificate, backup, dashboard, documentation |
| CP-8 | **Grafana** | Small dashboards, one subject each: overview, infrastructure, one per app. The three old ones go away |
| CP-9 | **Sotto** | A better product: navigation, recording, processing, playback, transcript, search |
| CP-10 | **Documentation** | READMEs of Core, media-stack and Sotto at the level of Bem-casado and PixelHub. Homelab README and landing up to date |

## Constraints

- **Launched products are not touched**: look, identity and features of Bem-casado, PixelHub, Capo Aberto, ChessKernel, Gabarito and the others stay as they are.
- Git is the source of truth. Core never changes the cluster behind ArgoCD's back.
- Least privilege. The pod that serves pages stays read-only, and no credential reaches the browser.
- The server has 2 vCPU and 8 GB, and serves production. Heavy work is slow on purpose and one at a time.
- `homelab` is public: no secrets, no customer names, no guests' addresses, no defensive details of the streaming server.
- Access control and search indexing are different things. `noindex` hides nothing: whoever has the address gets in, and Certificate Transparency publishes every host name.
- An operation that can destroy data shows what it will destroy and asks first.

## Out of scope

- Several servers, several owners, or teams.
- Restarting the server or upgrading k3s from Core. The [runbook](../../RUNBOOK.md) covers both, because Core goes down with them.
- Buying domains or editing DNS records at the registrar. Core says which record is missing and checks when it is there.
