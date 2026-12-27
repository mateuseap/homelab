"""Does what a request asks for: change, tests, pull requests, release, and a look from outside. Undoes it if something stops answering.

    python3 changes/run.py              the request in the issue that started the workflow (changes.yml)
    python3 changes/run.py --automatic  the updates that updates/policy.json lets through without asking

What it is doing goes to requests/<id>.json in the branch `requests-status`, where the agent of the server reads it.
"""
import base64
import http.client
import json
import os
import re
import ssl
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "changes"), str(ROOT / "updates")]
import check  # noqa: E402
import fixes  # noqa: E402
import images  # noqa: E402
import release  # noqa: E402
from check import REPO, run  # noqa: E402
from plan import KINDS, plan  # noqa: E402
from tree import No  # noqa: E402

STATUS = "requests-status"
STEPS = {"check": "Checking the request", "build": "Repairing each app in its own repository, with its own tests", "test": "Testing the whole repository with it", "merge": "Joining it to the rest", "release": "Releasing it", "watch": "Watching the addresses from outside"}
WAIT = 12 * 60  # a certificate takes a minute or two, and ArgoCD looks every three

class Status:
    """What the page shows. Losing a line of it never stops the work."""

    def __init__(self, request, issue=None):
        run_id = os.environ.get("GITHUB_RUN_ID")
        self.said = {"id": request["id"], "kind": request["kind"], "state": "working", "steps": [], "pulls": [], "summary": None,
                     "issue": issue, "log": f"https://github.com/{REPO}/actions/runs/{run_id}" if run_id else None}
        self.sha = None

    def step(self, id):
        self.said["steps"].append({"id": id, "name": STEPS[id], "at": int(time.time())})
        self.tell()

    def tell(self, **more):
        self.said |= more
        print(json.dumps({k: self.said[k] for k in ("state", "summary")}), self.said["steps"][-1:], flush=True)
        path = f"repos/{REPO}/contents/requests/{self.said['id']}.json"
        args = ["gh", "api", "-X", "PUT", path, "-f", f"message=chore: request {self.said['id']}", "-f", f"branch={STATUS}", "-f", "content=" + base64.b64encode(json.dumps(self.said, indent=1).encode()).decode()]
        res = run(*args, *(["-f", f"sha={self.sha}"] if self.sha else []), "--jq", ".content.sha", ok=False)
        self.sha = res.stdout.strip() if res.returncode == 0 else self.sha

def read(body):
    """The request inside the text of the issue."""
    found = re.search(r"```json\n(.+?)\n```", (body or "").replace("\r\n", "\n"), re.S)
    try:
        request = json.loads(found[1])
        assert re.fullmatch(r"[a-z0-9]{8,16}", request["id"]) and isinstance(request["kind"], str)
        return request
    except (TypeError, ValueError, KeyError, AssertionError):
        return None

def update(request):
    """New versions, all in one change. Only the ones that were on the page: a newer one was not agreed to."""
    apps, before, book, names = request.get("versions", {}), check.last_report(), images.last_book(), []
    for key, version in sorted(apps.items()):
        if key not in check.IMAGES and key not in check.CHARTS:
            raise No(f"{key} is not updated from here.")
        item, change = check.look(key, before, key)
        if item["newest"] != version:
            raise No(f"{item['name']} has {item['newest'] or 'no answer'} now, and you asked for {version}. Look for updates again.")
        if not change:
            raise No(f"{item['name']} is already at {version}.")
        if images.gate(item, item["asks"], book)["state"] != "ready":
            raise No(f"{item['name']} {version} has more known vulnerabilities than what runs here, or nobody read it yet. It waits for its repair.")
        change()
        names.append(f"{item['name']} {version}")
    if not names:
        raise No("Nothing was chosen.")
    return {"title": "update " + ", ".join(names), "notes": [], "up": [], "down": []}

def repair(request, status):
    """({app: whether it was repaired}, {app that runs a fixed image: the one it goes to})"""
    here, tags, before = fixes.pins(ROOT), {}, {}
    for app in sorted(request.get("promote", [])):
        if not fixes.PINNED.get(app, {}).get("after"):
            raise No(f"{app} does not come after another one.")
        tags[app], why = fixes.promoted(app, here, run)
        if why:
            raise No(why)
    if not request.get("build"):
        return {}, tags
    for app in sorted(set(request["build"]) & set(fixes.PINNED)):
        if fixes.PINNED[app].get("after"):
            raise No(f"{app} only receives what already runs in {fixes.PINNED[app]['after']}.")
        if why := fixes.apart(app, here, run):
            raise No(why)
        before[app] = fixes.published(app, run, "branch=main")["id"]
    status.step("build")
    built = fixes.build(sorted(request["build"]), run, lambda done: status.tell(built=dict(done)))
    for app, old in before.items():
        if built[app] and (tag := fixes.new_tag(app, old, run)):
            tags[app] = tag
        else:
            built[app] = False
    status.tell(built=built)
    if not any(built.values()):
        raise No("None of the repairs worked, so nothing changed here. The logs are in each repository.")
    return built, tags

