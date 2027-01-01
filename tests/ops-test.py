"""Checks platform/ops and agent/: who gets in, what a run may carry, schedules, live progress, and what a cleaning spares."""
import importlib.util
import json
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "platform/ops"), str(ROOT / "agent")]
sys.dont_write_bytecode = True
import agent  # noqa: E402
import cluster  # noqa: E402
import facts  # noqa: E402
import ops  # noqa: E402
import tasks  # noqa: E402

OWNER, TOKEN = "owner@example.com", "t0ken"

def refused(what, *args):
    try:
        what(*args)
    except ops.Bad as e:
        return str(e)
    raise AssertionError(f"accepted {args}")

# Schedules, in Recife time.
at = lambda y, m, d, h=0, mi=0: datetime(y, m, d, h, mi, tzinfo=ops.HERE).timestamp()
now = at(2026, 12, 24, 20, 0)  # a Thursday
for schedule, due in (({"every": "day", "at": "05:10"}, at(2026, 12, 25, 5, 10)), ({"every": "day", "at": "21:00"}, at(2026, 12, 24, 21)), ({"every": "hour", "at": "00:15"}, at(2026, 12, 24, 20, 15)),
                      ({"every": "week", "at": "04:30", "on": 6}, at(2026, 12, 27, 4, 30)), ({"every": "week", "at": "19:00", "on": 3}, at(2026, 12, 31, 19)),
                      ({"every": "month", "at": "04:50", "on": 1}, at(2027, 1, 1, 4, 50)), ({"every": "month", "at": "23:00", "on": 24}, at(2026, 12, 24, 23))):
    assert ops.next_time(schedule, now) == due, (schedule, datetime.fromtimestamp(ops.next_time(schedule, now), ops.HERE))
for bad in ({}, {"every": "day", "at": "25:00"}, {"every": "week", "at": "01:00"}, {"every": "week", "at": "01:00", "on": 7}, {"every": "month", "at": "01:00", "on": 31}, {"every": "year", "at": "01:00"}, {"every": "day", "at": 5}, None):
    refused(ops.clean_schedule, bad)

# Values stay inside what the agent declared, on both sides.
known = {t["id"]: t for t in agent.known()}
assert ops.clean(known["images"]["fields"], {}) == {"keep": 1}
for bad in ({"keep": 6}, {"keep": -1}, {"keep": "1"}, {"keep": True}, {"keep": 1.5}, {"other": 1}, []):
    refused(ops.clean, known["images"]["fields"], bad)
refused(ops.clean, known["packages"]["fields"], {"which": "rm -rf /"})
assert all(t["about"] and (t["schedule"] is None or ops.clean_schedule(t["schedule"])) for t in known.values())

# A run, from the click to the history.
folder, clock = tempfile.TemporaryDirectory(), [now]
hub = ops.Hub()
store = ops.Store(f"{folder.name}/ops.db", hub, lambda: clock[0])
watcher = hub.join()
heard = lambda: [m.split(b"\n")[0][7:].decode() for m in [watcher.get_nowait() for _ in range(watcher.qsize())]]
refused(store.start, "images", {})
store.hello("abc", agent.known())
heard()
run = store.start("images", {"keep": 2})
assert run["state"] == "queued" and "already" in refused(store.start, "images", {})
assert store.take("change", 0) is None and store.take("look", 0) is None
got = store.take("work", 0)
assert got["id"] == run["id"] and got["params"] == {"keep": 2} and store.take("work", 0) is None
assert store.report(run["id"], {"events": [{"text": "one"}, {"text": "two", "level": "warn"}], "progress": 0.5}) == {"stop": False}
store.cancel(run["id"])
assert store.report(run["id"], {}) == {"stop": True}
store.report(run["id"], {"state": "done", "summary": "3 images removed", "freed": 42})
full = store.run(run["id"])
assert (full["state"], full["freed"], full["progress"], [e["text"] for e in full["events"]]) == ("done", 42, 1, ["one", "two"])
assert [e["text"] for e in store.run(run["id"], 1)["events"]] == ["two"]
assert store.report(run["id"], {"state": "failed"}) == {"stop": True} and store.run(run["id"])["state"] == "done", "what is over stays over"
assert heard() == ["run", "run", "events", "run", "run", "routines"]
seen = store.start("images", {}, preview=True)
assert store.take("work", 0) is None and store.take("look", 0)["id"] == seen["id"], "a preview waits for nobody"
assert [r["id"] for r in store.runs()] == [run["id"]] and store.routines()[0]["last"]["freed"] == 42
store.hello("abd", agent.known())
assert store.run(seen["id"])["state"] == "failed", "the agent died in the middle"

# The clock.
store.configure("images", {"enabled": True, "schedule": {"every": "day", "at": "21:00"}, "params": {"keep": 0}})
store.tick()
assert not store.active()
clock[0] = at(2026, 12, 24, 21, 0) + 10
store.tick()
assert [(r["by"], r["params"]) for r in store.active()] == [("schedule", {"keep": 0})]
assert store.routine("images")["due"] == at(2026, 12, 25, 21)
store.take("work", 0)
store.report(store.active()[0]["id"], {"state": "failed", "summary": "x"})
clock[0] = at(2026, 12, 26, 9)  # the server was off for 12 hours
store.tick()
assert not store.active() and store.routine("images")["due"] == at(2026, 12, 26, 21), "too late for this one"
store.configure("images", {"enabled": False})
assert store.routine("images")["due"] is None and store.routine("images")["params"] == {"keep": 0}
refused(store.configure, "backup", {"enabled": True})

# The two doors.
ops.Handler.store, ops.Handler.hub, ops.Handler.view = store, hub, type("View", (), {"last": {"apps": []}})
doors = {}
for name, door in (("browser", ops.Browser), ("agent", ops.Agent)):
    doors[name] = s = ThreadingHTTPServer(("127.0.0.1", 0), door)
    s.daemon_threads, s.owner, s.token, s.files = True, OWNER, f"Bearer {TOKEN}".encode(), f"{folder.name}/files"
    threading.Thread(target=s.serve_forever, daemon=True).start()

def http(door, method, path, body=None, raw=None, **headers):
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{doors[door].server_port}{path}", data, {k.replace("_", "-"): v for k, v in headers.items()}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            got = r.read()
            return r.status, json.loads(got) if r.headers.get("Content-Type") == "application/json" else got
    except urllib.error.HTTPError as e:
        return e.code, e.read()

me = {"X_Auth_Request_Email": OWNER}
write = {**me, "Origin": ops.CORE}
state = http("browser", "GET", "/api/ops/state", **me)
assert state[0] == 200 and state[1]["agent"]["version"] == "abd" and {r["id"] for r in state[1]["routines"]} >= {"images", "transcodes", "checkup"}
for who in ({}, {"X_Auth_Request_Email": "guest@example.com"}, {"Authorization": f"Bearer {TOKEN}"}):
    for method, path in (("GET", "/api/ops/state"), ("GET", "/api/ops/stream"), ("GET", "/api/ops/facts/library"), ("POST", "/api/ops/runs"), ("PUT", "/api/ops/routines/images")):
        assert http("browser", method, path, {} if method != "GET" else None, **who)[0] == 403, (who, path)
assert http("browser", "POST", "/api/ops/runs", {"task": "logs"}, **me)[0] == 403, "another site may not start a run"
assert http("browser", "POST", "/api/ops/runs", {"task": "logs"}, **{**me, "Origin": "https://bichos.lab.mateuseap.com"})[0] == 403
made = http("browser", "POST", "/api/ops/runs", {"task": "logs", "params": {"days": 30}, "preview": True}, **write)
assert made[0] == 201 and made[1]["preview"] is True
assert http("browser", "POST", "/api/ops/runs", {"task": "logs", "params": {"days": 1}}, **write) == (400, b'{"error":"Keep the journal of the last goes from 3 to 90."}')
for broken in (b"", b"[]", b"{", b'"x"', b'{"task":[]}'):
    assert http("browser", "POST", "/api/ops/runs", raw=broken, **write)[0] == 400, broken
