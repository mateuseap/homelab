"""Which images of other projects run here, and what was repaired in each of them.

    python3 updates/images.py read    reads every image, and writes in todo.json the ones that need a repair (updates.yml)
    python3 updates/images.py keep    writes what the repairs gave in the book, safe.json, in the branch `updates-status`

An image counts here when something in this repository asks for it: a manifest, a chart, the streaming server, ArgoCD or k3s.
The versions that are waiting to be installed are read and repaired as well, before anybody says yes to them.
Nothing here reaches the server: the owner puts the repaired ones to work from Core (agent/repairs.py).
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check

ROOT = check.ROOT
BOOK = "safe.json"
K3S = "v1.36.8+k3s1"  # what the server runs. It is updated by hand, and this line with it
OURS = re.compile(r"ghcr\.io/(mateuseap|originlabsbr)/|local/")

def key(image):
    """The name of an image inside the list, where only some characters fit. platform/safe/policy.yaml does the same."""
    return re.sub(r"[/:@]", "_", image)

def short(image):
    """The image as a person reads it, and as the scan of the server names it."""
    return image.split("@")[0].removeprefix("docker.io/").removeprefix("library/")

# What asks for which image.

def charts():
    """Each chart of ArgoCD, with the application that uses it."""
    files = sorted(str(f) for f in (ROOT / "argocd").glob("platform-*.yaml"))
    text = subprocess.run(["yq", "-o=json", "-I0", ".", *files], capture_output=True, text=True, check=True).stdout
    for app in map(json.loads, text.splitlines()):
        for source in app["spec"].get("sources") or [app["spec"]["source"]]:
            if "chart" in source:
                yield source["chart"], app, source

def drawn(app, source, version=None):
    """What a chart gives with our values, in the version that is written here or in another one."""
    helm = source.get("helm", {})
    args = ["helm", "template", helm.get("releaseName", app["metadata"]["name"]), source["chart"], "--repo", source["repoURL"], "--version", version or source["targetRevision"],
            "--namespace", app["spec"]["destination"]["namespace"], "--kube-version", K3S.split("+")[0], "--include-crds", "--skip-tests", "--values", "-"]
    for f in helm.get("valueFiles", []):
        args += ["--values", str(ROOT / f.removeprefix("$values/"))]
    res = subprocess.run(args, input=helm.get("values", ""), capture_output=True, text=True)
    if res.returncode or "kind:" not in res.stdout:
        raise RuntimeError(f"{source['chart']} {version or source['targetRevision']}: {res.stderr[-600:]}")
    return res.stdout

def named(text):
    """The images that a manifest asks for, and the ones that some programs start by themselves."""
    return re.findall(r"""(?m)^\s*(?:- )?image: ["']?([\w./-]+:[\w./:@-]+)["']?\s*$""", text) + re.findall(r"--(?:prometheus-config-reloader|acme-http01-solver-image)=([\w./:@-]+)", text)

def asked(id, version=None):
    """The images that an update brings, written as the pods ask for them. Without a version, the ones that run now."""
    if id in check.IMAGES:
        image, bare = check.IMAGES[id][2], lambda text: re.sub(r"^(image: |[A-Z0-9_]+=)", "", text)
        found = {(bare(m[1]), bare(m[0])) for f in check.files("image") for m in check.pin_of(image).finditer(f.read_text())}
        return sorted({f"{name}:{version}@{check.digest(image, version)}" if version else whole for name, whole in found})
    if id in check.CHARTS:
        app, source = next((a, s) for chart, a, s in charts() if chart == check.CHARTS[id][3])
        return sorted(set(named(drawn(app, source, version))))
    if id == "9router":
        return [f"decolua/9router@{check.digest('docker.io/decolua/9router', version)}"] if version else re.findall(r"decolua/9router@sha256:[0-9a-f]{64}", (ROOT / "apps/9router/deployment.yaml").read_text())
    if id == "argocd":
        version = version or check.look_by_hand(id)[0]
        return sorted(set(named(check.ask(f"https://raw.githubusercontent.com/argoproj/argo-cd/{version}/manifests/install.yaml").read().decode())))
    version = (version or K3S).replace("+", "%2B")
    names = check.ask(f"https://github.com/k3s-io/k3s/releases/download/{version}/k3s-images.txt").read().decode().split()
    return sorted(i.removeprefix("docker.io/") for i in names if "pause" not in i)  # that one only holds the network of a pod, and is not asked for by any

ALL = [*check.IMAGES, *check.CHARTS, *check.BY_HAND]

# The book: what is known about each image, and the one that takes its place.

def last_book():
    try:
        return json.load(check.ask(f"https://raw.githubusercontent.com/{check.REPO}/{check.STATUS}/{BOOK}"))["images"]
    except (urllib.error.HTTPError, ValueError, KeyError):
        return {}

def total(book, images):
    """Critical and high in these images once they are repaired. None while one of them was not read."""
    if any(i not in book for i in images):
        return None
    return [sum(book[i]["after"][n] for i in images) for n in (0, 1)]

def gate(item, asks, book):
    """An update is only offered when what it brings, repaired, has no more known vulnerabilities than what runs."""
    now, then = total(book, asked(item["id"])), total(book, asks)
    item = {**item, "safety": {"now": now, "then": then}}
    if then is None:
        return {**item, "state": "reading" if item["state"] != "hand" else "hand"}
    if now is not None and then > now:
        left = sorted({v["id"] for i in asks for v in book[i]["left"]})
        return {**item, "worse": True, "left": left[:12], "state": "held" if item["state"] != "hand" else "hand"}
    return item

# The daily round.

def read():
    import safe
    before, book = check.last_report(), last_book()
    def look(id):
        try:
            runs, item = asked(id), check.look(id, before, id)[0]
            return id, runs, item.get("asks", [])
        except Exception as e:  # one project down must not hide the others
            print(f"{id}: {type(e).__name__}: {e}")
            return id, [i for i, entry in book.items() if entry["id"] == id and entry.get("runs")], []
    with ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(look, ALL))
    whose = {i: (id, False) for id, _, asks in rows for i in asks} | {i: (id, True) for id, runs, _ in rows for i in runs}
    whose = {i: v for i, v in whose.items() if not OURS.match(i)}
    safe.lists()
    def one(image):
        old, (id, runs) = book.get(image) or {}, whose[image]
        given = old.get("given")
        if given and given.split("@")[1] in safe.FAILED:
            given = None
        try:
            found = safe.scan(given or image)
        except safe.CannotRepair as e:
            print(f"{image}: {str(e)[-300:]}")
            return image, old and {**old, "id": id, "runs": runs}, False
        tried = old.get("tried", []) if given else []  # what the last repair could not take out is not a reason for another one
        entry = {"id": id, "runs": runs, "given": given, "before": old["before"] if given else safe.count(found), "after": safe.count(found), "left": safe.left(found), "tried": tried, "at": int(time.time())}
        return image, entry, any(v["fixed"] and [v["id"], v["name"]] not in tried for v in found) or bool(found and not given and safe.bare(image) in safe.MOVED)
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(one, sorted(whose)))
    new = {image: entry for image, entry, _ in done if entry}
    todo = [image for image, entry, repair in done if repair]
    for image, entry in new.items():
        print(f"{entry['id']:14} {image.split('@')[0]:70} {entry['before']} {entry['after']} {'repair' if image in todo else ''}")
    Path("read.json").write_text(json.dumps(new))
    Path("todo.json").write_text(json.dumps(todo))

