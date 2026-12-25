#!/usr/bin/env python3
"""Does the work that Core asks for, on the server itself. See docs/sdd/control-plane/architecture.md.

It asks `ops` for work, and what comes back is the name of a task written in this folder and a few values,
checked again here. It listens on no port. Its code follows `main` of this repository, like everything
ArgoCD applies.
"""
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.append(str(HOME.parent / "platform/ops"))
from limits import Bad, clean  # noqa: E402  the same rules that ops applies

OPS = os.environ.get("OPS", "http://10.43.0.77:8081")
TOKEN = Path("/etc/homelab-agent/token")
LANES = ("work", "change", "look")  # one thing at a time in each. A change of git may wait minutes for GitHub, and a preview waits for nobody
TASKS = {}

class Cancelled(Exception):
    pass

class Failed(Exception):
    """Something a person can read and act on."""

def task(id, name, about, *, fields=(), preview=True, schedule=None, lane="work", group="", touches="", spares=""):
    """Declares a task. `touches` and `spares` say, in the words of the page, what it changes and what it never does."""
    def keep(run):
        TASKS[id] = {"id": id, "name": name, "about": about, "fields": list(fields), "preview": preview, "schedule": schedule,
                     "lane": lane, "group": group, "touches": touches, "spares": spares, "run": run}
        return run
    return keep

def number(id, label, default, low, high, unit=""):
    return {"id": id, "type": "number", "label": label, "default": default, "min": low, "max": high, "unit": unit}

def switch(id, label, default):
    return {"id": id, "type": "switch", "label": label, "default": default}

def choice(id, label, default, *options):
    return {"id": id, "type": "choice", "label": label, "default": default, "options": [{"id": i, "label": text} for i, text in options]}

def text(id, label, pattern, hint, default=""):
    return {"id": id, "type": "text", "label": label, "pattern": pattern, "hint": hint, "default": default}

def sh(*command, input=None, timeout=600, ok=(0,), env=None):
    """Runs a program without a shell and returns what it printed."""
    res = subprocess.run(command, capture_output=True, text=True, input=input, timeout=timeout, env={**os.environ, **env} if env else None)
    if res.returncode not in ok:
        raise Failed(f"{command[0]} failed: {(res.stderr or res.stdout).strip()[-600:]}")
    return res.stdout

def kubectl(*args, **kw):
    return json.loads(sh("k3s", "kubectl", *args, "-o", "json", **kw))