assert http("browser", "PUT", "/api/ops/routines/logs", {"enabled": True}, **write)[0] == 204
assert http("browser", "DELETE", f"/api/ops/runs/{made[1]['id']}", **write)[0] == 204 and store.run(made[1]["id"])["state"] == "cancelled"
assert http("browser", "GET", "/api/ops/runs/999", **me)[0] == 404 and http("browser", "GET", "/api/ops/nothing", **me)[0] == 404
key = {"Authorization": f"Bearer {TOKEN}"}
for who in ({}, {"Authorization": "Bearer other"}, me):
    assert http("agent", "GET", "/next?lane=work", **who)[0] == 403
assert http("agent", "GET", "/next?lane=work&wait=0", **key)[0] == 204
assert http("agent", "PUT", "/facts/library", {"titles": []}, **key)[0] == 204 and http("browser", "GET", "/api/ops/facts/library", **me)[1]["value"] == {"titles": []}
assert http("agent", "PUT", "/files/film-1-ab.jpg", raw=b"jpeg", **key)[0] == 204 and http("browser", "GET", "/api/ops/files/film-1-ab.jpg", **me) == (200, b"jpeg")
for path in ("/files/..%2Fops.db", "/files/a.db", "/files/%2e%2e/ops.db"):
    assert http("browser", "GET", "/api/ops" + path, **me)[0] == 404 and http("agent", "PUT", path, raw=b"x", **key)[0] == 404

# What is at home: its own door, a token each, and an end that is proved instead of promised.
moment = [now]
home = ops.Device.store = ops.Store(f"{folder.name}/home.db", hub, lambda: moment[0])
doors["device"] = s = ThreadingHTTPServer(("127.0.0.1", 0), ops.Device)
s.daemon_threads, s.tokens = True, f"{folder.name}/devices"
Path(s.tokens).mkdir()
Path(s.tokens, "notebook").write_text("n0te\n")
threading.Thread(target=s.serve_forever, daemon=True).start()
assert http("device", "GET", "/api/devices/next", Authorization="Bearer g4te")[0] == 403, "a device without a token yet does not get in, nor stops the others"
Path(s.tokens, "gateway").write_text("g4te")
asks = lambda who, path="/api/devices/next": http("device", "GET", path, Authorization=f"Bearer {who}")
state = lambda: {k: v["state"] for k, v in home.devices().items()}
def later(seconds):
    moment[0] += seconds
    home.tick()
for who in ({}, {"Authorization": "Bearer other"}, {"Authorization": ""}, key, me):
    assert http("device", "GET", "/api/devices/next", **who)[0] == 403, who
assert state() == {"notebook": "silent", "gateway": "silent"} and "not awake" in refused(home.start, "notebook-suspend", {}) and "ESP32" in refused(home.start, "notebook-wake", {})
assert asks("n0te") == (204, b"") and asks("g4te") == (204, b"") and state() == {"notebook": "awake", "gateway": "awake"}
for path in ("/api/devices/state", "/api/ops/state", "/next?lane=work", "/hello"):
    assert asks("n0te", path)[0] == 404, path
assert http("device", "POST", "/api/devices/next", {}, Authorization="Bearer n0te")[0] == 404 and "already awake" in refused(home.start, "notebook-wake", {})
refused(home.start, "notebook-suspend", {"at": "now"})
refused(home.start, "notebook-suspend", {}, True)

sleep = home.start("notebook-suspend", {})["id"]
assert asks("g4te")[0] == 204 and home.take("work", 0) is None, "each order only reaches its own device"
assert asks("n0te") == (200, b"") and home.run(sleep)["state"] == "running" and asks("n0te")[0] == 204, "an order is given once"
home.hello("abc", agent.known())
assert "already has" in refused(home.cancel, sleep)
assert home.run(sleep)["state"] == "running" and "notebook-wake" in home.tasks, "the agent of the server starting again is nothing to the devices"
later(30)
assert home.run(sleep)["state"] == "running"
later(20)
asks("g4te")
assert home.run(sleep)["summary"] == "The notebook is asleep" and state() == {"notebook": "asleep", "gateway": "awake"}
home.met = {}
assert state()["notebook"] == "asleep", "ops starting again does not forget it"
asks("g4te")
wake = home.start("notebook-wake", {})["id"]
assert asks("n0te")[0] == 204 and home.run(wake)["state"] == "queued" and asks("g4te")[0] == 200
later(4)
asks("n0te")
assert home.run(wake)["state"] == "done" and home.run(wake)["summary"] == "The notebook is awake" and state()["notebook"] == "awake"

stays = home.start("notebook-suspend", {})["id"]
asks("n0te")
for _ in range(2):
    later(15)
    asks("n0te")
assert home.run(stays)["state"] == "failed" and "still awake" in home.run(stays)["summary"]
old = home.start("notebook-suspend", {})["id"]
moment[0] += 11
assert asks("n0te")[0] == 204 and home.run(old)["state"] == "failed", "an order that nobody took does not wait for the next time it wakes"
later(60)
asks("g4te")
assert state()["notebook"] == "silent", "a silence that was not asked for is not called sleep"
deaf = home.start("notebook-wake", {})["id"]
asks("g4te")
later(91)
assert home.run(deaf)["summary"] == "The notebook did not wake"
begin = time.monotonic()
assert asks("n0te", "/api/devices/next?wait=nan")[0] == 204 and time.monotonic() - begin < 1
# A line that dropped does not take the order of the one that is there.
got = {}
lines = [threading.Thread(target=lambda n=n: got.update({n: asks("n0te", "/api/devices/next?wait=3")[0]})) for n in range(3)]
for line in lines:
    line.start()
    time.sleep(0.15)
home.start("notebook-suspend", {})
for line in lines:
    line.join()
assert got == {0: 204, 1: 204, 2: 200}, got
# Starting again in the middle of an order is not the silence of the notebook.
moment[0] += 3
again = ops.Store(f"{folder.name}/home.db", hub, lambda: moment[0])
again.met = {}
again.tick()
assert again.active()[0]["state"] == "running"
moment[0] += 46
again.tick()
assert not again.active() and again.devices()["notebook"]["state"] == "asleep"
# The hardware of the notebook: only its token says it, only the owner reads it, and it speaks more often while somebody looks.
report = lambda who, said, **k: http("device", "POST", "/api/devices/report", said, Authorization=f"Bearer {who}", **k)
was, ops.Browser.store = ops.Browser.store, home
try:
    assert report("g4te", {"now": {"v": 1}})[0] == 404 and report("nobody", {"now": {}})[0] == 403, "only the notebook"
    assert http("device", "GET", "/api/devices/report", Authorization="Bearer n0te")[0] == 404
    for bad in ([], "x", {"now": 3}, {"now": [1]}):
        assert report("n0te", bad)[0] == 400, bad
    assert report("n0te", {"now": {"x": "a" * 70000}})[0] == 400, "too big"
    assert report("n0te", {"now": {"v": 1, "cpu": 7}, "long": {"day": [1]}})[0] == 204, "nobody is looking"
    seen = http("browser", "GET", "/api/ops/machine", **me)[1]
    assert seen["now"]["cpu"] == 7 and seen["long"] == {"day": [1]} and http("browser", "GET", "/api/ops/machine")[0] == 403
    assert report("n0te", {"now": {"v": 1, "cpu": 8}})[0] == 200, "and now somebody is"
    assert home.machine["now"]["cpu"] == 8 and home.machine["long"] == {"day": [1]}, "the long part stays between two of them"
    moment[0] += ops.LOOKING + 1
    assert report("n0te", {"now": None})[0] == 204 and home.machine["now"] is None, "awake, and without Halden to say how it is"
    assert ops.Store(f"{folder.name}/home.db", hub, lambda: moment[0]).machine["long"] == {"day": [1]}, "known after a restart"
    assert "machine" not in home.state()["facts"]
