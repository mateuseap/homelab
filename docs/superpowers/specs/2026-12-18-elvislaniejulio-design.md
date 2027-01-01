# Elvislani & Julio: shared photo and video wall

> **Superseded (2026-12-18).** This single-event app was productized as **Bem-casado**, a multi-wedding product with QR-invite access, couple customization and an operator console. Code, specs and ADRs live in the private `originlabsbr/bemcasado` repo; homelab runs it from `apps/bemcasado/`. Elvislani & Julio is now the `elvislaniejulio` event there, started with an empty wall. The rest of this document is kept as history.


Date: 2026-12-18. Status: implemented in `apps/elvislaniejulio/`.

## Problem

Elvislani wants QR codes on the event tables. Guests scan one, send the photos and videos they took, and afterwards she sees everything and saves the ones she likes.

## Requirements

- R1: Guests upload photos and videos from a phone with no account. A name is optional.
- R2: Large phone videos must upload reliably over party Wi-Fi or mobile data.
- R3: Everyone sees every upload on a public wall with highlights, captions and likes. The couple can also save single items to the phone, download a selection as a zip, feature items and remove anything.
- R6: Captions are optional, collected at upload. Each guest can edit the caption of, or delete, only their own uploads.
- R4: Guests can never fill the shared node disk.
- R5: Hosted on the homelab under `elvislaniejulio.lab.mateuseap.com`. A custom domain comes later.

## Decisions

- **Stdlib Python on the stock `python:3.13-alpine` image, code in a kustomize ConfigMap.** About 350 lines, no dependencies, no app repo, no CI, no GHCR image. The ConfigMap name hash rolls the pod on every code change.
- **Chunked uploads (4 MiB, max 16 MiB per request).** Traefik 3.7 closes requests after a 60s read timeout, which a single large video upload would hit. Chunks also give per-chunk retry and offset resync (`409` returns the server offset), so a dropped connection resumes instead of restarting.
- **App-enforced quota.** `local-path` does not enforce PVC size. Upload creation is refused (`507`) when media plus in-progress declared sizes would exceed `MAX_TOTAL_GB` (30) or leave less than `MIN_FREE_GB` (10) free on the node. Each file is at most `MAX_FILE_GB` (4). Abandoned parts are swept after 24 hours.
- **Password login, HMAC cookie.** `ADMIN_PASSWORD` and `SESSION_SECRET` come from a SealedSecret. The cookie is `HttpOnly; Secure; SameSite=Lax`, valid for a year. Rotating `SESSION_SECRET` logs everyone out.
- **Uploaded media is untrusted.** Extensions are allow-listed, stored names are server-generated, the type comes from the extension, and media and thumbnails are served with `nosniff` and `Content-Security-Policy: sandbox`. Captions and names are rendered with `textContent` or escaped.
- **Ownership without accounts.** Each browser generates a random token (localStorage) and sends it as `X-Owner`; the server keeps only its SHA-256 per upload and never returns it. That device, or the admin, may `PATCH` the caption or `DELETE` the upload. Clearing site data loses edit rights. Uploads from before the wall have no owner, so only the admin can change them.
- **Catalogue in `db.json`.** An in-memory list rewritten atomically on every change, under the same lock as uploads. The old `index.jsonl` is migrated once on start. Enough for an event's few thousand items.
- **Thumbnails from the phone.** The browser draws a 720px JPEG (photo or video frame) and uploads it before finishing; the wall loads only those, and falls back to the original when a thumbnail is missing (HEIC outside Safari, old uploads).
- **Highlights** are items the couple features in the album; with fewer than three, the most liked fill in, then the newest.
- **Saving on phones uses the Web Share sheet** (Save to Photos); desktops fall back to a download. Selections download as a streamed, uncompressed zip.

## Interface

- Mobile first, warm palette, motion borrowed from Halora (`--ha-ease`, `--ha-spring`, drifting aurora lights, layered shadows, sweep shine) without depending on it. Every animation is disabled under `prefers-reduced-motion`.
- Wall: staggered title, animated counters, floating polaroids showing the latest photos, a highlights carousel that advances on its own, sticky All/Photos/Videos/Mine tabs, and a balanced two-column masonry (more on wide screens) with captions, likes (button or double tap) and an owner menu to edit or delete. New uploads from others arrive every 15 seconds with a toast.
- Sharing: the bottom button opens a sheet with the name and a preview plus optional caption per file; uploads then appear at the top of the wall with a progress ring each, and finish with a heart burst. Thumbnails are drawn one at a time so a phone never decodes dozens of full-size photos at once.
- Viewer: full screen, swipe left/right and down, double tap to like, save to Photos through the share sheet.
- Album: photo/video filter, sender chips, "new" badges, select mode with batch share, zip and delete, and a viewer with feature (★) and delete. No looping shine effects anywhere.

## Not done (add when needed)

- Thumbnails: the gallery lazy-loads originals. Add Pillow thumbnails if galleries reach many hundreds of items.
- Backups: media lives only on the node disk. Download everything after the event, or add an R2 sync if it must be kept on the server.
- Custom domain: add a second Ingress host (see `docs/networking.md`) when the domain is registered.

## Verification

`python3 tests/elvislaniejulio-test.py` covers chunk ordering, oversize chunks, incomplete and idempotent finish, type, size and quota rejection, thumbnails, the public wall, likes, owner-only edit and delete, admin feature and delete, migration from `index.jsonl`, range requests, path traversal, sweeping and zip download.
