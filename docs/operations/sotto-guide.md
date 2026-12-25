# Sotto: usage and operations guide

Sotto writes down a meeting while it happens, and keeps it: the words, the sound, notes, decisions and to-dos. How it works inside is in the [Sotto repository](https://github.com/mateuseap/sotto). This page is about how it runs here.

## Using it

1. Open https://sotto.lab.mateuseap.com and enter the password.
2. **Listen** starts a meeting. Choose a call (your microphone and the tab of the call) or a room (only the microphone, with the voices told apart).
3. Write notes and press **Mark** at the moments that matter. **Finish** ends it, and the summary arrives in seconds, each sentence with the moment it came from.
4. The library searches in everything that was said.

**Whoever has the password sees the same library.** There is one password and no accounts yet. For a conversation that the others should not find, start it **off the record**: nothing of it stays on the server.

## What runs

| Component | Image | Memory | Notes |
|--|--|--|--|
| `client` | `ghcr.io/mateuseap/sotto-client` | 24-64Mi | nginx with the page. Sends `/api`, WebSocket included, to `server` |
| `server` | `ghcr.io/mateuseap/sotto-server` | 120-512Mi | Node, with the line to Deepgram and everything that is kept |

**The data** is in the volume `sotto/data`, mounted in `/data`: `sotto.db` (SQLite, the words), `audio/` (the recordings, about 14 MB for an hour) and `copy.db`. Recordings stay for 90 days, or what was chosen in Settings, and use at most 10 GB: above that, or with less than 5 GB free on the disk, a meeting is written down without its sound. The volume does not leave with a prune of ArgoCD.

**Backup:** the server leaves a clean copy of the database in `/data/copy.db` every six hours. The routine **Back up the databases of your projects** opens it, checks it and sends it to `sotto/` in Cloudflare R2 every night, and keeps 14 days. The recordings are not copied.

**To restore it:**

```bash
kubectl -n sotto scale deployment/server --replicas=0
D=$(kubectl get pv "$(kubectl -n sotto get pvc data -o jsonpath='{.spec.volumeName}')" -o jsonpath='{.spec.local.path}{.spec.hostPath.path}')
gunzip -c <the file from R2>.db.gz > "$D/sotto.db" && rm -f "$D"/sotto.db-wal "$D"/sotto.db-shm && chown 1000:1000 "$D/sotto.db"
kubectl -n sotto scale deployment/server --replicas=1
```

**Three meetings at once** (`MAX_SESSIONS`). Each one is a paid line to Deepgram, open while it lasts. The fourth is refused, with the reason on the screen.

**A deploy during a meeting** is safe. Only one server may write in the database, so the old one leaves first (`Recreate`), and the browser keeps the sound of those seconds and sends it to the new one.

## Secrets

`deepgram-api-key`, `login-password-hash` (bcrypt) and `summary-api-key` are in `apps/sotto/sealed-secrets.yaml`. To change one, seal only that field with `kubeseal --raw --cert` and replace only its line ([runbook](../RUNBOOK.md)). A new password ends every session.

## Money and other services

- **Deepgram** receives the sound of a meeting while it happens, with the option that keeps it out of their training, and charges by the minute. One meeting is one line, also in a call with two sides. Nobody listening costs nothing.
- **9Router** receives the words at the end, to write the summary (`SUMMARY_MODEL`). It names one model of the OpenCode Go plan: the `free` combo depends on models that OpenCode retires without notice.
- The images are private in GHCR and arrive with `ghcr-pull`.