finally:
    ops.Browser.store = was
# What one device leaves in a shared connection does not become the answer of the other.
with socket.create_connection(("127.0.0.1", doors["device"].server_port), timeout=5) as line:
    left = b"GET /healthz HTTP/1.1\r\nX: "
    line.sendall(b"GET /api/devices/next HTTP/1.1\r\nHost: a\r\nAuthorization: Bearer g4te\r\nContent-Length: %d\r\n\r\n" % len(left) + left)
    first = line.recv(4096)
    try:
        line.sendall(b"GET /api/devices/next HTTP/1.1\r\nHost: a\r\nAuthorization: Bearer n0te\r\n\r\n")
        rest = line.recv(4096)
    except (BrokenPipeError, ConnectionResetError):
        rest = b""
assert b" 204" in first and rest == b"", (first, rest)

# Live: what the agent says reaches the page at once, and a run asked for now wakes the agent.
stream = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{doors['browser'].server_port}/api/ops/stream", headers={"X-Auth-Request-Email": OWNER}), timeout=5)
time.sleep(0.2)
taken = []
waiting = threading.Thread(target=lambda: taken.append(http("agent", "GET", "/next?lane=work&wait=5", **key)))
waiting.start()
time.sleep(0.2)
start = time.monotonic()
http("browser", "POST", "/api/ops/runs", {"task": "transcodes", "params": {}}, **write)
waiting.join()
assert taken[0][1]["task"] == "transcodes" and time.monotonic() - start < 1
lines = [stream.readline() for _ in range(5)]
assert b"event: run\n" in lines, lines
stream.close()

# The agent: a run that ends well, one that fails, one that is stopped.
def performed(what, stop=False):
    said = []
    agent.perform(agent.Job({"id": 1, "params": {}, "preview": False}, lambda s: said.append(json.loads(json.dumps(s))) or {"stop": stop}), {"run": what, "fields": [], "preview": False})
    return said[-1]["state"], said[-1]["summary"], [e["text"] for s in said for e in s["events"]]

def fails(job):
    raise agent.Failed("no disk\nmore")

assert performed(lambda job: job.say("hi") or {"summary": "ok"}) == ("done", "ok", ["hi"])
assert performed(fails) == ("failed", "no disk", ["no disk\nmore"])
assert performed(lambda job: 1 / 0)[0] == "failed"
agent.TASKS["probe"] = {"fields": [agent.number("keep", "Keep", 1, 0, 5)], "preview": False, "run": lambda job: {"summary": str(job.params["keep"])}}
sent = lambda task, params, preview=False: (lambda said: (agent.perform(agent.Job({"id": 1, "params": params, "preview": preview}, lambda s: said.append(s) or {}), agent.TASKS.get(task)), said[-1]["state"], said[-1]["summary"])[1:])([])
assert sent("probe", {"keep": 3}) == ("done", "3") and sent("probe", {})[0] == "done"
assert [sent(*x)[0] for x in (("probe", {"keep": -5}), ("probe", {"keep": 99}), ("probe", {"x": 1}), ("probe", {}, True), ("nothing", {}), ("probe", None))] == ["failed"] * 6, "ops may lie"
del agent.TASKS["probe"]
assert performed(lambda job: (job.say("a"), time.sleep(0.6), job.check()), stop=True)[0] == "cancelled"

# What a cleaning of images spares.
image = lambda i, repo, tag=None, **more: {"id": i, "size": "10", "repoDigests": [f"ghcr.io/me/{repo}@sha256:{i}"], "repoTags": [f"ghcr.io/me/{repo}:{tag}"] if tag else [], **more}
images = [image("a1", "app", "latest"), image("a2", "app"), image("a3", "app"), image("a4", "app"), image("b1", "job", "1.0"), image("c1", "pinned", pinned=True), image("d1", "digest"), {"id": "e1", "size": "10", "repoTags": ["ghcr.io/me/local:1"]}, image("f1", "gone")]
made_on = {"a2": "2026-01-01", "a3": "2026-03-01", "a4": "2026-02-01", "f1": "2026-01-01"}.__getitem__
wanted = {tasks.full_name("ghcr.io/me/job:1.0"), tasks.full_name("ghcr.io/me/digest:2@sha256:d1")}
gone = lambda keep: [i["id"] for i in tasks.sort_images(images, {"a1"}, wanted, keep, made_on)[0]]
assert gone(0) == ["a3", "a4", "a2", "f1"] and gone(1) == ["a4", "a2"] and gone(5) == []
assert [tasks.full_name(n) for n in ("redis:8", "grafana/grafana", "ghcr.io/x/y", "localhost:5000/z:1")] == ["docker.io/library/redis:8", "docker.io/grafana/grafana:latest", "ghcr.io/x/y:latest", "localhost:5000/z:1"]
assert set(tasks.named({"initContainers": [{"image": "a"}], "x": {"containers": [{"image": "b", "env": []}]}})) == {"a", "b"}

# Reports and routes.
found = tasks.read_report({"Results": [{"Vulnerabilities": [{"VulnerabilityID": "CVE-2", "PkgName": "p", "Severity": "HIGH", "FixedVersion": "2"}, {"VulnerabilityID": "CVE-1", "PkgName": "q", "Severity": "CRITICAL"}, {"VulnerabilityID": "CVE-2", "PkgName": "p", "Severity": "HIGH", "FixedVersion": "2"}, {"VulnerabilityID": "CVE-3", "PkgName": "p", "Severity": "LOW"}]}, {}]})
assert (found["critical"], found["high"], found["fixable"], found["worst"][0]["id"]) == (1, 1, 1, "CVE-1") and tasks.read_report({})["high"] == 0
listed = facts.hosts_of([{"metadata": {"namespace": "a", "annotations": {"traefik.ingress.kubernetes.io/router.middlewares": "a-noindex@kubernetescrd,sso-google@kubernetescrd"}}, "spec": {"rules": [{"host": "a.example", "http": {"paths": [{"backend": {"service": {"name": "web"}}}]}}]}}],
                        [{"metadata": {"namespace": "m"}, "spec": {"routes": [{"match": "Host(`nothing.invalid`)"}, {"match": "(Host(`a.example`) || Host(`b.example`)) && Path(`/x`)", "services": [{"name": "gate"}, {"name": "noop@internal", "kind": "TraefikService"}], "middlewares": [{"name": "google"}]}]}}])
assert listed == [{"host": "a.example", "namespace": "a", "services": ["gate", "web"], "ways": ["a-noindex", "m-google", "sso-google"]}, {"host": "b.example", "namespace": "m", "services": ["gate"], "ways": ["m-google"]}]

# The cluster, from what Kubernetes answers.
def deployment(want=1, updated=1, ready=1, total=1, seen=1):
    return {"metadata": {"name": "web", "namespace": "a", "generation": 1}, "spec": {"replicas": want, "selector": {"matchLabels": {"app": "web"}}, "template": {"spec": {"containers": [{"image": "ghcr.io/me/web:1@sha256:x"}]}}}, "status": {"observedGeneration": seen, "updatedReplicas": updated, "readyReplicas": ready, "replicas": total}}
state_of = lambda **k: cluster.workload(deployment(**k), [])["state"]
assert [state_of(), state_of(want=0, updated=0, ready=0, total=0), state_of(ready=0), state_of(total=2), state_of(updated=0), state_of(seen=0)] == ["ok", "off", "down", "rolling", "rolling", "rolling"]
assert cluster.workload(deployment(), [])["image"] == "me/web:1"
has = lambda name, *resources: {"metadata": {"name": name}, "spec": {"destination": {"namespace": "monitoring"}}, "status": {"resources": [{"kind": k, "namespace": "monitoring", "name": n} for k, n in resources]}}
part = lambda kind, ns, name, *owners: (kind, {"namespace": ns, "name": name, "ownerReferences": [{"kind": k, "name": n} for k, n in owners]}, name)
assert {a["id"]: a["workloads"] for a in cluster.shared_out([has("panels", ("ConfigMap", "panels")), has("monitoring", ("Deployment", "grafana"), ("Prometheus", "main"))],
    [part("Deployment", "monitoring", "grafana"), part("StatefulSet", "monitoring", "prometheus-main", ("Prometheus", "main")), part("Deployment", "argocd", "server"), part("Deployment", "monitoring", "by-hand")])} == \
    {"argocd": ["server"], "monitoring": ["grafana", "prometheus-main", "by-hand"], "panels": []}, "two apps in one namespace do not show the same parts twice"

