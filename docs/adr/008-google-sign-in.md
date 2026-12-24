# ADR-008: Google sign-in for the personal tools

**Status:** Accepted. [ADR-009](009-access-per-person.md) replaces the single address with access per person

**Date:** 2026-12-23

## Context

ArgoCD, Grafana, 9Router and the streaming server are used by one person, and each had its own password on a public login page. That is one more password to keep per tool, and one more login page to defend.

## Decision

Put oauth2-proxy with Google in front of them, through Traefik ForwardAuth, and accept a single address.

- `platform/sso` holds the gate for ArgoCD, Grafana, 9Router and Core. `apps/media` has a separate copy, with another cookie key, for the streaming server.
- ArgoCD, Grafana and 9Router also use Google as their own login, so passing the gate does not ask for a password again. Google does not connect the two sign-ins and used to show the account list twice. `platform/sso/hint.py` starts the second one and adds the address to Google's link, so it passes on its own.
- The apps of the streaming server have no Google login. A small service (`apps/media/login.py`) opens each app's own session after the gate lets the request through.
- Without a session the visitor sees each app's own login page with a Google button, not a jump straight to Google. Only that page and its static files are open. The button leads to a path behind the gate.
- Password login is off: ArgoCD's `admin` user, Grafana's form and 9Router's password mode are disabled, and Traefik refuses the password endpoints of the streaming server. The apps there keep a password that nobody types, as a lock between containers.
- Jellyfin stays outside the gate, because TV and phone apps cannot follow a Google redirect. Its page gets a Google button and the apps use Quick Connect.

## Alternatives

- **Dex, Authelia, Authentik or Keycloak:** another service with its own database, to serve one user.
- **Each app's own Google login, with no gate:** the login page and the code behind it stay public, and not every app has one.
- **Cloudflare Access:** needs the DNS and the TLS of the domain to move to Cloudflare.

## Consequences

- Four small pods more: two gates, the login service and the account hint.
- Google down means no web access to these tools. `kubectl` over SSH is the way in.
- Programs that call these hosts need a route without the gate. Only 9Router's `/v1` and `/api/health` have one.
- Sotto and TCC are out, because other people use them.
