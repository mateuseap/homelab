# Control plane: decisions

1. **ops is separate from Core.** Core may be opened by guests and its pod has no credential. What changes things lives in another pod, on another path, that only answers the owner.
2. **An agent on the host, not a privileged pod.** Cleaning images, updating packages and reading the library need the host. A systemd service keeps working when the cluster does not, and there is no privileged container to escape from.
3. **Pull, not push.** The agent asks for work. No port, no inbound rule.
4. **Requests travel as git branches.** The write key of the repository stays on the host, readable by root only. Root there already controls the cluster, so the key adds no power. `ops` has no GitHub credential.
5. **Creating a repository keeps one click on GitHub.** GitHub only lets a token create repositories if it may administer all of them, deletion included. Core opens GitHub's own form, already filled in from a template, and follows from there. No such token exists anywhere.
6. **The standard library.** `ops` and the agent are Python without dependencies, like the other small services of this repository. SQLite comes with it.
7. **Updates are never merged alone by default.** The policy can be changed in Core, per level (fixes only, or new features too).