# The copy of the cluster: a database in use comes out whole, and only the newest copies stay.
import sqlite3  # noqa: E402
import tarfile  # noqa: E402
import tempfile  # noqa: E402

with tempfile.TemporaryDirectory() as folder:
    tasks.K3S, tasks.COPIES, tasks.STATE = Path(folder, "k3s"), Path(folder, "copies"), Path(folder, "media")
    for place in ("radarr/logs", "jellyfin/cache/transcodes"):
        (tasks.STATE / "config" / place).mkdir(parents=True)
    (tasks.STATE / "config/radarr/config.xml").write_text("<Config/>")
    (tasks.STATE / "config/radarr/logs/radarr.txt").write_text("many lines")
    for place in ("server/db", "storage/pvc-1_sso_access"):
        (tasks.K3S / place).mkdir(parents=True)
    (tasks.K3S / "server/token").write_text("key")
    (tasks.K3S / "storage/pvc-1_sso_access/access.json").write_text("{}")
    live = sqlite3.connect(tasks.K3S / "server/db/state.db")
    live.executescript("pragma journal_mode=wal; create table kine (x); insert into kine values (1), (2);")
    tasks.COPIES.mkdir()
    [(tasks.COPIES / f"2020-01-0{n}-000000.tar.gz").write_text("") for n in (1, 2, 3)]
    said = agent.TASKS["cluster"]["run"](agent.Job({"id": 1, "params": {"keep": 2}, "preview": False}, lambda s: {}))
    kept = sorted(tasks.COPIES.iterdir())
    assert len(kept) == 2 and kept[0].name.startswith("2020-01-03") and kept[1].stat().st_mode & 0o777 == 0o600 and said["summary"].startswith("3 parts"), (kept, said)
    with tarfile.open(kept[1]) as tar:
        tar.extractall(folder, filter="data")
    assert sqlite3.connect(Path(folder, "cluster/state.db")).execute("select count(*) from kine").fetchone() == (2,) and Path(folder, "sso_access/access.json").exists() and Path(folder, "cluster/token").exists()
    assert Path(folder, "streaming/radarr/config.xml").exists() and not Path(folder, "streaming/radarr/logs").exists() and not Path(folder, "streaming/jellyfin/cache").exists()

# The library: only the chosen title goes, and never while somebody watches it.
import library  # noqa: E402

film = {"id": 4, "title": "Winter", "path": "/media/library/movies/Winter (2024)", "tmdbId": 9}
asked, playing = [], []
def web(method, url, form=None, **headers):
    asked.append((method, url.split("/api/")[1], form and form.get("hashes")))
    answers = {"v3/movie/4": film, "v3/queue/details?movieId=4": [{"id": 77}], "v3/history/movie?movieId=4": [{"downloadId": "AA"}, {"downloadId": "BB"}, {}],
               "v3/history?pageSize=200&downloadId=AA": {"records": [{"movieId": 4}]}, "v3/history?pageSize=200&downloadId=BB": {"records": [{"movieId": 4}, {"movieId": 5}]},
               "v2/torrents/info?hashes=aa": [{"hash": "aa"}], "v1/movie/9": {"mediaInfo": {"id": 31}}}
    return answers.get(asked[-1][1]), {"Set-Cookie": "SID=1; path=/"}
library.web, library.media_env, library.seerr_key, library.jellyfin = web, lambda: {"RADARR_API_KEY": "r", "SONARR_API_KEY": "s", "QBIT_USER": "u", "QBIT_PASSWORD": "p"}, lambda: {}, lambda path: [{"NowPlayingItem": {"Path": p}} for p in playing] + [{}]
library.sh, library.POOL, facts.library = lambda *a, **k: "", "/", lambda: None
with tempfile.TemporaryDirectory() as folder:
    files = [Path(folder, n) for n in ("Winter.mkv", "Winter.pt.srt")]
    [f.write_bytes(b"x" * 10) for f in files]
    facts.files_of = lambda _, path: [f for f in files if f.exists()]
    class Said:
        params, preview, check, progress = {"titles": "film-4,film-4"}, True, lambda s: None, lambda s, n: None
        def say(self, *a): asked.append(a)
    shown = library.remove(Said())
    assert shown["result"]["items"] == [{"name": "Winter", "detail": "1 file, 1 subtitle, the download in progress, the copy being shared, its request in Seerr", "size": 20}] and not [a for a in asked if a[0] == "DELETE"], shown
    playing[:] = ["/media/library/movies/Winter (2024)/Winter.mkv"]
    Said.preview = False
    try:
        library.remove(Said())
        raise SystemExit("it removed what somebody is watching")
    except agent.Failed as e:
        assert "watching Winter" in str(e) and not [a for a in asked if a[0] == "DELETE"]
    playing[:], asked[:] = ["/media/library/movies/Winter/Other.mkv"], []
    remove_files = web
    def web_and_files(method, url, form=None, **headers):
        if method == "DELETE" and "/movie/4" in url:
            [f.unlink() for f in files]
        return remove_files(method, url, form, **headers)
    library.web = web_and_files
    assert library.remove(Said())["summary"] == "Removed Winter"
    assert [a[1:] for a in asked if a[0] == "DELETE" or a[1:] and str(a[1]).endswith("torrents/delete")] == [("v3/queue/77?removeFromClient=true&blocklist=false", None), ("v2/torrents/delete", "aa"), ("v3/movie/4?deleteFiles=true&addImportExclusion=false", None), ("v1/media/31", None)], asked

# Changes of git, shown and followed. No network: the registry, the DNS and GitHub are pretended.
import urllib.parse  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import gitops  # noqa: E402
import r2  # noqa: E402

from still import copy  # noqa: E402  the folder of this file is on the path
gitops.ROOT = copy()
assert {h: gitops.belongs(h)["app"] for h in ("gabarito.lab.mateuseap.com", "jellyfin.lab.mateuseap.com", "nobody.example")} == {"gabarito.lab.mateuseap.com": "gabarito", "jellyfin.lab.mateuseap.com": "media", "nobody.example": None}
assert gitops.belongs("gabarito.lab.mateuseap.com")["fixed"] is None and "Core itself" in gitops.belongs("core.lab.mateuseap.com")["fixed"] and gitops.belongs("nobody.example")["fixed"]

here = facts.SERVER
world = lambda **k: lambda host, kind: k.get(kind, [] if kind != "A" else [here])
assert gitops.dns("x.lab.mateuseap.com", None) == [] and gitops.dns("a.example.com", world()) == []
assert [r["do"] for r in gitops.dns("a.example.com", world(A=["1.2.3.4"], AAAA=["::1"]))] == ["add", "remove", "remove"]
assert gitops.dns("a.example.com", world(A=None))[0]["do"] == "wait"
assert gitops.dns("a.example.com", world(CAA=['0 issue "digicert.com"']))[0]["type"] == "CAA" and not gitops.dns("a.example.com", world(CAA=['0 issue "letsencrypt.org"', '0 issue "digicert.com"', '0 iodef "x"']))

gitops.KEPT, gitops.dns, gitops.newest, gitops.seal, gitops.pull_secret = Path(tempfile.mkdtemp()), lambda host: [], lambda image, private=False: "sha256:a" if private else None, lambda *a: "Ag" + "A" * 200, lambda: "{}"
def perform(task, params, preview=True):
    said = []
    agent.perform(agent.Job({"id": 1, "params": params, "preview": preview}, lambda s: said.append(json.loads(json.dumps(s))) or {}), agent.TASKS[task])
    return said[-1]