def closed(host):
    """Why an address does not open yet, or None when it opens something, with a good certificate. A page that asks to sign in counts."""
    try:
        conn = http.client.HTTPSConnection(host, timeout=10)
        conn.request("GET", "/", headers={"User-Agent": "homelab-updates"})
        code = conn.getresponse().status
        return f"it answers {code}" if code in (404, 500, 502, 503, 504) else None
    except ssl.SSLCertVerificationError as e:
        return f"certificate: {e.verify_message}"
    except (OSError, http.client.HTTPException) as e:
        return str(e) or type(e).__name__

def watch(up, others, clock=time.monotonic, sleep=time.sleep, new=closed, old=release.answers):
    """(which new addresses never opened, and why, which old one went down). Ends as soon as all is well for two minutes."""
    start, down, well, missing = clock(), {}, None, {}
    while clock() - start < WAIT:
        was, missing = missing, {h: why for h in up if (why := new(h))}
        if missing != was:
            print(int(clock() - start), "s", missing or "all open", flush=True)
        for address in others:
            if old(address):
                down.pop(address, None)
            elif clock() - down.setdefault(address, clock()) >= release.BROKEN:
                return missing, address
        if missing or down:
            well = None
        else:
            well = well if well is not None else clock()
            # Without a new address to wait for, ArgoCD has to have had the time to apply it.
            if clock() - well >= 120 and (up or clock() - start >= 4 * 60):
                return {}, None
        sleep(release.EVERY)
    return missing, None

def pull(branch, title, body, base="develop"):
    made = run("gh", "pr", "create", "--base", base, "--head", branch, "--title", title[:120], "--body", "#### Changes made\n\n" + body, "--assignee", REPO.split("/")[0], ok=False)
    url = made.stdout.strip()
    if made.returncode:  # somebody is releasing at the same moment: theirs carries this change too
        if not re.search("already exists|No commits between", made.stderr):
            raise RuntimeError(f"gh pr create: {made.stderr.strip()}")
        url = run("gh", "pr", "list", "--state", "all", "--base", base, "--head", branch, "--limit", "1", "--json", "url", "--jq", ".[0].url").stdout.strip()
    for left in (2, 1, 0):  # GitHub refuses while the other branch is still moving
        if run("gh", "pr", "merge", url, "--merge", ok=not left).returncode == 0:
            return url
        time.sleep(5)

