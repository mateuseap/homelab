"""How the known vulnerabilities of each image that runs here go away.

Ours are repaired in their own repositories (.github/workflows/repair.yml): packages, tests, a new image on a base of today.
The others are repaired by us, without waiting for their projects (updates/safe.py), and the owner puts the repaired one to work from Core (agent/repairs.py).
Media Guard is ours and never leaves the server, so it is built again there, from the same button.
Used by the agent, to say what can be done, and by run.py, to do what goes through GitHub.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "updates"))
import images  # noqa: E402

OWNER = "mateuseap"
PARTS = re.compile(r"-(server|client|api|web|site)$")
PRIVATE = {"bemcasado", "core", "halden", "sotto", "tcc"}  # they have fix.yml too, and only the public ones can be looked at from here

def bare(image):
    """docker.io/library/redis:7@sha256:... is redis."""
    return re.sub(r"^(docker\.io/|public\.ecr\.aws/docker/)?(library/)?", "", re.sub(r"(:[\w.-]+)?(@sha256:.*)?$", "", image))

def able(app):
    """Whether a repository of ours knows how to repair itself."""
    if app in PRIVATE:
        return True
    try:
        with urllib.request.urlopen(f"https://raw.githubusercontent.com/{OWNER}/{app}/main/.github/workflows/fix.yml", timeout=20):
            return True
    except urllib.error.HTTPError:
        return False

def way(found, report, book, listed, projects=(), able=able, refused={}):
    """What takes the vulnerabilities out of one image. `report` is updates.json, `book` is safe.json, and `listed` what the server gives."""
    image = found["image"]
    name, tag = bare(image), (re.search(r":([\w.-]+)(@|$)", image) or [None, ""])[1]
    if name.startswith((f"ghcr.io/{OWNER}/", "ghcr.io/originlabsbr/")):
        app = name.split("/")[-1]
        app = app if app in projects else PARTS.sub("", app)
        if tag != "latest":
            return {"how": "release", "id": app}  # it follows the releases of its own repository
        if found.get("left") and found["left"] == found["fixable"]:
            return {"how": "code", "id": app}  # it was repaired, and this is what stayed
        return {"how": "build" if able(app) else "setup", "id": app}
    if name.startswith("local/media-guard"):  # ours too, and built on the server itself
        return {"how": "here" if found["fixable"] and found.get("left") != found["fixable"] else "none", "id": "media-guard", "name": "Media Guard"}
    asked, entry = next(((k, e) for k, e in sorted(book.items(), key=lambda x: not x[1].get("runs")) if images.short(k) == images.short(image)), (None, None))
    if not entry:
        return {"how": "wait"}  # nobody read it yet
    item, given = report.get(entry["id"], {}), entry["given"]
    said = {"id": entry["id"], "name": item.get("name", entry["id"]), "after": entry["after"], "left": entry["left"][:12]}
    if given and (why := refused.get(given.split("@")[1])):
        return {**said, "how": "none", "why": f"The repaired one did not work here, so the one of its project came back. {why}"}
    if given and listed.get(images.key(asked)) != given:
        return {**said, "how": "patch"}
    if given and not found.get("repaired"):
        return {**said, "how": "soon"}  # it receives it the next time it starts
    if item.get("state") in ("ready", "resting") and item["safety"]["now"] and item["safety"]["then"] < item["safety"]["now"]:
        return {**said, "how": "update", "to": item["newest"]}
    return {**said, "how": "none", "why": entry.get("why") if not given else None}

class NoKey(Exception):
    pass

def build(apps, run, tell, clock=time.time, sleep=time.sleep, minutes=45):
    """Presses the button of each repository, all at the same time, and waits. The key can start workflows and nothing else."""
    token = os.environ.get("REBUILD_TOKEN")
    if apps and not token:
        raise NoKey("GitHub has no key to start the repairs yet. Core shows how to make it, once.")
    ask = lambda *args: run("gh", "api", *args, env={**os.environ, "GH_TOKEN": token})
    path = {a: f"repos/{OWNER}/{a}/actions/workflows/fix.yml" for a in apps}
    newest = lambda a: next(iter(json.loads(ask(f"{path[a]}/runs?event=workflow_dispatch&per_page=1").stdout)["workflow_runs"]), None)
    last, built = {}, {}
    for a in apps:
        try:
            last[a] = newest(a)
            ask("-X", "POST", f"{path[a]}/dispatches", "-f", "ref=main")
        except RuntimeError as e:  # one that is not ready does not stop the others
            print(f"{a}: {e}")
            built[a] = False
    left, start = set(apps) - set(built), clock()
    while left and clock() - start < minutes * 60:
        sleep(15)
        for a in sorted(left):
            now = newest(a)
            if now and now["id"] != (last[a] or {}).get("id") and now["status"] == "completed":
                built[a] = now["conclusion"] == "success"
                left.discard(a)
                tell(built)
    return {**built, **dict.fromkeys(left, False)}
