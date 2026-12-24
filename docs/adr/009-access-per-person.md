# ADR-009: Access per person, managed from Core

**Status:** Accepted

**Date:** 2026-12-24

## Context

The Google gate of [ADR-008](008-google-sign-in.md) accepted one address, written in this repository, for every tool. Letting someone else watch a film or look at a dashboard meant a commit with their address in a public repository, and it opened all the tools at once.

## Decision

Split the gate in two questions, and keep the answer to the second one out of git.

- **Who is it?** oauth2-proxy accepts any verified Google account and only reports the address.
- **May this address open this host?** `platform/sso/access.py`, a small service with no dependencies, answers on every request. Traefik asks both, in the chain `sso-google`.
- **The owner comes from git** and always opens everything. Everyone else is in one JSON file on a volume. If the file is lost or broken, only the owner gets in. A host the service does not know is only for the owner.
- **The list is edited in Core**, on the page Access. Core's pod stays read-only: Traefik sends `core.lab.mateuseap.com/api/access` straight to the access service, which answers only the owner and refuses changes that do not come from Core's own page.
- **Inside the app a guest gets as little as the app allows:**

| App | A guest is |
|---|---|
| Jellyfin, Seerr | A normal user with an own account, created at the first sign-in |
| Grafana | `Viewer` |
| ArgoCD | `role:readonly` |
| Core | A reader, without the page Access |
| Radarr, Sonarr, Prowlarr, Bazarr, 9Router | An administrator, because these apps have a single account. Core asks for confirmation |

## Alternatives

- **One list of addresses per app in git:** every change is a commit and a rollout, and the addresses would be public.
- **An oauth2-proxy per app:** ten pods for ten lists.
- **Authentik, Authelia or Keycloak:** groups and policies out of the box, with a database and several hundred MB of memory that this server does not have to spare.

## Consequences

- One more small pod, and all the tools depend on it. If it is down they are closed, to the owner too, and `kubectl` over SSH is the way in.
- Removing someone closes the web apps on the next request. Jellyfin keeps sessions of its own for TV and phone apps, so the login service of the streaming server disables the account, within a minute.
- Someone with full control of an app could have copied its keys. Removing them does not change those keys.
- The Google project has to be published ("In production"). In testing mode Google itself refuses anyone who is not a test user.
- A new app behind the gate needs its host in `APPS`, in `access.py`, before it can be opened to anyone else.
