# Control plane: decisions

1. **ops is separate from Core.** Core may be opened by guests and its pod has no credential. What changes things lives in another pod, on another path, that only answers the owner.
2. **An agent on the host, not a privileged pod.** Cleaning images, updating packages and reading the library need the host. A systemd service keeps working when the cluster does not, and there is no privileged container to escape from.
3. **Pull, not push.** The agent asks for work. No port, no inbound rule.
4. **The server has no GitHub credential.** A change of git is confirmed by the owner in GitHub's own form, already filled in by Core: one click. A workflow that lives in `main` validates it, tests, releases, watches and undoes. Git is what the server would be rebuilt from, so a compromised server must not be able to write there. A key that can push to this repository could also push a workflow that skips the validation. The first draft had such a key, and it was refused.
5. **The same for a new repository.** GitHub's form, filled in from a template. No token that creates repositories exists.
6. **The standard library.** `ops` and the agent are Python without dependencies, like the other small services of this repository. SQLite comes with it.
7. **Updates are never merged alone by default.** The policy is a file in git, changed from Core: never, fixes only, or everything that passed the tests.
8. **The host checks what `ops` already checked.** Both use `platform/ops/limits.py`. The agent does not trust the pod.
9. **One file per new app.** `apps/<name>/app.yaml`, a strict schema, and one chart that knows how things are done here. The apps that exist keep their hand-written manifests: moving them brings risk and no gain.
10. **Removing a file never destroys an app.** The ApplicationSet only creates and updates. Destroying is a separate step, after a last backup, and only for what Core created.
11. **Images follow `latest`, by the agent.** Pinning by digest would need a commit per deploy, and so a credential. The agent compares what runs with what the registry has and restarts the app. Kubernetes keeps the last ten deploys.
12. **k3s upgrades and restarts stay out of Core**, which goes down with them. The runbook has the way there and back.