got = perform("domain-add", {"app": "bichos", "host": "zoo.example.com", "access": "google", "index": False})
form = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(got["result"]["issue"]).query))
assert got["state"] == "done" and got["result"]["ready"] and "core-request" in form["body"] and form["title"] == "Open bichos at zoo.example.com" and "zoo.example.com" in got["result"]["diff"]
sys.path.append(str(ROOT / "updates"))
import run as runner  # noqa: E402  the workflow reads what the agent wrote
request = runner.read(form["body"])
assert request["kind"] == "domain-add" and request["id"] == got["result"]["request"] and len(got["result"]["issue"]) < 8000
got = perform("app-create", {"name": "notes", "title": "Notes", "about": "A place for short notes.", "stack": "app", "database": True, "host": "notes.lab.mateuseap.com", "access": "public", "index": True, "size": "small", "private": True, "landing": False})
assert got["result"]["ready"] and got["result"]["built"] and "template-app" in got["result"]["repository"] and len(got["result"]["issue"]) < 8000, len(got["result"]["issue"])
assert perform("domain-add", {"app": "core", "host": "x.example.com", "access": "public", "index": True})["state"] == "failed"
assert perform("domain-remove", {"app": "bichos", "host": "bichos.lab.mateuseap.com"}, preview=False)["summary"].startswith("Show it first")
assert perform("update", {"versions": "radarr=5.1.2,loki=6.0"})["result"]["title"] == "Update radarr to 5.1.2, loki to 6.0" and perform("update", {"versions": "x=$(id)"})["state"] == "failed"
steps, told = iter([None, {"state": "working", "steps": [{"id": "check", "name": "Checking"}], "pulls": [], "log": "l"}, {"state": "done", "steps": [{"id": "check", "name": "Checking"}, {"id": "merge", "name": "Joining"}], "released": "abc", "pulls": ["p"], "log": "l", "summary": "ok"}]), []
gitops.status_of, gitops.nudge, gitops.learn, facts.addresses, gitops.time.sleep = lambda id: next(steps), lambda *a: told.append(a), lambda *a: None, lambda: {}, lambda s: None
facts.probe = lambda host: {"secure": True, "status": 401, "why": None}
got = perform("request", {"id": request["id"]}, preview=False)
assert got["state"] == "done" and got["result"]["title"].startswith("open bichos") and "Only who you let in" in got["result"]["about"] and told == [("bichos",)] and got["result"]["items"][0]["state"] == "ok", got
assert perform("request", {"id": "0123456789"}, preview=False)["state"] == "failed"
store.hello("abe", agent.known())
wish = store.start("request", {"id": "0123456789"})
store.report(wish["id"], {"result": {"title": "update radarr", "versions": {"radarr": "5.1.2"}}})
assert [(r["name"], r["versions"]) for r in store.active()] == [("Update radarr", {"radarr": "5.1.2"})] and store.run(run["id"])["versions"] == {}, "the page knows what was asked"
store.cancel(wish["id"])
everything = {"app": "zoo", "name": "zoo", "title": "Zoo", "host": "a.example.com", "to": "b.example.com", "access": "public", "redirect": True}
for kind in ("domain-add", "domain-rename", "domain-settings", "domain-remove", "app-create", "app-settings", "app-remove", "update", "update-policy", "look"):
    assert gitops.meaning({"kind": kind, **everything}, {"title": "look around", "host": "a.example.com", "up": ["a.example.com"]}).endswith(".")
assert "stops answering at a.example.com" in gitops.meaning({"kind": "app-settings", **everything}, {"title": "turn off zoo", "host": "a.example.com", "up": [], "down": ["a.example.com"]})
for status, seen in ((404, "ok"), (503, "ok"), (None, "ok"), (200, "warn")):  # an app that is off answers 503: nothing to wait for
    facts.probe, job, clock = lambda host: {"secure": True, "status": status, "why": None}, agent.Job({"id": 1, "params": {}, "preview": False}, lambda s: {}), iter(range(0, 9999, 100))
    gitops.time.monotonic, real = lambda: next(clock), gitops.time.monotonic
    gitops.verify(job, {}, {"title": "turn off notes", "down": ["notes.example.com"]})
    gitops.time.monotonic = real
    assert job.seen[0]["state"] == seen, (status, job.seen)

# One content with two digests in the registry is one image, not a newer one.
pulled = [{"repoDigests": ["ghcr.io/me/web@sha256:aa", "ghcr.io/me/web@sha256:bb"]}, {"repoDigests": ["ghcr.io/me/web@sha256:cc"]}, {"repoDigests": None}]
assert gitops.names_of({"sha256:aa"}, pulled) == {"sha256:aa", "sha256:bb"} and gitops.names_of({"sha256:zz"}, pulled) == {"sha256:zz"}

# Known vulnerabilities: what can be done about each image, the request, and the numbers of after.
import check  # noqa: E402
import fixes  # noqa: E402
import images  # noqa: E402
import repairs  # noqa: E402

img = lambda image, high=9, critical=1, **more: {"image": image, "apps": [], "critical": critical, "high": high, "fixable": critical + high, "worst": [], **more}
knows = lambda id, given=None, after=(0, 0), **more: {"id": id, "runs": True, "given": given, "before": [1, 9], "after": list(after), "left": [], **more}
book = {"nginx:1.30.6@sha256:00": knows("nginx", after=(1, 9)), "docker.io/grafana/grafana:13.4.1": knows("monitoring", "safe:g@sha256:01"), "quay.io/argoproj/argocd:v3.6.7": knows("argocd", "safe:a@sha256:02"),
        "redis:7.4.12": knows("redis", "safe:r@sha256:03"), "postgres:16.16": knows("postgres", "safe:p@sha256:04"), "k/lb:1": knows("k3s", after=(1, 9), why="It did not start.")}
listed = {"redis_7.4.12": "safe:r@sha256:03", "postgres_16.16": "safe:p@sha256:04"}
report = {"nginx": {"state": "ready", "name": "nginx", "newest": "1.31.7", "safety": {"now": [1, 9], "then": [0, 0]}}, "monitoring": {"state": "ready", "name": "Grafana and Prometheus", "newest": "90.1", "safety": {"now": [0, 0], "then": [0, 0]}}}
how = lambda i: (lambda w: (w["how"], w.get("id")))(fixes.way(i, report, book, listed, {"notes-api"}, lambda app: app != "gabarito", {"sha256:04": "it did not start"}))
for image, good in (("ghcr.io/mateuseap/pixelhub-server:latest", ("build", "pixelhub")), ("ghcr.io/mateuseap/notes-api:latest", ("build", "notes-api")), ("ghcr.io/mateuseap/gabarito:latest", ("setup", "gabarito")), ("local/media-guard-worker:0.4.0", ("here", "media-guard")),
                    ("nginx:1.30.6", ("update", "nginx")), ("docker.io/grafana/grafana:13.4.1", ("patch", "monitoring")), ("quay.io/argoproj/argocd:v3.6.7", ("patch", "argocd")), ("redis:7.4.12", ("soon", "redis")),
                    ("postgres:16.16", ("none", "postgres")), ("k/lb:1", ("none", "k3s")), ("example.com/unknown:1", ("wait", None))):
    assert how(img(image)) == good, (image, how(img(image)))
