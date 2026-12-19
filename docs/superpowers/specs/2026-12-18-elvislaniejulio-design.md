# Elvislani & Julio: guest photo and video upload

Date: 2026-12-18. Status: implemented in `apps/elvislaniejulio/`.

## Problem

Elvislani wants QR codes on the event tables. Guests scan one, send the photos and videos they took, and afterwards she sees everything and saves the ones she likes.

## Requirements

- R1: Guests upload photos and videos from a phone with no account. A name is optional.
- R2: Large phone videos must upload reliably over party Wi-Fi or mobile data.
- R3: Only the couple sees the uploads. They can view, save single items to the phone, and download a selection as a zip.
- R4: Guests can never fill the shared node disk.
- R5: Hosted on the homelab under `elvislaniejulio.lab.mateuseap.com`. A custom domain comes later.

## Decisions

- **Stdlib Python on the stock `python:3.13-alpine` image, code in a kustomize ConfigMap.** About 350 lines, no dependencies, no app repo, no CI, no GHCR image. The ConfigMap name hash rolls the pod on every code change.
- **Chunked uploads (4 MiB, max 16 MiB per request).** Traefik 3.7 closes requests after a 60s read timeout, which a single large video upload would hit. Chunks also give per-chunk retry and offset resync (`409` returns the server offset), so a dropped connection resumes instead of restarting.
- **App-enforced quota.** `local-path` does not enforce PVC size. Upload creation is refused (`507`) when media plus in-progress declared sizes would exceed `MAX_TOTAL_GB` (30) or leave less than `MIN_FREE_GB` (10) free on the node. Each file is at most `MAX_FILE_GB` (4). Abandoned parts are swept after 24 hours.
- **Password login, HMAC cookie.** `ADMIN_PASSWORD` and `SESSION_SECRET` come from a SealedSecret. The cookie is `HttpOnly; Secure; SameSite=Lax`, valid for a year. Rotating `SESSION_SECRET` logs everyone out.
- **Uploaded media is untrusted.** Extensions are allow-listed, stored names are server-generated, the type comes from the extension, and media is served only to the admin with `nosniff` and `Content-Security-Policy: sandbox`.
- **Saving on phones uses the Web Share sheet** (Save to Photos); desktops fall back to a download. Selections download as a streamed, uncompressed zip.

## Interface

- Mobile first, warm palette, motion borrowed from Halora (`--ha-ease`, `--ha-spring`, drifting aurora lights, layered shadows, sweep shine) without depending on it. Every animation is disabled under `prefers-reduced-motion`.
- Guest page: staggered title, floating polaroids that turn into the guest's own photos, a fixed bottom dock that morphs into a batch progress bar, a preview grid with a progress ring per file, a full-screen preview with swipe-down to close, a heart burst and toast when done, and a per-device "you sent N" counter. Thumbnails are drawn one at a time onto a 360px canvas so a phone never decodes dozens of full-size photos at once.
- Album: segmented photo/video filter, sender chips, "new" badges since the last visit, a toast when new uploads arrive, select mode (button or long-press) with a bottom bar to share several files to Photos or zip them, and a viewer with swipe left/right and swipe down.

## Not done (add when needed)

- Thumbnails: the gallery lazy-loads originals. Add Pillow thumbnails if galleries reach many hundreds of items.
- Delete and moderation from the admin page.
- Backups: media lives only on the node disk. Download everything after the event, or add an R2 sync if it must be kept on the server.
- Custom domain: add a second Ingress host (see `docs/networking.md`) when the domain is registered.

## Verification

`python3 tests/elvislaniejulio-test.py` covers chunk ordering, oversize chunks, incomplete finish, type, size and quota rejection, login, admin gating, range requests, path traversal, and zip download.
