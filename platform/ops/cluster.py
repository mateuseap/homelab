"""What the cluster is doing now, read from the Kubernetes API with an account that can only look."""
import http.client
import json
import re
import ssl
import time
from datetime import datetime

ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
SLOW_EVERY = 30  # seconds between readings of what is long or seldom changes

class Api:
    def __init__(self):
        self.tls = ssl.create_default_context(cafile=f"{ACCOUNT}/ca.crt")
        self.conn = None

    def list(self, path):
        with open(f"{ACCOUNT}/token") as f:  # it is renewed on disk
            headers = {"Authorization": f"Bearer {f.read()}"}
        for fresh in (False, True):
            try:
                if fresh or not self.conn:
                    self.conn = http.client.HTTPSConnection("kubernetes.default.svc", timeout=15, context=self.tls)
                self.conn.request("GET", f"{path}?resourceVersion=0", headers=headers)
                res = self.conn.getresponse()
                body = res.read()
                break
            except (OSError, http.client.HTTPException):
                if fresh:
                    self.conn = None
                    raise
        if res.status != 200:
            raise RuntimeError(f"{res.status} for {path}")
        return json.loads(body)["items"]

def when(text):
    return datetime.fromisoformat(text).timestamp() if text else None

def short(image):
    """ghcr.io/me/app:1.2@sha256:... becomes me/app:1.2"""
    return re.sub(r"^[\w.-]+\.\w+/", "", image.split("@")[0]).removeprefix("library/")

def pod(p):
    s = p.get("status", {})
    boxes = s.get("containerStatuses", []) + s.get("initContainerStatuses", [])
    waits = [w["reason"] for b in boxes if (w := b.get("state", {}).get("waiting")) and w.get("reason")]
    return {"name": p["metadata"]["name"], "phase": "Terminating" if p["metadata"].get("deletionTimestamp") else s.get("phase"), "why": next(iter(waits), None),
            "ready": bool(s.get("containerStatuses")) and all(b["ready"] for b in s["containerStatuses"]), "restarts": sum(b.get("restartCount", 0) for b in boxes), "since": when(s.get("startTime"))}

def workload(d, pods):
    spec, s = d["spec"], d.get("status", {})
    want, up = spec.get("replicas", 1), s.get("updatedReplicas", 0)
    mine = [pod(p) for p in pods if d["spec"]["selector"].get("matchLabels", {}).items() <= p["metadata"].get("labels", {}).items() and p.get("status", {}).get("phase") != "Succeeded"]
    ready = s.get("readyReplicas", 0)
    rolling = s.get("observedGeneration", 0) < d["metadata"].get("generation", 0) or up < want or s.get("replicas", 0) > want or any(p["phase"] == "Terminating" for p in mine)
    return {"name": d["metadata"]["name"], "want": want, "ready": ready, "image": short(spec["template"]["spec"]["containers"][0]["image"]),
            "state": "off" if not want else "rolling" if rolling else "ok" if ready >= want else "down", "pods": sorted(mine, key=lambda p: p["since"] or 0)}

def application(a):
    s, op = a.get("status", {}), a.get("status", {}).get("operationState", {})
    return {"id": a["metadata"]["name"], "namespace": a["spec"]["destination"]["namespace"], "path": a["spec"].get("source", {}).get("path"),
            "sync": s.get("sync", {}).get("status"), "health": s.get("health", {}).get("status"), "revision": s.get("sync", {}).get("revision", "")[:7],
            "syncing": op.get("phase") == "Running", "synced": when(op.get("finishedAt")), "message": None if op.get("phase") == "Succeeded" else op.get("message", "")[:300] or None, "workloads": []}

def shared_out(items, found):
    """Each part goes to one app only: the one whose files have it, or have what created it. A namespace may hold several apps, and parts that no file has (ArgoCD, k3s)."""
    apps = {a["metadata"]["name"]: application(a) for a in items}
    of = {(r["kind"], r.get("namespace"), r["name"]): a["metadata"]["name"] for a in items for r in a.get("status", {}).get("resources", [])}
    for kind, meta, w in found:
        ns = meta["namespace"]
        home = next((of[k] for k in [(kind, ns, meta["name"])] + [(o["kind"], ns, o["name"]) for o in meta.get("ownerReferences", [])] if k in of), ns)
        apps.setdefault(home, application({"metadata": {"name": home}, "spec": {"destination": {"namespace": ns}}}))["workloads"].append(w)
    return sorted(apps.values(), key=lambda a: a["id"])