assert how(img("ghcr.io/mateuseap/mixtape:latest", 7, 0, left=7)) == ("code", "mixtape") and how(img("ghcr.io/mateuseap/mixtape:latest", 8, 0, left=7)) == ("build", "mixtape")
old, new, own = "a" * 40, f"{'b' * 40}-12", lambda *apps, **more: img("ghcr.io/originlabsbr/capoaberto-web:x", **{"apps": list(apps), **more})
for i, pins, good in ((own("halora"), {}, ("build", "halora")), (own("halora", left=10), {}, ("code", "halora")), (own("capoaberto", "capoaberto-staging"), {"capoaberto": old, "capoaberto-staging": old}, ("build", "capoaberto-staging")),
                      (own("capoaberto"), {"capoaberto": old, "capoaberto-staging": "c" * 40}, ("after", "capoaberto")), (own("capoaberto"), {"capoaberto": old, "capoaberto-staging": new}, ("promote", "capoaberto"))):
    w = fixes.way(i, report, book, listed, pins=pins)
    assert (w["how"], w["id"]) == good, (i, pins, w)
assert how(img("local/media-guard:0.5.0", 2, 0, left=2)) == how(img("local/media-guard:0.5.0", 2, 0, fixable=0)) == ("none", "media-guard")

with tempfile.TemporaryDirectory() as folder:
    tasks.KNOWN, gitops.PRESSED, able, waiting = Path(folder, "known.json"), Path(folder, "pressed"), fixes.able, [True]
    fixes.way.__defaults__ = ((), lambda app: True, {}, {})
    images.last_book, repairs.listing = lambda: book, lambda: listed
    check.last_report, told = lambda: report, {}
    gitops.learn = lambda name, value: told.update({name: value})
    tasks.tell_known([img("ghcr.io/mateuseap/mixtape:latest", 97, 10), img("nginx:1.30.6"), img("docker.io/grafana/grafana:13.4.1"), img("redis:7.4.12", 2, 0, repaired=True)])
    assert [(i["image"], i["way"]["how"]) for i in told["vulnerabilities"]["images"]] == [("ghcr.io/mateuseap/mixtape:latest", "build"), ("nginx:1.30.6", "update"), ("docker.io/grafana/grafana:13.4.1", "patch"), ("redis:7.4.12", "none"), ("quay.io/argoproj/argocd:v3.6.7", "patch"), ("k/lb:1", "none")], "what only runs now and then comes from the book"
    got = perform("fix", {"what": "mixtape,nginx"})
    shown, request = got["result"], runner.read(dict(urllib.parse.parse_qsl(urllib.parse.urlparse(got["result"]["issue"]).query))["body"])
    assert request["build"] == ["mixtape"] and request["versions"] == {"nginx": "1.31.7"} and "patch" not in request and shown["items"][0] == {"name": "mixtape", "detail": "10 critical and 97 high now, repaired and built again"}, got
    assert len(shown["steps"]) == 2 and "actions=write" in shown["steps"][0]["url"] and "contents" not in shown["steps"][0]["url"]
    assert "nothing to fix in monitoring" in perform("fix", {"what": "monitoring"})["summary"] and perform("fix", {"what": "mixtape"}, preview=False)["state"] == "failed"
    steps = iter([{"state": "working", "steps": [{"id": "build", "name": "Repairing"}], "built": {"mixtape": True}, "pulls": [], "log": "l"}, {"state": "done", "steps": [{"id": "build", "name": "Repairing"}], "built": {"mixtape": True}, "pulls": [], "log": "l", "summary": "ok"}])
    restarted = []
    gitops.releases, gitops.restart, gitops.sh, gitops.unready = lambda: [{"namespace": "mixtape", "name": "app", "image": "ghcr.io/mateuseap/mixtape", "waiting": True}, {"namespace": "x", "name": "x", "image": "ghcr.io/mateuseap/x", "waiting": True}], lambda a: restarted.append(a["name"]), lambda *a, **k: "", set
    tasks.scan = lambda job, only: [i for i in (img("ghcr.io/mateuseap/mixtape:latest", 8, 0), img("nginx:1.31.7", 0, 0), img("docker.io/grafana/grafana:13.4.1", 0, 0)) if only(i["image"])]
    got = perform("request", {"id": request["id"]}, preview=False)
    assert got["state"] == "done" and got["summary"] == "117 known vulnerabilities before, 8 now" and restarted == ["app"] and gitops.PRESSED.exists(), got
    assert got["result"]["items"][0] == {"name": "mixtape", "detail": "10 critical and 97 high before, 8 high now", "state": "ok"} and "takes out" in got["result"]["about"].lower() and got["result"]["repairs"] and got["result"]["releases"] and got["result"]["versions"] == {"nginx": "1.31.7"}, got["result"]
    left = {i["image"]: i["way"]["how"] for i in told["vulnerabilities"]["images"]}
    assert left["ghcr.io/mateuseap/mixtape:latest"] == "code" and left["redis:7.4.12"] == "none" and left["docker.io/grafana/grafana:13.4.1"] == "patch" and len(left) == 6
    assert perform("fix", {"what": "mixtape"})["state"] == "failed"

    # Staging was repaired, and production waits for its own yes: asked for only with a backup of today, and read apart from the other one.
    web, crons = "ghcr.io/originlabsbr/capoaberto-web:", [{"metadata": {"namespace": "db"}, "status": {"lastSuccessfulTime": "2020-01-01T00:00:00Z"}}]
    fixes.pins, tasks.backup_jobs = lambda root: {"capoaberto": old, "capoaberto-staging": new}, lambda: crons
    tasks.tell_known([img(web + old, apps=["capoaberto"])])
    got = perform("fix", {"what": "capoaberto"})
    assert got["state"] == "failed" and "backup of db is not from today" in got["summary"], got
    crons[0]["status"]["lastSuccessfulTime"] = gitops.time.strftime("%Y-%m-%dT%H:%M:%SZ", gitops.time.gmtime())
    got = perform("fix", {"what": "capoaberto"})
    request = runner.read(dict(urllib.parse.parse_qsl(urllib.parse.urlparse(got["result"]["issue"]).query))["body"])
    assert request["promote"] == ["capoaberto"] and not request["build"] and any("before you say yes" in n for n in got["result"]["notes"]), got
    tasks.tell_known([img(web + old, apps=["capoaberto", "capoaberto-staging"])])
    tasks.scan = lambda job, only: [img(web + new, 0, 0, apps=["capoaberto-staging"]), img(web + old, apps=["capoaberto"])]
    job = agent.Job({"id": 1, "params": {}, "preview": False}, lambda s: {})
    job.seen = []
    assert gitops.repaired(job, {"build": ["capoaberto-staging"]}, {"images": [web[:-1]]})["summary"] == "10 known vulnerabilities before, 0 now" and [r["name"] for r in job.seen] == ["capoaberto-staging"], job.seen
    left = {i["image"]: i["way"]["how"] for i in told["vulnerabilities"]["images"]}
    assert left[web + old] == "promote", left

    # One of the organization that follows its latest image is read by its own name, like the others.
    shop = "ghcr.io/originlabsbr/bemcasado:latest"
    tasks.tell_known([img(shop, apps=["bemcasado"])])
    tasks.scan = lambda job, only: [img(shop, 0, 0, apps=["bemcasado"])]
    job.seen = []
    assert gitops.repaired(job, {"build": ["bemcasado"]}, {"images": [shop.removesuffix(":latest")]})["summary"] == "10 known vulnerabilities before, 0 now" and [r["name"] for r in job.seen] == ["bemcasado"], job.seen

# The repaired images: only what was chosen, one app at a time, and back to the original when one does not work.
# What runs goes by the name that the lists have, even when Docker only knows its digest, and a repaired one by the name of the original.
one, two = "sha256:" + "1" * 64, "sha256:" + "2" * 64
boxes = [{"Image": "a", "Name": "/media-films", "Config": {"Image": f"x.io/films@{one}"}}, {"Image": "b", "Name": "/media-guard", "Config": {"Image": "local/guard:1"}},
         {"Image": "c", "Name": "/media-series", "Config": {"Image": f"ghcr.io/mateuseap/safe:series-1@{two}", "Labels": {tasks.REPAIRED: "x.io/series:4@sha256:3"}}}]