def keep(folder="repaired"):
    """Joins what was read with what was repaired, and publishes the book."""
    book = json.loads(Path("read.json").read_text())
    for file in Path(folder).rglob("*.json"):
        made = json.loads(file.read_text())
        image = made.pop("image")
        if image in book:  # one that could not be repaired says why, and what it had before stays
            book[image] |= made | ({"tried": [[v["id"], v["name"]] for v in made["left"]]} if made.get("given") else {})
    publish(BOOK, {"at": int(time.time()), "images": book}, "chore: update the book of repaired images")
    return book

def publish(name, value, message):
    """Writes a file in the branch that Core and the agent read."""
    file, text = f"repos/{check.REPO}/contents/{name}", json.dumps(value, indent=1) + "\n"
    (ROOT / name).write_text(text)
    sha = check.run("gh", "api", f"{file}?ref={check.STATUS}", "--jq", ".sha", ok=False)
    known = ["-f", f"sha={sha.stdout.strip()}"] if sha.returncode == 0 else []
    check.run("gh", "api", "-X", "PUT", file, "-f", f"message={message}", "-f", f"branch={check.STATUS}", *known, "-f", "content=" + base64.b64encode(text.encode()).decode(), "--silent")

if __name__ == "__main__":
    {"read": read, "keep": keep}[sys.argv[1]]()
