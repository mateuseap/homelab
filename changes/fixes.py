"""How the known vulnerabilities of each image that runs here go away.

Ours are repaired in their own repositories (.github/workflows/repair.yml): packages, tests, a new image on a base of today.
The others are repaired by us, without waiting for their projects (updates/safe.py), and the owner puts the repaired one to work from Core (agent/repairs.py).
Media Guard is ours and never leaves the server, so it is built again there, from the same button.
The ones of PINNED run a fixed image instead of the latest one. After the repair, a pull request here moves them to the new image, and its revert is the way back.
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
KEYS = {OWNER: "REBUILD_TOKEN", "originlabsbr": "REBUILD_TOKEN_ORIGINLABS"}  # a key of GitHub covers one owner
# By their folder in apps/, which is their namespace too. One with `after` is never built: it receives what already runs in the other one.
PINNED = {
    "originlabs-landing": {"repo": "originlabsbr/originlabs-landing", "publish": "ci.yml"},
    "halora": {"repo": "originlabsbr/halora", "publish": "publish-site.yml"},
    "capoaberto-staging": {"repo": "originlabsbr/capoaberto", "publish": "images.yml"},
    "capoaberto": {"repo": "originlabsbr/capoaberto", "publish": "images.yml", "after": "capoaberto-staging"},
}
IMAGE = re.compile(r"(\bimage: ghcr\.io/originlabsbr/[\w-]+):([\w.-]+)")
MADE = re.compile(r"([0-9a-f]{40})-(\d+)")  # the commit and the run that published it: only a repair puts this one to work
ORG = {"bemcasado", "halden", "halden-landing", "licitacao-na-mao"}  # products of Origin Labs that follow their latest image: their repositories are in the organization
PRIVATE = {"bemcasado", "core", "drop", "halden", "licitacao-na-mao", "sotto", "tcc"}  # they have fix.yml too, and only the public ones can be looked at from here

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

def pins(root):
    """The version that each app of PINNED asks for."""
    return {app: found[2] for app in PINNED for path in sorted(Path(root, "apps", app).glob("*.yaml")) if (found := IMAGE.search(path.read_text()))}

def move(root, app, tag):
    """Every image of the app goes to this version."""
    for path in Path(root, "apps", app).glob("*.yaml"):
        path.write_text(IMAGE.sub(rf"\1:{tag}", path.read_text()))

def way(found, report, book, listed, projects=(), able=able, refused={}, pins={}):
    """What takes the vulnerabilities out of one image. `report` is updates.json, `book` is safe.json, `listed` what the server gives, and `pins` what PINNED asks for."""
    image = found["image"]
    name, tag = bare(image), (re.search(r":([\w.-]+)(@|$)", image) or [None, ""])[1]
    if app := next((a for a in PINNED if a in found["apps"] and name.startswith("ghcr.io/originlabsbr/")), None):  # one that waits for another comes after it in the list
        if first := PINNED[app].get("after"):
            return {"how": "promote" if MADE.fullmatch(pins.get(first, "")) and pins[first] != pins.get(app) else "after", "id": app}
        return {"how": "code" if found.get("left") and found["left"] == found["fixable"] else "build", "id": app}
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

def repository(app):
    return PINNED[app]["repo"] if app in PINNED else f"{'originlabsbr' if app in ORG else OWNER}/{app}"

def asker(app, run):
    """Asks GitHub about the workflows of one repository, with the key of its owner. The key can start workflows and nothing else."""
    token, path = os.environ.get(KEYS[repository(app).split("/")[0]]), f"repos/{repository(app)}/actions/workflows/"
    if not token:
        raise NoKey("GitHub has no key to start the repairs yet. Core shows how to make it, once.")
    def ask(what, *args):
        try:
            return run("gh", "api", *args, path + what, env={**os.environ, "GH_TOKEN": token})
        except RuntimeError as e:
            if "HTTP 401" in str(e):
                raise NoKey("The key that starts the repairs is not valid any more. Make a new one and keep it under the same name.") from None
            raise
    return ask

def published(app, run, which):
    """The newest image that was published, as its run tells it, or None."""
    found = json.loads(asker(app, run)(f"{PINNED[app]['publish']}/runs?status=success&per_page=1&{which}").stdout)["workflow_runs"]
    return found[0] if found else None

def apart(app, pins, run):
    """Why a repair of this app would carry other work with it, or None. What runs, here and in the one that comes after, has to have the last release of a person.
    A merge of a repair starts no workflow by itself, so a run of a push is always of a person."""
    last = published(app, run, "branch=main&event=push")
    for a in (app, *(b for b, p in PINNED.items() if p.get("after") == app)):
        made, here = MADE.fullmatch(pins[a]), published(a, run, f"head_sha={pins[a][:40]}")
        if not last or not (made and int(made[2]) > last["id"] or here and here["head_commit"]["tree_id"] == last["head_commit"]["tree_id"]):
            return f"{a} does not run what is in the main branch of its repository. Release that first, and then ask again."

def new_tag(app, old, run):
    """The version that the repair published, or None when it published nothing."""
    now = published(app, run, "branch=main")
    return f"{now['head_sha']}-{now['id']}" if now and now["id"] > old else None

def promoted(app, pins, run):
    """(the version that runs before this app, why it cannot come here)"""
    tag, here = pins[PINNED[app]["after"]], pins[app]
    if not (made := MADE.fullmatch(tag)) or tag == here:
        return None, f"There is no repaired version waiting for {app}. Look at the page again."
    if mine := MADE.fullmatch(here):
        since = int(mine[2])
    elif here[:40] == made[1]:
        since = 0  # the same code: only its image was built again
    else:
        since = (published(app, run, f"head_sha={here[:40]}") or {"id": int(made[2])})["id"]
    if since >= int(made[2]):
        return None, f"{app} received something newer than this repair. Ask for a new one."
    return tag, None

def build(apps, run, tell, clock=time.time, sleep=time.sleep, minutes=45):
    """Presses the button of each repository, all at the same time, and waits."""
    asks = {a: asker(a, run) for a in apps}
    newest = lambda a: next(iter(json.loads(asks[a]("fix.yml/runs?event=workflow_dispatch&per_page=1").stdout)["workflow_runs"]), None)
    last, built = {}, {}
    for a in apps:
        try:
            last[a] = newest(a)
            asks[a]("fix.yml/dispatches", "-X", "POST", "-f", "ref=main")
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