def call(method, path, body=None, raw=None, timeout=40):
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(OPS + path, data, {"Authorization": f"Bearer {TOKEN.read_text().strip()}"}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        got = res.read()
        return json.loads(got) if got else None

class Job:
    """One run. What it says appears on the page as it is said."""

    def __init__(self, run, send=None):
        self.id, self.params, self.preview, self.waiting = run["id"], run["params"], run["preview"], []
        self.send, self.sent, self.stop, self.done = send or (lambda said: call("POST", f"/runs/{self.id}", said) or {}), 0, False, None

    def say(self, message, level="info"):
        self.waiting.append({"text": message, "level": level})
        self.flush()

    def progress(self, part):
        self.done = round(min(max(part, 0), 1), 3)
        self.flush()

    def flush(self, force=False, **more):
        """At most two messages a second. Every one of them asks whether to stop."""
        if not force and time.monotonic() - self.sent < 0.5:
            return
        said = {"events": self.waiting, **({"progress": self.done} if self.done is not None else {}), **more}
        for wait in (1, 3, 10, 30, 60, None):  # ops may be restarting, perhaps because of this very run
            try:
                self.stop = self.send(said).get("stop", False)
                break
            except (OSError, ValueError):
                if wait is None:
                    raise
                time.sleep(wait)
        self.waiting, self.sent = [], time.monotonic()

    def check(self):
        """Called between steps, where it is safe to stop."""
        self.flush()
        if self.stop:
            raise Cancelled

def perform(job, entry):
    try:
        # ops already checked, but ops could be lying: nothing outside the limits runs here.
        if not entry or job.preview and not entry["preview"]:
            raise Failed("This server does not do that.")
        job.params = clean(entry["fields"], job.params)
        out = entry["run"](job) or {}
        job.flush(True, state="done", summary=out.get("summary", "Done"), result=out.get("result"), **({"freed": int(out["freed"])} if out.get("freed") is not None else {}))
    except Cancelled:
        job.say("Stopped here, as asked.", "warn")
        job.flush(True, state="cancelled", summary="Stopped")
    except (Failed, Bad, subprocess.TimeoutExpired) as e:
        job.waiting.append({"text": str(e), "level": "error"})
        job.flush(True, state="failed", summary=str(e).splitlines()[0][:200])
    except Exception as e:
        traceback.print_exc()
        job.waiting.append({"text": f"{type(e).__name__}: {e}", "level": "error"})
        job.flush(True, state="failed", summary="Stopped by an error in the task itself")

busy = {lane: False for lane in LANES}

def lane_of(name):
    while True:
        try:
            run = call("GET", f"/next?lane={name}&wait=20")
        except (OSError, ValueError):
            time.sleep(5)
            continue
        if run:
            busy[name] = True
            try:
                perform(Job(run), TASKS.get(run["task"]))
            except Exception:
                traceback.print_exc()
            busy[name] = False

def version():
    return sh("git", "-C", str(HOME), "log", "-1", "--format=%h", "--", ".", "../changes", "../platform/ops").strip()

following = threading.Lock()
def follow_main():
    """Takes the newest main. New code of its own waits for an idle moment, and then the service starts again and introduces itself."""
    if str(HOME) != "/opt/homelab/agent":  # never on the copy that somebody is writing in
        return
    git, code = ("git", "-C", str(HOME)), (".", "../changes", "../platform/ops")
    with following:
        sh(*git, "fetch", "-q", "--depth=50", "origin", "main")
        if not sh(*git, "diff", "--name-only", "HEAD", "FETCH_HEAD").strip():
            return
        mine = sh(*git, "diff", "--name-only", "HEAD", "FETCH_HEAD", "--", *code).strip()
        if mine and any(busy.values()):
            return
        before = sh(*git, "rev-parse", "HEAD").strip()
        sh(*git, "reset", "-q", "--hard", "FETCH_HEAD")
        if mine:
            if subprocess.run([sys.executable, "-B", str(HOME / "agent.py"), "tasks"], capture_output=True).returncode:
                sh(*git, "reset", "-q", "--hard", before)
                return print("the new version does not start, staying on this one", file=sys.stderr, flush=True)
            os._exit(0)

def every(seconds, what, *args):
    while True:
        try:
            what(*args)
        except Exception as e:
            print(f"{what.__name__}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(seconds)

def known():
    return [{k: v for k, v in t.items() if k != "run"} for t in TASKS.values()]

def learn(name, value):
    call("PUT", f"/facts/{name}", value)

def main():
    import facts
    while True:
        try:
            call("POST", "/hello", {"version": version(), "tasks": known()})
            break
        except (OSError, ValueError) as e:
            print("waiting for ops:", e, file=sys.stderr, flush=True)
            time.sleep(5)
    for seconds, what in facts.EVERY:
        threading.Thread(target=every, args=(seconds, what), daemon=True).start()
    threading.Thread(target=every, args=(300, follow_main), daemon=True).start()
    for name in LANES:
        threading.Thread(target=lane_of, args=(name,), daemon=True).start()
    threading.Event().wait()

if __name__ == "__main__":
    sys.modules["agent"] = sys.modules["__main__"]  # the tasks import this module by its name
    import tasks  # noqa: F401  these four fill TASKS
    import library  # noqa: F401
    import gitops  # noqa: F401
    import repairs  # noqa: F401
    match sys.argv[1:]:
        case []:
            main()
        case ["tasks"]:
            print(json.dumps(known(), indent=1))
        case ["preview" | "run" as how, name, *params]:  # by hand, on the server, without Core
            entry = TASKS[name]
            given = {**{f["id"]: f["default"] for f in entry["fields"]}, **json.loads(params[0] if params else "{}")}
            perform(Job({"id": 0, "params": given, "preview": how == "preview"}, lambda said: print(json.dumps(said, indent=1)) or {}), entry)
        case _:
            sys.exit("agent.py [tasks | preview <task> [json] | run <task> [json]]")
