"""Releases the updates that were merged to develop, and undoes them if a public address stops answering.

GitHub Actions runs it after the merge of an `update/` branch. Anything else waiting in develop is left
for a person to release.
"""
import http.client
import re
import sys
import time

from check import REPO, run

# What each address answers to a stranger while all is well. The streaming server has a test of its own.
ADDRESSES = {
    "core.lab.mateuseap.com/login": 200, "core.lab.mateuseap.com/": 302, "argo.lab.mateuseap.com/": 302,
    "grafana.lab.mateuseap.com/login": 200, "9router.lab.mateuseap.com/api/health": 200, "chesskernel.lab.mateuseap.com/": 200,
    "pixelhub.lab.mateuseap.com/": 200, "bichos.lab.mateuseap.com/": 200, "homelab.mateuseap.com/": 200,
    "originlabs.lab.mateuseap.com/": 200, "drop.lab.mateuseap.com/": 200, "designsystem.lab.mateuseap.com/": 200, "staging.capoaberto.com.br/": 200, "capoaberto.com.br/": 200,
}
EVERY, WATCH, BROKEN = 20, 12 * 60, 4 * 60  # ArgoCD looks every 3 minutes, and a restart takes less than 4


def answers(address):
    host, path = address.split("/", 1)
    try:
        conn = http.client.HTTPSConnection(host, timeout=10)
        conn.request("GET", "/" + path, headers={"User-Agent": "homelab-updates"})
        return conn.getresponse().status == ADDRESSES[address]
    except OSError:
        return False


def merged(log):
    """The merges waiting in develop, or None if one of them is work of a person."""
    found = [re.fullmatch(r"(\w+) Merge pull request #(\d+) from [\w-]+/(?:update|change|undo)/([\w-]+)", line) for line in log.splitlines()]
    return [m.groups() for m in found] if all(found) else None


def to_main(title, changes):
    url = run("gh", "pr", "create", "--base", "main", "--head", "develop", "--title", title, "--assignee", REPO.split("/")[0],
              "--body", "#### Changes made\n\n" + changes).stdout.strip()
    run("gh", "pr", "merge", url, "--merge")
    print(title, url, flush=True)


def broken(was_up, clock=time.monotonic, sleep=time.sleep, probe=answers):
    """The first address that stays down, or None at the end of the watch."""
    start, down = clock(), {}
    while clock() - start < WATCH:
        for address in was_up:
            if probe(address):
                down.pop(address, None)
            elif clock() - down.setdefault(address, clock()) >= BROKEN:
                return address
        sleep(EVERY)
    return None


def main():
    run("git", "fetch", "-q", "origin", "main", "develop")
    waiting = merged(run("git", "log", "--first-parent", "--format=%h %s", "origin/main..origin/develop").stdout)
    if waiting is None:
        sys.exit("develop has other work waiting, so this update was not released. Open the release pull request by hand.")
    if not waiting:
        return print("already released")
    titles = {number: run("gh", "pr", "view", number, "--json", "title", "--jq", ".title").stdout.strip() for _, number, _ in waiting}
    names = ", ".join(t.removeprefix("chore: update ").replace(" to ", " ") for t in titles.values())
    was_up = [a for a in ADDRESSES if answers(a)]
    to_main(f"release: {names}"[:120], "".join(f"- {t.removeprefix('chore: ').capitalize()} (https://github.com/{REPO}/pull/{n})\n" for n, t in titles.items()))
    lost = broken(was_up)
    if not lost:
        return print("every address still answers")

    branch = f"undo/{waiting[0][2]}"
    run("git", "switch", "-qC", branch, "origin/develop")
    for commit, *_ in waiting:
        run("git", "revert", "--no-commit", "-m", "1", commit)
    run("git", "commit", "-qm", f"revert: {names}")
    run("git", "push", "-qf", "origin", branch)
    why = f"- Undo {names}: {lost} stopped answering after the update.\n"
    url = run("gh", "pr", "create", "--base", "develop", "--head", branch, "--title", f"revert: {names}"[:120], "--assignee", REPO.split("/")[0],
              "--body", "#### Changes made\n\n" + why).stdout.strip()
    run("gh", "pr", "merge", url, "--merge")
    to_main(f"release: undo {names}"[:120], why.rstrip() + f" ({url})\n")
    sys.exit(f"Undone: {lost} stopped answering after the update.")


if __name__ == "__main__":
    main()