def perform(request, issue=None, watch=watch):
    status = Status(request, issue)
    try:
        status.step("check")
        if request["kind"] == "look":
            run("gh", "workflow", "run", "updates.yml")
            status.tell(state="done", summary="The whole round started: new versions, and what is known about each of them. The page changes in about 15 minutes")
            return status.said
        run("git", "fetch", "-q", "origin", "main", "develop")
        if release.merged(run("git", "log", "--first-parent", "--format=%h %s", "origin/main..origin/develop").stdout) is None:
            raise No("There is other work waiting in develop. Release it first, then ask again.")
        built, tags = {}, {}
        if request["kind"] == "fix":
            run("git", "checkout", "-qf", "--detach", "origin/develop")
            built, tags = repair(request, status)
        if request["kind"] == "fix" and not request.get("versions") and not tags:
            status.tell(state="done", summary="Repaired: " + ", ".join(sorted(a for a, good in built.items() if good)))
            return status.said
        branch = f"change/{request['id']}"
        run("git", "switch", "-qC", branch, "origin/develop")
        if request["kind"] in ("update", "fix"):
            said = update(request) if request.get("versions") or not tags else {"title": "", "notes": [], "up": [], "down": []}
            for app, tag in tags.items():
                fixes.move(ROOT, app, tag)
            if tags:
                said["title"] += (", and " if said["title"] else "") + "deploy the repaired " + ", ".join(sorted(tags))
        elif request["kind"] in KINDS:
            tree, said = plan(ROOT, request)
            tree.save()
            run("python3", "-B", "platform/dashboards/build.py")  # a project gets its page in Grafana, and loses it
        else:
            raise No("I do not know how to do this.")
        status.step("test")
        tests = run("bash", "tests/all.sh", ok=False)
        if tests.returncode:
            raise No("The tests refused it: " + (tests.stderr or tests.stdout).strip()[-400:])
        title = ("chore: " if request["kind"] != "app-create" else "feat: ") + said["title"]
        run("git", "add", "-A", "--", "apps", "argocd", "platform", "updates/release.py", "updates/policy.json", "agent/images.env", "charts", "README.md", "docs")
        run("git", "commit", "-qm", title[:200])
        status.step("merge")
        run("git", "push", "-qf", "origin", branch)
        asked = f"- {said['title'][0].upper() + said['title'][1:]}, asked for from Core" + (f" in #{issue}" if issue else ", as the update policy allows") + ".\n"
        first = pull(branch, title, asked + "".join(f"- {n}\n" for n in said["notes"]))
        status.tell(pulls=[first])
        status.step("release")
        others = [a for a in release.ADDRESSES if release.answers(a) and a.split("/")[0] not in said["down"]]
        second = pull("develop", f"release: {said['title']}", f"- {said['title'][0].upper() + said['title'][1:]} ({first})\n", "main")
        status.tell(pulls=[first, second], released=run("gh", "pr", "view", second, "--json", "mergeCommit", "--jq", ".mergeCommit.oid").stdout.strip())
        status.step("watch")
        missing, lost = watch(said["up"], others)
        slow = ", ".join(f"{h} did not open ({why})" for h, why in missing.items())
        if lost or missing and request["kind"] != "app-create":
            why = f"{lost} stopped answering" if lost else slow
            urls = undo(request["id"], said["title"], why)
            status.tell(state="undone", summary=f"Undone: {why}.", pulls=[first, second, *urls])
        elif missing:
            status.tell(state="late", summary=f"It is released, but {slow}. It may still open.")
        else:
            status.tell(state="done", summary="Done: " + said["title"])
        if request.get("versions") and not lost:  # their own pull requests have nothing left to do
            for key in request["versions"]:
                run("gh", "pr", "close", f"update/{key}", "--comment", f"Applied in {first}", "--delete-branch", ok=False)
            run("git", "fetch", "-q", "origin", "develop")
            run("git", "switch", "-q", "--detach", "origin/develop")
            run("python3", "-B", "updates/check.py", "--propose", ok=False)  # what is offered from now on
        run("git", "push", "-q", "origin", "--delete", branch, ok=False)
    except (No, fixes.NoKey) as e:
        status.tell(state="refused", summary=str(e))
    except Exception as e:
        status.tell(state="failed", summary=f"Stopped by an error: {str(e)[-300:]}")
        raise
    finally:
        run("git", "checkout", "-qf", "--detach", "origin/develop", ok=False)
        if issue:
            run("gh", "issue", "close", str(issue), "--comment", status.said["summary"] or "Stopped.", ok=False)
    return status.said

def undo(id, title, why):
    run("git", "fetch", "-q", "origin", "main", "develop")
    run("git", "switch", "-qC", f"undo/{id}", "origin/develop")
    run("git", "revert", "--no-edit", "-m", "1", "HEAD")
    run("git", "commit", "-q", "--amend", "-m", f"revert: {title}"[:200])
    run("git", "push", "-qf", "origin", f"undo/{id}")
    first = pull(f"undo/{id}", f"revert: {title}", f"- Undo: {why} after the change.\n")
    return [first, pull("develop", f"release: undo {title}", f"- Undo: {why} after the change ({first})\n", "main")]

def automatic():
    """Updates that rested, passed the tests, and are inside what the policy allows."""
    level = json.loads((ROOT / "updates/policy.json").read_text())["automatic"]
    items = json.loads((ROOT / "updates.json").read_text())["items"]
    small = lambda i: re.split(r"[.-]", i["pinned"])[:2] == re.split(r"[.-]", i["newest"])[:2]
    chosen = {i["id"]: i["newest"] for i in items if i["state"] == "ready" and (level == "all" or level == "fixes" and small(i))}
    if not chosen:
        return print("nothing to apply without asking")
    perform({"id": f"auto{int(time.time())}", "kind": "update", "versions": chosen})

def main():
    if "--automatic" in sys.argv:
        return automatic()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    issue, owner = event["issue"], event["repository"]["owner"]["login"]
    if issue["user"]["login"] != owner or event["sender"]["login"] != owner:
        sys.exit("Only the owner asks for changes.")
    if request := read(issue["body"]):
        perform(request, issue["number"])
    else:
        run("gh", "issue", "close", str(issue["number"]), "--comment", "This is not a request that Core wrote.")

if __name__ == "__main__":
    main()
