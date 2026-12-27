# Drop: usage and operations guide

Drop shares files for a short time. The browser encrypts them before they leave, so the server keeps sealed pieces and cannot read files, names or passwords. How it works inside is in the [Drop repository](https://github.com/mateuseap/drop). This page is about how it runs here.

## Using it

1. Open https://drop.lab.mateuseap.com and sign in with Google. Only the owner and the addresses given `drop` in Core can create.
2. Choose the files, a password if wanted, how long and how many downloads. The default is 24 hours or one download.
3. Send the link. Whoever receives it needs no account.

## What runs

| Component | Image | Memory | Notes |
|--|--|--|--|
| `drop` | `ghcr.io/mateuseap/drop` | 64-256Mi | Node. Port 8080 is the page and the API, 8081 the Google sign-in, 9090 the metrics |

**The data** is in the volume `drop/data`, mounted in `/data`: a SQLite database and the sealed pieces. The volume does not leave with a prune of ArgoCD.

**No backup, on purpose.** Nothing of this volume goes to Cloudflare R2 or to the copy of the cluster. A copy would keep what Drop promises to delete. If the disk is lost, the shares are lost, and people sign in again.

## Limits

Set in `apps/drop/drop.yaml`.

| Variable | Here | What it limits |
|--|--|--|
| `MAX_SHARE_MB` | 5120 | One share |
| `STORE_MB` | 20480 | All shares together. The size counts from the first byte of the upload |
| `MIN_FREE_MB` | 12288 | What stays free on the disk for everything else |

A share lasts at most 30 days and 100 downloads, and an upload without news for 90 minutes is thrown away. These are the defaults of the app, like the rest of `server/config.ts`.

## Closing uploads

- **One person:** take `drop` away from the address in Core, in Access. The sessions and tokens of that address end in about ten minutes.
- **Everyone:** set `STORE_MB` to `"0"` in `apps/drop/drop.yaml` and merge. New uploads are refused, and the existing links keep working until they end.

## Deleting everything now

Every share, link, session and token is lost, and nothing brings them back.

```bash
kubectl -n drop delete pvc data --wait=false   # it goes when the pod lets it go
kubectl -n drop delete pod -l app=drop
kubectl -n drop get pvc,pod                    # ArgoCD makes an empty volume and the pod starts on it
```

## When the alert rings

Grafana, page of Drop, and its logs.

- **DropKeptAfterItEnded:** a share ended more than five minutes ago and its pieces are still on the disk. Read the logs, then check that the disk is healthy and writable. A restart makes it clean again. If a download is stuck, it gives its place back after 20 minutes.
- **DropNearlyFull:** more than 90% of `STORE_MB` is promised. See on the panel how shares are ending and wait, or raise the budget if the disk has room.

## Secrets

Only `ghcr-pull`, in `apps/drop/sealed-pull-secret.yaml`: the image is private in GHCR. Drop has no key of its own.