before = tasks.sh, repairs.kubectl
tasks.sh = lambda *a, **k: json.dumps({"containers": []}) if a[0] == "k3s" else "a b c" if a[1] == "ps" else json.dumps(boxes)
repairs.kubectl = lambda *a: {"data": {"FILMS": f"x.io/films:12.4@{one}", "SERIES": "x.io/series:4@sha256:3"}}
assert {i["image"]: i["repaired"] for i in tasks.running_images().values()} == {f"x.io/films:12.4@{one}": False, "local/guard:1": False, "x.io/series:4@sha256:3": True}
tasks.sh, repairs.kubectl = before

# The daily round, told while it happens, with one question for each look.
job = lambda name, status="completed", conclusion="success": {"name": name, "status": status, "conclusion": conclusion}
turn = {"id": 7, "event": "schedule", "status": "in_progress", "html_url": "u", "run_started_at": "2026-12-25T09:17:00Z"}
asked, saw, again, jobs = [], [], [], [job("read", "in_progress", None)]
check.github = lambda path: asked.append(path) or ({"jobs": jobs} if "/jobs" in path else {"workflow_runs": [{"id": 8, "event": "pull_request"}, turn]})
gitops.learn, repairs.prepare, gitops.tell_ways, before = lambda name, value: saw.append((value["stage"], value["running"], [i["state"] for i in value["images"]])), lambda: again.append(1), lambda: again.append(2), (gitops.learn, repairs.prepare, gitops.tell_ways)
gitops.tell_round()
jobs[:] = [job("read"), job("repair (docker.io/clamav/clamav:1.5.5@sha256:46...)"), job("repair (redis:7)", "completed", "failure"), job("repair (quay.io/argoproj/argocd:v3)", "in_progress", None), job("repair (x:1)", "queued", None)]
gitops.tell_round()
assert [i["image"] for i in gitops.ROUND["told"]["images"]] == ["clamav/clamav:1.5.5", "redis:7", "quay.io/argoproj/argocd:v3", "x:1"]
jobs[1:] = [job("repair (x:1)"), job("check", "in_progress", None)]
gitops.tell_round()
assert not again
jobs[2] = job("check")
gitops.tell_round()
gitops.tell_round()
assert saw == [("read", True, []), ("repair", True, ["done", "failed", "running", "queued"]), ("check", True, ["done"]), ("check", False, ["done"])] and again == [1, 2] and len([p for p in asked if "/jobs" not in p]) == 2 and len(asked) == 6, (saw, asked)
gitops.learn, repairs.prepare, gitops.tell_ways = before

class World:
    """A small cluster, with a streaming server at its side: what a new pod runs is decided as the policy does it."""
    def __init__(self, bad=(), lost=()):
        self.listed, self.bad, self.lost, self.marks, self.log, self.env = {}, bad, lost, {}, [], {"IMG_FILMS": "films:1", "IMG_BACKUP": "backup:1"}
        self.apps = {(ns, name): {"kind": kind, "ask": ask, "runs": ask, "on": 1} for ns, name, kind, ask in (("kube-system", "dns", "Deployment", "dns:1"), ("shop", "db", "StatefulSet", "pg:16"), ("shop", "web", "Deployment", "own:latest"), ("off", "off", "Deployment", "pg:16"))}
        self.apps["off", "off"]["on"] = 0
    def begin(self, ns, name):
        app = self.apps[ns, name]
        safe = self.listed.get(images.key(app["ask"]))
        app["runs"] = safe if safe and safe.split("@")[1] not in self.marks.get(ns, "") else app["ask"]
    def kubectl(self, *args):
        ns = args[args.index("-n") + 1] if "-n" in args else None
        if args[:2] == ("get", "namespaces"):
            return {"items": [{"metadata": {"name": n, "annotations": {repairs.MARK: self.marks.get(n, "")}}} for n in ("shop", "kube-system", "off")]}
        if args[:2] == ("get", "namespace"):
            return {"metadata": {"annotations": {repairs.MARK: self.marks.get(args[2], "")}}}
        if "cronjobs" in args:
            return {"items": [{"spec": {"jobTemplate": {"spec": {"template": {"spec": {"containers": [{"name": "c", "image": "copy:2"}]}}}}}}]}
        if "configmap" in args:
            return {"data": {"FILMS": "films:1", "BACKUP": "backup:1"}}
        if "pods" in args:
            return {"items": [{"metadata": {"namespace": n, "name": name + "-0", "labels": {"app": name}}, "spec": {"containers": [{"name": "c", "image": a["runs"]}]},
                               "status": {"phase": "Running", "containerStatuses": [{"ready": a["runs"] not in self.bad, "state": {"waiting": {"reason": "CrashLoopBackOff"}} if a["runs"] in self.bad else {}}]}} for (n, name), a in self.apps.items() if ns in (None, n) and a["on"]]}
        return {"items": [{"kind": a["kind"], "metadata": {"namespace": n, "name": name}, "spec": {"replicas": a["on"], "selector": {"matchLabels": {"app": name}}, "template": {"spec": {"containers": [{"name": "c", "image": a["ask"]}]}}}} for (n, name), a in self.apps.items()]}
    def sh(self, *args, input=None, **more):
        if "pull" in args and args[-1] in self.lost:
            raise agent.Failed("no answer")
        if "apply" in args:
            self.listed = json.loads(input)["data"]
        elif "configmap" in args:
            return json.dumps({"data": self.listed})
        elif "restart" in args:
            self.begin(args[3], args[-1].split("/")[1])
        elif "delete" in args:
            self.begin(args[3], args[6].removesuffix("-0"))
        elif "annotate" in args:
            self.marks[args[4]] = args[5].split("=", 1)[1]
        elif args[:2] == ("systemctl", "start"):
            self.env = {f"IMG_{n}": self.listed.get(images.key(i), i) for n, i in (("FILMS", "films:1"), ("BACKUP", "backup:1"))} | ({"IMG_FILMS": "films:1"} if "watching" in self.bad else {})
        self.log.append(args)
        return ""

