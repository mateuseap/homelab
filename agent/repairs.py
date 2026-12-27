"""Puts repaired images to work: the ones that the owner chose in Core, and no other.

The robot repairs and tries the images of other projects every day (updates/safe.py), and writes in a book what came out.
Nothing of that reaches the server by itself. A click in Core writes, in the ConfigMap kube-system/safe-images, which
repaired image is given for which, and Kubernetes gives it to every pod that starts (platform/safe/policy.yaml).
Then each app starts again, one at a time, and goes back to the image of its project if it does not work.
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import facts
import tasks
from agent import HOME, Failed, kubectl, sh, task, text
from tasks import many

sys.path.append(str(HOME.parent / "updates"))
import images  # noqa: E402

SAFE = "ghcr.io/mateuseap/safe:"
GIVEN = re.compile(re.escape(SAFE) + r"[\w.-]+@sha256:[0-9a-f]{64}")  # the book comes from outside, so nothing else is taken from it
MARK = "homelab.mateuseap.com/refused"  # the policy reads it in the namespace
REFUSED = Path("/var/lib/homelab-agent/refused.json")
LAST = {"argocd": 1, "kube-system": 2, "9router": 3}  # what the others need goes at the end
PATIENCE = 6 * 60
NOTES = {"jellyfin": "Jellyfin only starts again when nobody is watching.", "argocd": "New deploys wait a minute while ArgoCD starts again. The apps keep running.",
         "9router": "Whoever uses 9Router loses the answer in progress, and can ask again a minute later.", "k3s": "The addresses of everything may fail for some seconds while the entrance of the server starts again.",
         "media-guard": "Media Guard is built again on the server, with the packages of today, and that takes some minutes. Downloads that end in the meantime wait for it."}

# Which repaired image is given for which.

def listing():
    """What the cluster gives for each image that is asked for."""
    got = json.loads(sh("k3s", "kubectl", "-n", "kube-system", "get", "configmap", "safe-images", "--ignore-not-found", "-o", "json") or "{}")
    return got.get("data") or {}

def put(listed):
    wanted = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "safe-images", "namespace": "kube-system"}, "data": listed}
    sh("k3s", "kubectl", "apply", "--server-side", "--force-conflicts", "--field-manager=homelab-agent", "-f", "-", input=json.dumps(wanted))

def refused():
    return json.loads(REFUSED.read_text()) if REFUSED.exists() else {}

def given(image):
    """The repaired one for an image that the server itself starts, outside Kubernetes."""
    return listing().get(images.key(image), image)

def waiting(ids, book):
    """What a click on these puts to work: {the image that is asked for: the repaired one}."""
    listed, no = listing(), refused()
    return {i: e["given"] for i, e in book.items() if e["id"] in ids and e.get("runs") and GIVEN.fullmatch(e["given"] or "") and e["given"].split("@")[1] not in no and listed.get(images.key(i)) != e["given"]}

def prepare():
    """A version that waits to be installed is put in the list, so that it is born repaired. Nobody runs it yet, so nothing changes here: what runs waits for its click."""
    if not (book := images.last_book()):
        return
    pods = [w["spec"]["template"]["spec"] for w in workloads()] + [c["spec"]["jobTemplate"]["spec"]["template"]["spec"] for c in kubectl("get", "cronjobs", "-A")["items"]]
    here, listed = {c["image"] for p in pods for c in boxes(p)} | set(streaming_asks().values()), listing()
    known = {images.key(i) for i in {*book, *here}}
    wanted = {k: v for k, v in listed.items() if k in known} | {images.key(i): e["given"] for i, e in book.items() if not e.get("runs") and i not in here and GIVEN.fullmatch(e.get("given") or "")}
    if wanted != listed:
        put(wanted)

facts.EVERY.append((3600, prepare))

# Who asks for them, and whether each one works.

def boxes(spec):
    return spec.get("initContainers", []) + spec["containers"]

def workloads():
    return kubectl("get", "deployments,statefulsets,daemonsets", "-A")["items"]

def streaming_asks():
    """The apps of the streaming server run outside Kubernetes, and follow this list with an update of their own, which has a way back."""
    return kubectl("-n", "media", "get", "configmap", "images").get("data", {})

def pods_of(w, pods):
    return [p for p in pods if p["metadata"]["namespace"] == w["ns"] and not p["metadata"].get("deletionTimestamp") and p["status"].get("phase") != "Succeeded"
            and w["labels"].items() <= p["metadata"].get("labels", {}).items()]

def asking(new):
    """The apps that ask for one of these images, with what each container should run. What the others need goes at the end."""
    listed, out = listing() | {images.key(i): safe for i, safe in new.items()}, []
    marks = {n["metadata"]["name"]: n["metadata"].get("annotations", {}).get(MARK, "") for n in kubectl("get", "namespaces")["items"]}
    for w in workloads():
        ns, asks = w["metadata"]["namespace"], {c["name"]: c["image"] for c in boxes(w["spec"]["template"]["spec"])}
        gives = lambda i: safe if (safe := listed.get(images.key(i))) and safe.split("@")[1] not in marks[ns] else i
        mine = {i: new[i] for i in asks.values() if i in new and gives(i) == new[i]}
        on = w["spec"].get("replicas", w.get("status", {}).get("desiredNumberScheduled", 1))  # one that is off receives it when it comes back
        if mine and on and (labels := w["spec"]["selector"].get("matchLabels")):
            name = w["metadata"]["name"]
            out.append({"kind": w["kind"].lower(), "ns": ns, "name": name, "title": name if name == ns else f"{name} ({ns})", "labels": labels, "asks": asks, "wants": {c: gives(i) for c, i in asks.items()}, "new": mine})
    return sorted(out, key=lambda w: (LAST.get(w["ns"], 0), w["ns"], w["name"]))

def late(w, pods):
    """What the pods of an app should be running and are not."""
    has = [(w["wants"].get(c["name"]), c["image"]) for p in pods_of(w, pods) for c in boxes(p["spec"])]
    return sorted({want for want, now in has if want and want != now and (want.startswith(SAFE) or now.startswith(SAFE))})

def pods_in(ns):
    return kubectl("-n", ns, "get", "pods")["items"]

def start(w):
    """A new pod asks again for its image, and receives the one of the list. Some of these belong to a program that would undo a change in them, so only the pod goes."""
    if w["kind"] == "deployment":
        return sh("k3s", "kubectl", "-n", w["ns"], "rollout", "restart", f"deployment/{w['name']}")
    names = [p["metadata"]["name"] for p in pods_of(w, pods_in(w["ns"]))]
    sh("k3s", "kubectl", "-n", w["ns"], "delete", "pod", *names, "--timeout=120s", timeout=150)

def ready(w):
    """Why it is not up yet with what it should run. None when it is."""
    pods = pods_of(w, pods_in(w["ns"]))
    if not pods or late(w, pods):
        return "it did not start"
    states = [s for p in pods for s in p["status"].get("containerStatuses", []) + p["status"].get("initContainerStatuses", [])]
    stuck = next((x for s in states for x in (s["state"].get("waiting"), s.get("lastState", {}).get("terminated")) if x and not s["ready"]), None)
    if all(s["ready"] for p in pods for s in p["status"].get("containerStatuses", [{"ready": False}])):
        return None
    return (stuck or {}).get("message") or (stuck or {}).get("reason") or "it is not ready"

def answering():
    return {h["host"] for h in facts.addresses()["hosts"] if h["status"] and h["status"] < 500}

def works(w, open_before):
    """Waits until it is up and every address that answered still does. Gives the reason when the time is over."""
    until, why = time.monotonic() + PATIENCE, "it did not start"
    while time.monotonic() < until:
        time.sleep(5)
        if why := ready(w):
            continue
        if lost := open_before - answering():
            why = f"{', '.join(sorted(lost))} stopped answering"
            continue
        return None
    return why

def go_back(w, why):
    """The one of its project returns, and this repaired one is not given in this place again."""
    bad = sorted({safe.split("@")[1] for safe in w["new"].values()})
    REFUSED.write_text(json.dumps({**refused(), **dict.fromkeys(bad, why[:200])}, indent=1))
    mark = kubectl("get", "namespace", w["ns"])["metadata"].get("annotations", {}).get(MARK, "")
    sh("k3s", "kubectl", "annotate", "namespace", w["ns"], f"{MARK}={' '.join([*mark.split(), *bad])}", "--overwrite")
    w = {**w, "wants": {c: w["asks"][c] if safe in w["new"].values() else safe for c, safe in w["wants"].items()}}
    start(w)
    return works(w, set())

def move(job, new):
    """Puts these to work, one app at a time: {the image that is asked for: the repaired one}. Gives a row for each app that asks for one of them, and leaves in `new` only what arrived."""
    rows, open_before, todo = [], answering(), asking(new)
    row = lambda w, detail, state="ok": rows.append({"name": w["title"], "detail": detail[:200], "state": state})
    for w in todo:
        job.check()
        if refused().keys() & {safe.split("@")[1] for safe in w["new"].values()}:  # it failed a moment ago in another part of the same app
            row(w, "stays with the image of its project, because the repaired one did not work", "warn")
            continue
        if late(w, pods_in(w["ns"])):
            try:
                for safe in w["new"].values():  # the app only stops when the new one is already here
                    sh("k3s", "crictl", "pull", safe, timeout=900)
            except Failed as e:
                job.say(f"{w['title']}: the repaired image did not arrive, so it stays as it is. {str(e)[-160:]}", "warn")
                row(w, "the repaired image did not arrive", "warn")
                for i in w["new"]:
                    new.pop(i, None)
                continue
            job.say(f"{w['title']}: starting with the repaired image")
            put(listing() | {images.key(i): safe for i, safe in w["new"].items()})
            start(w)
        if why := works(w, open_before):
            job.say(f"{w['title']}: {why}. Going back to the image of its project", "warn")
            if still := go_back(w, why):
                raise Failed(f"{w['title']} did not work with the repaired image, and did not come back either: {still}")
            row(w, f"went back to the image of its project: {why}", "warn")
        else:
            row(w, "runs the repaired image")
        job.progress(.8 * len(rows) / len(todo))
    listed = listing()
    if (all_of := listed | {images.key(i): safe for i, safe in new.items()}) != listed:
        put(all_of)  # what no app of the cluster asks for: the streaming server, and what only runs now and then
    return rows

def stream(job, new):
    """The same for the streaming server. It copies the settings of each app, starts it, tests its sign-in, and goes back alone."""
    apps = {name: new[image] for name, image in streaming_asks().items() if image in new}
    left = lambda: {a for a, safe in apps.items() if tasks.media_env().get(f"IMG_{a}") != safe}
    if left():
        job.say(f"Streaming server: {', '.join(sorted(a.capitalize() for a in left()))}. Each one has its settings copied, starts, and is tested")
    for _ in range(2):  # it also starts by itself every two minutes, and that round may have begun before the click
        if left():
            sh("systemctl", "start", "media-update.service", timeout=3 * 3600, ok=(0, 1))
    try:
        no = json.loads((tasks.STATE / "updates.json").read_text())["refused"]
    except (OSError, ValueError, KeyError):
        no = []
    out = left()
    return [{"name": a.capitalize(), "detail": "runs the repaired image" if a not in out else "went back to the image of its project" if safe in no else "waits until nobody is watching, and then goes in by itself", "state": "warn" if a in out else "ok"} for a, safe in sorted(apps.items())]

def guards():
    """What is known about Media Guard and its scan worker, which are built on the server and live nowhere else."""
    return [i for i in tasks.known() if i["image"].startswith("local/media-guard") and i["critical"] + i["high"]]

def renew_guard(job):
    """Its script builds, tries, and goes back by itself. Gives the reason when it did not work."""
    job.say("Media Guard: building it again with the packages of today. It takes some minutes")
    try:
        sh(str(tasks.MEDIA / "scripts/12-renew-guard.sh"), timeout=1800)
    except (Failed, subprocess.TimeoutExpired) as e:
        return str(e)[-200:]

# The numbers of before and after.

def count(critical, high):
    return " and ".join([f"{critical} critical"] * bool(critical) + [f"{high} high"] * bool(high)) or "none"

def sums(found):
    return sum(i["critical"] for i in found), sum(i["high"] for i in found)

def proof(job, label, name=None):
    """Reads again the images that have a name in `label`. Gives a row for each name, and how many there were and are.
    `name` looks at the whole image, for when two apps share one and only one of them changed."""
    job.say("Reading the new images")
    name = name or (lambda i: label(i["image"]))
    before, after = tasks.known(), tasks.scan(job, label)
    for i in after:
        if i["fixable"] and name(i):
            i["left"] = i["fixable"]  # the repair had its chance: the rest is a change in the code
    tasks.tell_known([i for i in before if not label(i["image"])] + after)
    rows, then, now = [], [i for i in before if name(i)], [i for i in after if name(i)]
    for n in sorted({name(i) for i in now}):
        mine = [i for i in now if name(i) == n]
        rows.append({"name": n, "detail": f"{count(*sums([i for i in then if name(i) == n]))} before, {count(*sums(mine))} now", "state": "warn" if sums(mine)[0] else "ok"})
    return rows, sum(sums(then)), sum(sums(now))

@task("repairs", "Put repaired images to work", "The images of other projects that run here were already repaired and tried by the robot. This puts the ones you choose in the place of the originals: the same version, without the known vulnerabilities.",
      fields=[text("what", "Apps", r"[a-z0-9-]+(,[a-z0-9-]+){0,40}", "Choose at least one.")], group="Ask",
      touches="Only what you chose. Each app starts again, one at a time", spares="Data, settings and versions. If one does not work, the original comes back by itself")
def repairs(job):
    chosen, book, report = set(job.params["what"].split(",")), images.last_book(), images.check.last_report()
    new, title = waiting(chosen, book), lambda id: report.get(id, {}).get("name", id)
    guard = guards() if "media-guard" in chosen else []
    chosen -= {"media-guard"} if guard else set()
    of = {id: [i for i in new if book[i]["id"] == id] for id in sorted(chosen)}
    if lost := [title(id) for id, mine in of.items() if not mine]:
        raise Failed(f"There is no repaired image waiting for {', '.join(lost)}. Look at the page again.")
    if job.preview:
        total = lambda mine, when: count(*(sum(book[i][when][n] for i in mine) for n in (0, 1)))
        again = [w["title"] for w in asking(new)] + sorted(a.capitalize() for a, i in streaming_asks().items() if i in new) + ["Media Guard"] * bool(guard)
        items = [{"name": title(id), "detail": f"{total(mine, 'before')} now, {total(mine, 'after')} after"} for id, mine in of.items()] + [{"name": "Media Guard", "detail": f"{count(*sums(guard))} now, built again with the packages of today"}] * bool(guard)
        notes = [f"Starts again, one at a time: {', '.join(again)}."] if again else ["Nothing starts again now. It goes in the next time it runs."]
        return {"summary": f"{many(len(items), 'app')} to repair", "result": tasks.plan(items, notes + [NOTES[id] for id in [*of, *["media-guard"] * bool(guard)] if id in NOTES])}
    moved = move(job, new)
    if of and not new and not any(r["state"] == "ok" for r in moved) and not guard:
        raise Failed("None of the repaired images arrived, so nothing was changed. Try again later.")
    job.progress(.85)
    moved += stream(job, new)
    if guard and (why := renew_guard(job)):
        if not of:
            raise Failed(f"Media Guard stays as it was. {why}")
        moved.append({"name": "Media Guard", "detail": f"stays as it was: {why}", "state": "warn"})
    names = {images.short(i): title(book[i]["id"]) for i in new}
    try:
        rows, then, now = proof(job, lambda image: "Media Guard" if guard and image.startswith("local/media-guard") else names.get(images.short(image)))
    except Failed as e:
        job.say(f"They are in place, but could not be read again now: {str(e)[-200:]}. The round of the night reads them", "warn")
        return {"summary": "In place. The numbers come with the round of the night", "result": tasks.plan(moved)}
    asleep = [{"name": title(id), "detail": "goes in the next time it runs", "state": "ok"} for id in of if title(id) not in {r["name"] for r in rows} and any(i in new for i in of[id])]
    return {"summary": f"{many(then, 'known vulnerability', 'known vulnerabilities')} before, {now} now" if rows else "Goes in the next time it runs", "result": tasks.plan([r for r in moved if r["state"] != "ok"] + rows + asleep)}
