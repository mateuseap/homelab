# Updates

Every third-party app runs an exact version written in this repository, images with their digest. An update is a one-line pull request.

```mermaid
flowchart LR
  check["updates/check.py<br/>every day"] -->|one per app| pr[Pull request]
  pr -->|you choose it in Core| release["updates/release.py"]
  release -->|develop to main| argo[ArgoCD]
  argo --> cluster[Cluster]
  argo -->|ConfigMap media/images| media["Streaming server<br/>11-update-apps.py"]
  check -->|updates.json| core["Core, Operations"]
```

## Repaired images

Waiting for a project to publish a fix leaves the hole open. So every morning, before looking for versions, the workflow [Updates](https://github.com/mateuseap/homelab/actions/workflows/updates.yml) does this:

1. `updates/images.py read` lists every image of another project that this repository asks for: manifests, charts, the streaming server, ArgoCD and k3s. The versions that wait to be installed go along. Each one is read with Trivy.
2. `updates/safe.py` repairs the ones that have something to fix, each on a machine of its own. The image stays the one of its project, and only what has a fix changes inside it: packages of the system move, Go programs are built again from their own code at the same tag, with the same line of Go while it still receives fixes, and libraries move to the version with the fix. What the app never uses is taken out.
3. It is read again and tried: it has to start and answer. If it does not, or if nothing improved, there is no new image and the book says why.
4. It goes to `ghcr.io/mateuseap/safe`, and what came out goes to `safe.json`, in the branch `updates-status`.

While it happens, Core shows one cell for each image. The agent asks GitHub about the round every two minutes, without a key (`tell_round` in `agent/gitops.py`). When it ends, the list of what can be installed is read again right away.

Nothing of this reaches the server by itself. Core offers each one in Protect, and [your click puts it to work](operations.md#putting-a-repaired-image-to-work). A version that waits to be installed is the exception: nobody runs it yet, so its repaired image is prepared, and an update that you accept is born without the hole.

Media Guard, of the streaming server, is ours and is built on the server itself, so no robot repairs it. It appears in the same place in Protect, and the same button builds it again there with the packages of the day. It is tried before it stays, and the one from before comes back if it fails.

| To change | Where |
|---|---|
| How a program is built again, what an image never uses, how it is tried | `PROGRAMS`, `UNUSED` and `TRY` in `updates/safe.py` |
| What nobody fixed yet, and why it can stay | `ACCEPTED` in `updates/safe.py`. Core shows these words |

```bash
python3 updates/safe.py read redis:7.4.12-alpine   # what is known about an image
python3 updates/safe.py make redis:7.4.12-alpine   # repairs it and tries it on this machine
```

## What keeps it safe

- **Never to a worse place.** A version is only offered when what it brings, repaired, has no more known vulnerabilities than what runs here. If it does, Core shows it as held back, and it is read again the next morning. The same is checked again when the update is asked for.
- **Three days of rest.** A version is offered three days after its release. Bad ones are usually pulled before that. To skip it, run the workflow [Updates](https://github.com/mateuseap/homelab/actions/workflows/updates.yml) with the app's id.
- **Our changes are not touched.** They are in other lines and other files. Before the pull request opens, `tests/all.sh` builds every manifest and draws every chart with our values. If they do not fit the new version, there is no pull request and Core says why.
- **Nothing goes in without you, unless you said so.** In Core you choose which ones, and confirm on GitHub with your own session. Merging the pull request by hand does the same. `updates/policy.json` says which versions may go in alone: none, fixes, or everything that passes the tests. Repaired images never go in alone. Neither Core nor the server holds a key to this repository.
- **It undoes itself.**
  - In the cluster, a new pod only takes over when it is ready, except for the apps that need the old one stopped first. After the release the workflow watches the public addresses for 12 minutes, and if one stays down for 4 it reverts the update through the same two pull requests.
  - On the streaming server, the app is stopped, its settings are copied, and the new version is tested, with its sign-in page. If the test fails, version and settings go back.

## Refusing or undoing

- **Refuse a version:** close its pull request. The next version will be offered.
- **Undo one that passed the tests:** use the button **Revert** on its pull request, then release `develop` as usual. For a streaming app this brings the old version back, but not its old settings. They are in `/var/lib/media-stack/backups/update-<app>.tar` on the server, until the next update of that app.

## By hand

| What | Why | How |
|---|---|---|
| 9Router | Rewrites its database when it starts, and other programs depend on it | Try the new image on a copy of the database, without network, then change the digest and the version beside it in `apps/9router/deployment.yaml` |
| ArgoCD | It applies the other updates, so it cannot undo its own | Raise `ARGOCD_VERSION` in `bootstrap/install.sh` and run the script |
| k3s | Restarts the whole server, and brings Traefik and CoreDNS along | One minor version at a time, over SSH, and then `K3S` in `updates/images.py` ([runbook](../RUNBOOK.md#update-k3s)) |
| Major versions of PostgreSQL | Need a dump and a restore | Not offered |

## Adding an app

Write its exact version in the manifest and add a line to `IMAGES` or `CHARTS` in `updates/check.py`. `tests/updates-test.py` fails if the two do not match. Say how it is tried in `TRY`, in `updates/safe.py`, so that it can be repaired.
