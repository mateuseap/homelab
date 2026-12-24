# ADR-010: Updates by pull request

**Status:** Accepted

**Date:** 2026-12-24

## Context

Some images followed a moving tag, others were pinned, and nothing said when a newer version existed. Updating meant looking at a dozen projects by hand, and undoing meant remembering what was there before.

## Decision

Pin everything, look for new versions every day, and offer each one as a pull request that changes only the version (`updates/`). Merging releases it. A failed update undoes itself. The streaming server, which runs in Docker outside the cluster, takes its versions from the same place through a ConfigMap.

## Alternatives

- **Watchtower and similar:** update by themselves, need the Docker socket, and leave git behind.
- **ArgoCD Image Updater:** does not cover Helm charts nor Docker Compose, and needs a key to this repository inside the cluster.
- **Renovate:** does the search well, but someone else's code would hold write access to the repository that commands the server, and it does not know our sign-in pages. The part we need is one file.
- **A button in Core that merges:** needs a key to this repository inside the cluster, which is worth as much as the server. The merge stays on GitHub, one click further.

## Consequences

- GitHub Actions may open and merge pull requests in this repository. The workflow only accepts branches of the repository itself.
- An update that passes the tests and still breaks something needs a person to revert it.
- 9Router, ArgoCD and k3s stay by hand, and Core shows when they are behind.