def deploys(replicasets, limit=60):
    """Each ReplicaSet is one deploy of a workload. Kubernetes keeps the last ten."""
    out = []
    for r in replicasets:
        owner = next((o["name"] for o in r["metadata"].get("ownerReferences", []) if o["kind"] == "Deployment"), None)
        if owner:
            out.append({"namespace": r["metadata"]["namespace"], "workload": owner, "at": when(r["metadata"]["creationTimestamp"]),
                        "image": short(r["spec"]["template"]["spec"]["containers"][0]["image"]), "number": int(r["metadata"]["annotations"].get("deployment.kubernetes.io/revision", 0)), "now": bool(r["spec"].get("replicas"))})
    return sorted(out, key=lambda d: -d["at"])[:limit]

def certificate(c):
    ready = next((x for x in c.get("status", {}).get("conditions", []) if x["type"] == "Ready"), {})
    return {"namespace": c["metadata"]["namespace"], "hosts": c["spec"].get("dnsNames", []), "ready": ready.get("status") == "True", "until": when(c.get("status", {}).get("notAfter")), "why": None if ready.get("status") == "True" else ready.get("message", "")[:300] or "Waiting"}

def job(c):
    s = c.get("status", {})
    return {"namespace": c["metadata"]["namespace"], "name": c["metadata"]["name"], "schedule": c["spec"]["schedule"], "last": when(s.get("lastScheduleTime")), "good": when(s.get("lastSuccessfulTime")), "running": bool(s.get("active"))}

def warning(e):
    return {"namespace": e["metadata"]["namespace"], "object": f"{e['involvedObject'].get('kind', '')} {e['involvedObject'].get('name', '')}".strip(), "reason": e.get("reason"), "text": (e.get("message") or "")[:300],
            "count": e.get("count") or 1, "at": when(e.get("lastTimestamp") or e.get("eventTime") or e["metadata"]["creationTimestamp"])}

class View:
    def __init__(self, hub, api=None):
        self.hub, self.api, self.last, self.slow, self.slow_at = hub, api, None, {}, 0

    def look(self):
        self.api = self.api or Api()
        get = self.api.list
        pods, found = {}, []
        for p in get("/api/v1/pods"):
            pods.setdefault(p["metadata"]["namespace"], []).append(p)
        for kind in ("Deployment", "StatefulSet", "DaemonSet"):
            for d in get(f"/apis/apps/v1/{kind.lower()}s"):
                if kind == "DaemonSet":  # the same questions, under other names
                    s = d.get("status", {})
                    d["spec"]["replicas"] = s.get("desiredNumberScheduled", 0)
                    s |= {"readyReplicas": s.get("numberReady", 0), "updatedReplicas": s.get("updatedNumberScheduled", 0), "replicas": s.get("currentNumberScheduled", 0)}
                found.append((kind, d["metadata"], workload(d, pods.get(d["metadata"]["namespace"], []))))
        apps = shared_out(get("/apis/argoproj.io/v1alpha1/applications"), found)
        moving = any(w["state"] == "rolling" for a in apps for w in a["workloads"])
        if moving or time.monotonic() - self.slow_at > SLOW_EVERY or not self.slow:
            hour_ago = time.time() - 3600
            self.slow = {"deploys": deploys(get("/apis/apps/v1/replicasets")), "certificates": [certificate(c) for c in get("/apis/cert-manager.io/v1/certificates")], "jobs": [job(c) for c in get("/apis/batch/v1/cronjobs")],
                         "warnings": sorted((w for w in map(warning, (e for e in get("/api/v1/events") if e.get("type") == "Warning")) if w["at"] > hour_ago), key=lambda w: -w["at"])[:30]}
            self.slow_at = time.monotonic()
        now = {"apps": apps, **self.slow}
        if now != self.last:
            self.last = now
            self.hub.send("cluster", now)
