# Matine Guide

Private film library: Jellyfin at `matine.lab.mateuseap.com`. Manifests in `apps/matine`, host storage in `bootstrap/matine-volumes.sh`. The import code lives in the private `mateuseap/matine` repo.

## Importing a file

1. Open `matine-importar.lab.mateuseap.com` and log in.
2. Drag the file (or several) into the box. Check title, year and, for series, season and episode. Press "Enviar".
3. A dropped connection resumes alone. After closing the page, drag the same file again and it continues where it stopped (kept for three days).
4. "Últimos resultados" says "Aceito", or why the file was refused. Accepted files show up in Jellyfin within about a minute, with poster and Portuguese synopsis from TMDB.

Accepted: MKV, MP4, MOV, WebM, AVI, TS and MPEG video, plus SRT, VTT and ASS subtitles. The type is decided by content, never by the extension. Every file is rebuilt as MP4 with AAC audio and separate text subtitles. H.264 8-bit, HEVC, VP9 and AV1 pictures are copied; anything else becomes 1080p H.264, which can take hours. Image subtitles (PGS, VobSub) are dropped: send an `.srt` instead.

## Storage

Two fixed-size ext4 images under `/srv/matine`, because local-path does not enforce PVC sizes: `media` (28 GB, holds a library capped at 15 GB plus import working space) and `config` (4 GB). The files are sparse, so they only use what they hold, and both together can never pass 32 GB. Imports are refused when the library would pass 15 GB or the node would be left with less than 30 GB free (`LIBRARY_GB` and `MIN_NODE_FREE_GB` in `apps/matine/portal.yaml`). Working files are deleted after each import. If an image is not mounted, the path the pods need does not exist and they do not start. To grow, raise the size and re-run the script:

```bash
MEDIA_GB=60 /root/homelab/bootstrap/matine-volumes.sh
```

## Administration

Paths that administer the server (plugins, libraries, settings, API keys, setup wizard) are refused on the public host. Use a tunnel, then open `http://127.0.0.1:8096`:

```bash
ssh -L 8096:127.0.0.1:8096 root@<vps> kubectl -n matine port-forward deploy/jellyfin 8096
```

Upgrade Jellyfin by changing tag and digest in `apps/matine/jellyfin.yaml` after reading its security advisories. Database migrations are one-way: copy `/srv/matine/config/vol` first.

## Threat model

Every imported file is treated as hostile.

| Threat | Control |
|--------|---------|
| Media file exploits a parser during import | One file per short-lived container: no network, no credentials, non-root in a user namespace, read-only root, Landlock and a seccomp allowlist around a minimal ffmpeg |
| Sandbox is taken over and lies | A separate container that never parses media checks names, file types and MP4 structure, and rewrites subtitles |
| Hostile stream reaches Jellyfin | Library mounted read-only, no DNS, no route except a proxy limited to two TMDB hosts, transcoding off |
| Jellyfin is taken over | User namespace, no capabilities, no service account token, default-deny network policies, own fixed-size disk |
| Stolen or guessed login | Hidden users, long random passwords, rate-limited login, administration unreachable from the internet |
| Library fills the node disk | Fixed-size filesystems and a refusal to import below a free-disk reserve |

What remains possible:

- A kernel or container runtime bug could still let code escape a pod. All apps share one kernel.
- A copied (not re-encoded) video stream keeps its original bytes. A decoder bug in Jellyfin, a browser or the TV could be reached by it. The option to rebuild the picture at import removes most of this.
- Jellyfin serves some images and streams to anyone who knows an item id. Ids derive from a random path and are not guessable, but a leaked link works without login.
- A new Jellyfin vulnerability before login is exposed to the internet until it is patched.
