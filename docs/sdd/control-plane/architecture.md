# Control plane: architecture

```mermaid
flowchart LR
    owner(["Owner's browser"]) -->|Google gate| core["<b>Core</b><br/>pages, read-only"]
    owner -->|"/api/ops, owner only"| ops["<b>ops</b><br/>schedule, history,<br/>live progress"]
    ops -->|"watches, read-only"| k8s["Kubernetes API"]
    agent["<b>agent</b><br/>systemd, on the host<br/>fixed list of routines"] -->|"asks for work,<br/>reports progress"| ops
    agent -->|"cleans, backs up, scans"| host["Server"]
    owner -->|"confirms the change<br/>in a filled form"| gh["GitHub<br/>homelab"]
    gh -->|"Action: validate, test,<br/>PR, release, watch, undo"| gh
    agent -.->|"reads how it goes"| gh
    argo["ArgoCD"] -->|main| gh
    argo --> k8s
```

| Piece | Where | May do | May not do |
|-------|-------|--------|------------|
| Core | `apps/core`, own repository | Serve pages, read public state | Write anything |
| ops | `platform/ops`, Python standard library | Keep schedule and history, read the cluster | Read secrets, change the cluster, reach the internet |
| agent | `agent/`, systemd service on the host | Run the routines written in this repository, with parameters inside their limits | Run a command that came from the network |
| `changes.yml` | GitHub Actions, in `main` | Turn a confirmed change into manifests, test, release, undo | Accept a change from anyone but the owner, or outside the folders it knows |

## Why the agent asks, and nobody calls it

The agent runs as root, so it listens on no port. It asks `ops` for work, and the answer is the name of a routine and a few bounded values, which it checks again. A compromised `ops` pod could at worst run a cleaning at a bad time.

The agent's code comes from `main` of this repository, like everything ArgoCD applies. Whoever can write there already controls the cluster, so this adds no new power.

## Two kinds of work

- **Routine**: happens on the server. Preview lists what would change, run does it, both report steps, and the result says how much space came back.
- **Change**: changes git. The agent works out the result on its copy of the repository and Core shows it: files, consequences, and what is left for the owner to do, such as a DNS record. The owner confirms in GitHub's own form, which Core opens filled in. An Action does the same calculation again, runs the tests, opens and merges the pull requests, watches the public addresses and undoes everything if one stops answering. ArgoCD does the rest, and the agent checks the result from outside.

Both share one history and one live timeline.

## Where the state lives

| State | Place | If it is lost |
|-------|-------|---------------|
| What runs, and at which address | git | - |
| Schedule and history | SQLite, volume of `ops` | Routines go back to the defaults of the catalogue |
| Facts (library, disk, vulnerabilities) | SQLite, last value only | The agent sends them again |