with tempfile.TemporaryDirectory() as folder:
    safe = {n: f"{repairs.SAFE}{n}-1@sha256:{c * 64}" for n, c in (("dns", "d"), ("pg", "e"), ("films", "f"), ("backup", "b"), ("copy", "c"), ("next", "a"))}
    row = lambda id, n, runs=True: {"id": id, "runs": runs, "given": safe[n], "before": [1, 9], "after": [0, 0], "left": []}
    kept = {"dns:1": row("k3s", "dns"), "pg:16": row("postgres", "pg"), "films:1": row("films", "films"), "backup:1": row("restic", "backup"), "copy:2": row("copy", "copy"), "pg:17": row("postgres", "next", False), "bad:1": {**row("bad", "pg"), "given": "evil.io/safe:1@sha256:" + "e" * 64}}
    repairs.REFUSED, tasks.KNOWN, clock = Path(folder, "refused.json"), Path(folder, "known.json"), [0]
    repairs.time = type("T", (), {"monotonic": staticmethod(lambda: clock[0]), "sleep": staticmethod(lambda s: clock.__setitem__(0, clock[0] + s))})
    images.last_book, repairs.answering, check.last_report = lambda: kept, lambda: {"a.example.com"}, lambda: {"postgres": {"name": "PostgreSQL"}}
    def world(**more):
        w = World(**more)
        repairs.REFUSED.unlink(missing_ok=True)
        repairs.kubectl, repairs.sh, tasks.media_env, repairs.listing = w.kubectl, w.sh, lambda: w.env, listing
        tasks.KNOWN.write_text(json.dumps([img("pg:16"), img("dns:1"), img("films:1")]))
        runs = lambda: [a["runs"] for a in w.apps.values()] + list(w.env.values())
        tasks.scan = lambda job, only: [img(k, *((0, 0) if e["given"] in runs() else (9, 1))) for k, e in kept.items() if k in ("pg:16", "dns:1", "films:1") and only(k)]
        return w
    listing = lambda: json.loads(repairs.sh("k3s", "kubectl", "-n", "kube-system", "get", "configmap", "safe-images"))["data"]
    quiet = lambda w: [a for a in w.log if "configmap" not in a]
    w = world()
    repairs.prepare()
    assert w.listed == {images.key("pg:17"): safe["next"]} and [a["runs"] for a in w.apps.values()] == ["dns:1", "pg:16", "own:latest", "pg:16"], "what runs waits for its click, and only a version that nobody runs is prepared"
    w.log.clear()
    repairs.prepare()
    got = perform("repairs", {"what": "k3s,postgres,films"})
    assert got["summary"] == "3 apps to repair" and got["result"]["items"][0] == {"name": "films", "detail": "1 critical and 9 high now, none after"} and "db (shop), dns (kube-system), Films" in got["result"]["notes"][0] and not quiet(w), got
    got = perform("repairs", {"what": "postgres,k3s"}, preview=False)
    assert got["state"] == "done" and got["summary"] == "20 known vulnerabilities before, 0 now" and got["result"]["items"] == [{"name": "PostgreSQL", "detail": "1 critical and 9 high before, none now", "state": "ok"}, {"name": "k3s", "detail": "1 critical and 9 high before, none now", "state": "ok"}], got
    assert [a["runs"] for a in w.apps.values()] == [safe["dns"], safe["pg"], "own:latest", "pg:16"] and w.env["IMG_FILMS"] == "films:1" and images.key("films:1") not in w.listed, "nothing goes in that was not chosen"
    assert [a[1:] for a in quiet(w) if a[1] == "crictl"] == [("crictl", "pull", safe["pg"]), ("crictl", "pull", safe["dns"])], "what the others need goes last"
    for what, words in (("postgres", "no repaired image waiting for PostgreSQL"), ("bad", "waiting for bad"), ("films,nothing", "waiting for nothing"), ("a b", "Choose")):
        assert words in perform("repairs", {"what": what}, preview=False)["summary"], what
    got = perform("repairs", {"what": "films,restic,copy"}, preview=False)
    assert got["state"] == "done" and w.env == {"IMG_FILMS": safe["films"], "IMG_BACKUP": safe["backup"]} and got["summary"] == "10 known vulnerabilities before, 0 now" and [r["name"] for r in got["result"]["items"]] == ["films", "copy", "restic"], got
    w = world(bad=("watching",))
    assert perform("repairs", {"what": "films"}, preview=False)["result"]["items"][0]["detail"].startswith("waits until nobody") and w.listed
    w = world(lost=(safe["pg"],))
    got = perform("repairs", {"what": "postgres"}, preview=False)
    assert got["state"] == "failed" and "nothing was changed" in got["summary"] and not w.listed and w.apps["shop", "db"]["runs"] == "pg:16", got
    w = world(bad=(safe["pg"],))
    got = perform("repairs", {"what": "postgres,k3s"}, preview=False)
    assert got["state"] == "done" and got["summary"] == "20 known vulnerabilities before, 10 now" and got["result"]["items"][0]["detail"].startswith("went back") and w.apps["shop", "db"]["runs"] == "pg:16" and w.marks == {"shop": "sha256:" + "e" * 64}, (got, w.marks)
    assert repairs.refused() == {"sha256:" + "e" * 64: "CrashLoopBackOff"} and perform("repairs", {"what": "postgres"})["state"] == "failed", "one that did not work is not offered again"
    w = world(bad=(safe["pg"],))
    w.apps["off", "off"]["on"] = 1
    got = perform("repairs", {"what": "postgres"}, preview=False)
    assert [r["detail"].split(" ")[0] for r in got["result"]["items"][:2]] == ["went", "stays"] and "shop" not in w.marks and [a["runs"] for a in w.apps.values()][1::2] == ["pg:16", "pg:16"], "the other parts of an app do not try what failed in the first"
    for broken in (False, True):  # Media Guard is built on the server, by its own script, from the same button
        w = world()
        tasks.KNOWN.write_text(json.dumps([img("local/media-guard-worker:0.4.0"), img("pg:16")]))
        run, seen, tasks.scan = w.sh, [], lambda job, only: [img(k, 0, 0) for k in ("local/media-guard-worker:0.5.0",) if only(k)]
        def script(*args, **more):
            if args[0].endswith("12-renew-guard.sh"):
                seen.append(args)
                if broken:
                    raise agent.Failed("A file is being checked right now")
            return run(*args, **more)
        repairs.sh = script
        got = perform("repairs", {"what": "media-guard"})
        assert got["result"]["items"] == [{"name": "Media Guard", "detail": "1 critical and 9 high now, built again with the packages of today"}] and "some minutes" in got["result"]["notes"][1] and not seen, got
        got = perform("repairs", {"what": "media-guard"}, preview=False)
        assert len(seen) == 1 and (got["state"], got["summary"]) == (("failed", "Media Guard stays as it was. A file is being checked right now") if broken else ("done", "10 known vulnerabilities before, 0 now")), got
        assert [i["image"] for i in tasks.known()] == (["local/media-guard-worker:0.4.0", "pg:16"] if broken else ["pg:16", "local/media-guard-worker:0.5.0"]), tasks.known()
        got = perform("repairs", {"what": "media-guard,postgres"}, preview=False)
        assert got["state"] == ("done" if broken else "failed") and (not broken or [r["name"] for r in got["result"]["items"]][:1] == ["Media Guard"]), got
    w = world(bad=(safe["dns"], "dns:1"))
    assert "did not come back either" in perform("repairs", {"what": "k3s"}, preview=False)["summary"]

# The nightly copy of an app that lives in one SQLite file.
with tempfile.TemporaryDirectory() as folder:
    import gzip, sqlite3
    disk, sent, said = Path(folder, "copy.db"), {}, []
    with sqlite3.connect(disk) as db:
        db.execute("create table words(w)")
        db.execute("insert into words values ('hello')")
    db.close()
    was = gitops.kubectl, gitops.r2.put, gitops.r2.names, gitops.r2.delete
    gitops.kubectl = lambda *a: {"items": {"persistentvolumes": [{"metadata": {"name": "pv1"}, "spec": {"local": {"path": folder}}}], "statefulsets": [],
                                           "persistentvolumeclaims": [{"metadata": {"namespace": "sotto"}, "spec": {"volumeName": "pv1"}}, {"metadata": {"namespace": "new"}, "spec": {}}]}[a[1]]}
    gitops.r2.put, gitops.r2.names, gitops.r2.delete = sent.__setitem__, lambda ns: [f"{ns}/2020-01-0{n}-000000.db.gz" for n in range(1, 6)] if ns == "sotto" else [], lambda key: sent.pop(key, said.append(key))
    job = type("Job", (), {"check": lambda s: None, "say": lambda s, text, level="info": said.append(text)})()
    assert gitops.save_projects(job)["summary"] == "1 database saved" and said[-2:] == ["sotto/2020-01-01-000000.db.gz", "sotto/2020-01-02-000000.db.gz"], "the old ones leave, and three always stay"
    [(key, small)] = sent.items()
    assert key.startswith("sotto/20") and key.endswith(".db.gz") and gzip.decompress(small) == disk.read_bytes()
    said.clear(); disk.write_bytes(disk.read_bytes()[:5000])
    try:
        gitops.save_projects(job); raise SystemExit("a broken copy was accepted")
    except gitops.Failed:
        assert not [x for x in said if "2020" in x], "nothing old leaves when the new one is broken"
    gitops.kubectl, gitops.r2.put, gitops.r2.names, gitops.r2.delete = was

# The signature of S3, against the example that Amazon publishes for listing.
req = r2.signed("GET", "https://examplebucket.s3.amazonaws.com", "b", "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "a/b c.gz", {"prefix": "J", "max-keys": 2}, now=datetime(2013, 5, 24, tzinfo=timezone.utc))
assert req.full_url == "https://examplebucket.s3.amazonaws.com/b/a/b%20c.gz?max-keys=2&prefix=J" and "Signature=" in req.headers["Authorization"]

print("ops: all good")
