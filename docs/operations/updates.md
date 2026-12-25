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

## What keeps it safe

- **Three days of rest.** A version is offered three days after its release. Bad ones are usually pulled before that. To skip it, run the workflow [Updates](https://github.com/mateuseap/homelab/actions/workflows/updates.yml) with the app's id.
- **Our changes are not touched.** They are in other lines and other files. Before the pull request opens, `tests/all.sh` builds every manifest and draws every chart with our values. If they do not fit the new version, there is no pull request and Core says why.
- **Nothing goes in without you, unless you said so.** In Core you choose which ones, and confirm on GitHub with your own session. Merging the pull request by hand does the same. `updates/policy.json` says what may go in alone: nothing, fixes, or also small new versions. Neither Core nor the server holds a key to this repository.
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
| k3s | Restarts the whole server, and brings Traefik and CoreDNS along | One minor version at a time, over SSH |
| Major versions of PostgreSQL | Need a dump and a restore | Not offered |

## Adding an app

Write its exact version in the manifest and add a line to `IMAGES` or `CHARTS` in `updates/check.py`. `tests/updates-test.py` fails if the two do not match.
