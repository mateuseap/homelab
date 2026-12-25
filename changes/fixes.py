"""How the known vulnerabilities of each image that runs here go away.

Ours are repaired in their own repositories (.github/workflows/repair.yml): packages, tests, a new image on a base of today.
The others are replaced by what their projects published: a newer version, or the same one built again.
Used by the agent, to say what can be done, and by run.py, to do it.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

OWNER = "mateuseap"
PARTS = re.compile(r"-(server|client|api|web|site)$")
PRIVATE = {"core", "sotto", "tcc"}  # they have fix.yml too, and only the public ones can be looked at from here
# Images that arrive inside a chart, or with the cluster itself.
INSIDE = {"grafana/loki": "loki", "grafana/alloy": "alloy", "grafana/grafana": "monitoring", "prometheus/": "monitoring", "prometheus-operator/": "monitoring", "kiwigrid/": "monitoring", "kube-state-metrics/": "monitoring",
          "jetstack/": "cert-manager", "sealed-secrets": "sealed-secrets", "rancher/": "k3s", "argoproj/": "argocd", "public.ecr.aws/docker/library/redis": "argocd", "decolua/9router": "9router"}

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

def way(found, report, images, projects=(), able=able):
    """What takes the vulnerabilities out of one image. `report` is updates.json, `images` the ones that check.py follows."""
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
    key = next((k for part, k in INSIDE.items() if part in image), None) or next((k for k, i in images.items() if bare(i[2]) == name), None)
    item = report.get(key)
    if not item:
        return {"how": "wait"}
    if item["state"] in ("ready", "resting"):
        return {"how": "update", "id": key, "name": item["name"], "to": item["newest"]}
    if item.get("rebuilt"):
        return {"how": "again", "id": key, "name": item["name"], "to": item["newest"]}
    return {"how": "hand" if item["state"] == "hand" and item["newest"] != item.get("pinned") else "wait", "id": key, "name": item["name"], "to": item["newest"]}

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
