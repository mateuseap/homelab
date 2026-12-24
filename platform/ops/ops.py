"""Schedule, history and live progress of everything that is done to the homelab. Core shows it.

Two doors. The browser's (/api/ops) comes through the Google gate and only answers the owner. The agent's
is for the host: it asks for work, says how it goes and leaves facts, with a token. Nothing here can change
the server: a run is the name of a task the agent already knows, with values inside the limits it declared.
"""
import calendar
import hmac
import json
import os
import queue
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import cluster

CORE = "https://core.lab.mateuseap.com"
HERE = timezone(timedelta(hours=-3))  # Recife, which has no daylight saving time. The image has no time zone data
KEEP_DAYS, KEEP_EVENTS, LATE = 365, 2000, 6 * 3600
OVER = ("done", "failed", "cancelled")
FILE = re.compile(r"[a-z0-9][a-z0-9._-]{0,80}\.(jpg|png|webp)")

SCHEMA = """
create table if not exists runs (id integer primary key autoincrement, task text not null, params text not null, preview integer not null,
  by text not null, state text not null, created real not null, started real, ended real, progress real, freed integer, summary text, result text);
create index if not exists runs_task on runs (task, id);
create table if not exists events (run integer not null, n integer not null, at real not null, level text not null, text text not null, primary key (run, n)) without rowid;
create table if not exists routines (task text primary key, enabled integer not null, schedule text not null, params text not null, due real);
create table if not exists facts (name text primary key, at real not null, value text not null);
"""

class Bad(ValueError):
    """What the browser or the agent sent is not acceptable. The text is shown."""

class Hub:
    """Everyone who is watching. A slow reader loses its place and starts again, instead of holding the others."""

    def __init__(self):
        self.watchers, self.lock = set(), threading.Lock()

    def send(self, kind, data):
        message = f"event: {kind}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()
        with self.lock:
            for q in list(self.watchers):
                try:
                    q.put_nowait(message)
                except queue.Full:
                    self.watchers.discard(q)
                    q.closed = True

    def join(self):
        q = queue.Queue(500)
        q.closed = False
        with self.lock:
            self.watchers.add(q)
        return q

    def leave(self, q):
        with self.lock:
            self.watchers.discard(q)

def clean(fields, given):
    """The values of a task, each inside the limits the agent declared."""
    if not isinstance(given, dict) or set(given) - {f["id"] for f in fields}:
        raise Bad("There is a field this task does not have.")
    out = {}
    for f in fields:
        value, name = given.get(f["id"], f.get("default")), f.get("label", f["id"])
        if f["type"] == "number":
            if isinstance(value, bool) or not isinstance(value, int) or not f["min"] <= value <= f["max"]:
                raise Bad(f"{name} goes from {f['min']} to {f['max']}.")
        elif f["type"] == "switch":
            if not isinstance(value, bool):
                raise Bad(f"{name} is on or off.")
        elif f["type"] == "choice":
            if value not in [o["id"] for o in f["options"]]:
                raise Bad(f"{name} is not one of the options.")
        elif not isinstance(value, str) or not re.fullmatch(f["pattern"], value):
            raise Bad(f.get("hint") or f"{name} is not valid.")
        out[f["id"]] = value
    return out

def next_time(schedule, after):
    """When a schedule is due again. {every: hour|day|week|month, at: "04:30", on: weekday 0-6 or day 1-28}"""
    now = datetime.fromtimestamp(after, HERE)
    hour, minute = map(int, schedule["at"].split(":"))
    if schedule["every"] == "hour":
        t = now.replace(minute=minute, second=0, microsecond=0)
        return (t if t > now else t + timedelta(hours=1)).timestamp()
    t = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if schedule["every"] == "week":
        t += timedelta(days=(schedule["on"] - t.weekday()) % 7)
    if schedule["every"] == "month":
        t = t.replace(day=schedule["on"])
        return (t if t > now else t + timedelta(days=calendar.monthrange(t.year, t.month)[1])).timestamp()
    return (t if t > now else t + timedelta(days=7 if schedule["every"] == "week" else 1)).timestamp()

def clean_schedule(s):
    try:
        every, at, on = s["every"], s["at"], s.get("on")
        good = re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at) and (
            every in ("hour", "day") or type(on) is int and (every == "week" and 0 <= on <= 6 or every == "month" and 1 <= on <= 28))
    except (KeyError, TypeError, AttributeError):
        good = False
    if not good:
        raise Bad("This schedule is not valid.")
    return {"every": every, "at": at, **({"on": on} if every in ("week", "month") else {})}

class Store:
    """One file, one connection, one lock. ponytail: enough for one owner and one agent."""

    def __init__(self, path, hub, clock=time.time):
        self.db, self.lock, self.hub, self.clock = sqlite3.connect(path, check_same_thread=False, isolation_level=None), threading.RLock(), hub, clock
        self.db.row_factory = sqlite3.Row
        self.db.executescript("pragma journal_mode=wal;" + SCHEMA)
        self.work, self.seen, self.version, self.stop = threading.Condition(self.lock), 0, None, set()
        self.tasks = {t["id"]: t for t in (self.fact("tasks") or {"value": []})["value"]}

    def rows(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    # Facts: the last thing the agent said about something.

    def fact(self, name):
        row = next(iter(self.rows("select at, value from facts where name=?", name)), None)
        return row and {"at": row["at"], "value": json.loads(row["value"])}

    def learn(self, name, value):
        self.rows("insert or replace into facts values (?,?,?)", name, self.clock(), json.dumps(value))
        self.hub.send("fact", {"name": name, "at": self.clock()})

    # Routines: a task with a schedule.

    def hello(self, version, tasks):
        """The agent has started. What it had in its hands before is lost."""
        with self.lock:
            self.version, self.tasks = version, {t["id"]: t for t in tasks}
            self.learn("tasks", tasks)
            for r in self.rows("select id from runs where state='running'"):
                self.report(r["id"], {"events": [{"level": "error", "text": "The agent restarted in the middle of this."}], "state": "failed", "summary": "Interrupted"})
        self.hub.send("routines", self.routines())

    def routine(self, task):
        t = self.tasks[task]
        row = next(iter(self.rows("select * from routines where task=?", task)), None)
        params = {f["id"]: f.get("default") for f in t["fields"]}
        if row:  # a field that changed since goes back to its default
            for f in t["fields"]:
                try:
                    params.update(clean([f], {f["id"]: json.loads(row["params"])[f["id"]]}))
                except (Bad, KeyError):
                    pass
            return {"enabled": bool(row["enabled"]), "schedule": json.loads(row["schedule"]), "params": params, "due": row["due"] if row["enabled"] else None}
        return {"enabled": False, "schedule": t["schedule"], "params": params, "due": None}

    def routines(self):
        with self.lock:
            last = {r["task"]: r for r in self.rows("select * from runs where id in (select max(id) from runs where preview=0 and state in ('done','failed') group by task)")}
            return [{**t, **self.routine(i), "last": self.brief(last[i]) if i in last else None} for i, t in self.tasks.items() if t.get("schedule")]

    def configure(self, task, given):
        t = self.tasks.get(task)
        if not t or not t.get("schedule"):
            raise Bad("There is no such routine.")
        now = self.routine(task)
        enabled, schedule, params = given.get("enabled", now["enabled"]), clean_schedule(given.get("schedule", now["schedule"])), clean(t["fields"], given.get("params", now["params"]))
        if not isinstance(enabled, bool):
            raise Bad("A routine is on or off.")
        self.rows("insert or replace into routines values (?,?,?,?,?)", task, enabled, json.dumps(schedule), json.dumps(params), next_time(schedule, self.clock()))
        self.hub.send("routines", self.routines())

    def tick(self):
        """Starts what is due. After a long stop, what is too late waits for its next turn."""
        now = self.clock()
        for r in self.rows("select * from routines where enabled=1 and due<=?", now):
            self.rows("update routines set due=? where task=?", next_time(json.loads(r["schedule"]), now), r["task"])
            if r["task"] in self.tasks and now - r["due"] < LATE:
                try:
                    self.start(r["task"], self.routine(r["task"])["params"], by="schedule")
                except Bad as e:
                    print("not started:", r["task"], e, file=sys.stderr, flush=True)
        old = now - KEEP_DAYS * 86400
        self.rows("delete from events where run in (select id from runs where created<?)", old)
        self.rows("delete from runs where created<?", old)

    # Runs.

    def brief(self, r):
        return {**{k: r[k] for k in ("id", "task", "by", "state", "created", "started", "ended", "progress", "freed", "summary")}, "preview": bool(r["preview"]),
                "params": json.loads(r["params"]), "name": self.tasks.get(r["task"], {}).get("name", r["task"])}

    def run(self, number, after=0):
        row = next(iter(self.rows("select * from runs where id=?", number)), None)
        return row and {**self.brief(row), "result": json.loads(row["result"] or "null"), "events": [dict(e) for e in self.rows("select n, at, level, text from events where run=? and n>? order by n", number, after)]}

    def runs(self, before=None, task=None, limit=40, previews=False):
        where, args = ["1"], []
        for sql, value in (("id<?", before), ("task=?", task)):
            if value is not None:
                where.append(sql)
                args.append(value)
        if not previews:
            where.append("preview=0")
        return [self.brief(r) for r in self.rows(f"select * from runs where {' and '.join(where)} order by id desc limit ?", *args, limit)]

    def active(self):
        return [self.brief(r) for r in self.rows("select * from runs where state in ('queued','running') order by id")]

    def start(self, task, params, preview=False, by="you"):
        t = self.tasks.get(task)
        if not t:
            raise Bad("The agent does not know this task.")
        if preview and not t.get("preview"):
            raise Bad("This task has no preview.")
        params = clean(t["fields"], params)
        with self.work:
            if any(r["task"] == task and r["preview"] == preview for r in self.active()):
                raise Bad("This is already waiting or running.")
            number = self.db.execute("insert into runs (task, params, preview, by, state, created) values (?,?,?,?,'queued',?)", (task, json.dumps(params), preview, by, self.clock())).lastrowid
            self.work.notify_all()
        run = self.run(number)
        self.hub.send("run", {k: v for k, v in run.items() if k not in ("events", "result")})
        return run

    def take(self, lane, wait):
        """The next run of a lane, for the agent. Waits a little, so that it starts at once."""
        until = time.monotonic() + wait
        with self.work:
            while True:
                for r in self.rows("select * from runs where state='queued' order by id"):
                    if lane == ("look" if r["preview"] else self.tasks.get(r["task"], {}).get("lane", "work")):
                        self.rows("update runs set state='running', started=? where id=?", self.clock(), r["id"])
                        run = self.run(r["id"])
                        self.hub.send("run", {k: v for k, v in run.items() if k not in ("events", "result")})
                        return run
                left = until - time.monotonic()
                if left <= 0:
                    return None
                self.work.wait(left)

    def report(self, number, said):
        """What the agent says about a run. Answers whether it should stop."""
        with self.lock:
            row = next(iter(self.rows("select * from runs where id=?", number)), None)
            if not row or row["state"] in OVER:
                return {"stop": True}
            last = self.rows("select coalesce(max(n),0) from events where run=?", number)[0][0]
            fresh = []
            for e in said.get("events", []):
                if last < KEEP_EVENTS:
                    last += 1
                    fresh.append({"n": last, "at": self.clock(), "level": str(e.get("level", "info"))[:10], "text": str(e["text"])[:2000]})
                    self.rows("insert into events values (?,?,?,?,?)", number, *fresh[-1].values())
            changes = {k: said[k] for k in ("progress", "freed", "summary") if k in said}
            if "result" in said:
                changes["result"] = json.dumps(said["result"])
            if said.get("state") in OVER:
                changes |= {"state": said["state"], "ended": self.clock(), "progress": 1 if said["state"] == "done" else row["progress"]}
            for k, v in changes.items():
                self.rows(f"update runs set {k}=? where id=?", v, number)
            stop = number in self.stop
            if said.get("state") in OVER:
                self.stop.discard(number)
        if fresh:
            self.hub.send("events", {"run": number, "events": fresh})
        if changes:
            self.hub.send("run", self.brief(self.rows("select * from runs where id=?", number)[0]))
        if said.get("state") in OVER and not row["preview"] and self.tasks.get(row["task"], {}).get("schedule"):
            self.hub.send("routines", self.routines())
        return {"stop": stop}

    def cancel(self, number):
        with self.lock:
            row = next(iter(self.rows("select state from runs where id=?", number)), None)
            if not row or row["state"] in OVER:
                raise Bad("This is already over.")
            if row["state"] == "queued":
                self.report(number, {"state": "cancelled", "summary": "Cancelled before it started"})
            self.stop.add(number)

    def agent(self):
        return {"seen": self.seen or None, "alive": self.clock() - self.seen < 90, "version": self.version}

    def state(self):
        return {"agent": self.agent(), "tasks": list(self.tasks.values()), "routines": self.routines(), "active": self.active(), "runs": self.runs(limit=30),
                "facts": {r["name"]: r["at"] for r in self.rows("select name, at from facts where name!='tasks'")}}

class Handler(BaseHTTPRequestHandler):
    timeout, protocol_version = 60, "HTTP/1.1"
    store = hub = view = None

    def body(self, limit):
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 <= size <= limit:
            raise Bad("Too big.")
        return self.rfile.read(size)

    def json(self, status, data):
        self.reply(status, json.dumps(data, separators=(",", ":")).encode(), "application/json")

    def reply(self, status, body=b"", kind="text/plain", extra=()):
        self.send_response_only(status)
        for k, v in (("Content-Type", kind), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("Content-Length", str(len(body))), *extra):
            self.send_header(k, v)
        if status >= 400:  # the body may still be in the pipe
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        url = urlsplit(self.path)
        try:
            if url.path == "/healthz":
                return self.reply(200)
            self.answer([p for p in url.path.split("/") if p], {k: v[0] for k, v in parse_qs(url.query).items()})
        except Bad as e:
            self.json(400, {"error": str(e)})
        except (ValueError, KeyError, TypeError, AttributeError):
            self.json(400, {"error": "This request is not valid."})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def log_message(self, *_):
        pass

class Browser(Handler):
    def answer(self, path, query):
        # Traefik drops what the visitor sends in this header and writes what the Google gate answered.
        if self.headers.get("X-Auth-Request-Email", "").strip().lower() != self.server.owner:
            return self.reply(403)
        if self.command != "GET" and self.headers.get("Origin") != CORE:  # the other sites of this domain count as the same site for the cookie
            return self.reply(403)
        s = self.store
        match self.command, *path[2:]:
            case "GET", "state":
                self.json(200, {**s.state(), "cluster": self.view.last})
            case "GET", "stream":
                self.stream()
            case "GET", "runs":
                self.json(200, s.runs(int(query["before"]) if "before" in query else None, query.get("task"), min(int(query.get("limit", 40)), 100)))
            case "GET", "runs", number:
                run = s.run(int(number), int(query.get("after", 0)))
                self.json(200, run) if run else self.reply(404)
            case "POST", "runs":
                asked = json.loads(self.body(65536))
                self.json(201, s.start(asked["task"], asked.get("params", {}), bool(asked.get("preview"))))
            case "DELETE", "runs", number:
                s.cancel(int(number))
                self.reply(204)
            case "PUT", "routines", task:
                s.configure(task, json.loads(self.body(65536)))
                self.reply(204)
            case "GET", "facts", name:
                fact = s.fact(name)
                self.json(200, fact) if fact else self.reply(404)
            case "GET", "files", name if FILE.fullmatch(name):
                try:
                    with open(f"{self.server.files}/{name}", "rb") as f:
                        self.reply(200, f.read(), "image/" + name.rsplit(".")[-1].replace("jpg", "jpeg"), [("Cache-Control", "private, max-age=86400")])
                except FileNotFoundError:
                    self.reply(404)
            case _:
                self.reply(404)

    def stream(self):
        """Everything that changes, as it changes. Ends by itself so that the gate checks the visitor again."""
        q = self.hub.join()
        self.send_response_only(200)
        for k, v in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("X-Accel-Buffering", "no"), ("Connection", "close")):
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(b"retry: 2000\n\n")
            until = time.monotonic() + 600
            while time.monotonic() < until and not q.closed:
                try:
                    self.wfile.write(q.get(timeout=15))
                except queue.Empty:
                    self.wfile.write(f"event: agent\ndata: {json.dumps(self.store.agent())}\n\n".encode())
        finally:
            self.hub.leave(q)

class Agent(Handler):
    def answer(self, path, query):
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), self.server.token):
            return self.reply(403)
        s = self.store
        s.seen = s.clock()
        match self.command, *path:
            case "POST", "hello":
                said = json.loads(self.body(1 << 20))
                s.hello(said["version"], said["tasks"])
                self.reply(204)
            case "GET", "next":
                run = s.take(query["lane"], min(float(query.get("wait", 0)), 25))
                self.json(200, run) if run else self.reply(204)
            case "POST", "runs", number:
                self.json(200, s.report(int(number), json.loads(self.body(8 << 20))))
            case "PUT", "facts", name:
                s.learn(name, json.loads(self.body(8 << 20)))
                self.reply(204)
            case "PUT", "files", name if FILE.fullmatch(name):
                data = self.body(4 << 20)
                os.makedirs(self.server.files, exist_ok=True)
                with open(f"{self.server.files}/{name}.new", "wb") as f:
                    f.write(data)
                os.replace(f"{self.server.files}/{name}.new", f"{self.server.files}/{name}")
                self.reply(204)
            case _:
                self.reply(404)

def forever(every, what):
    while True:
        try:
            what()
        except Exception as e:  # one bad turn must not stop the clock
            print(f"{what.__qualname__}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(every() if callable(every) else every)

def main():
    hub = Hub()
    store, view = Store("/data/ops.db", hub), cluster.View(hub)
    Handler.store, Handler.hub, Handler.view = store, hub, view
    browser, agent = ThreadingHTTPServer(("", 8080), Browser), ThreadingHTTPServer(("", 8081), Agent)
    browser.daemon_threads = agent.daemon_threads = True
    with open("/etc/ops/emails") as f:
        browser.owner = f.readline().strip().lower()
    with open("/etc/agent/token") as f:
        agent.token = f"Bearer {f.read().strip()}".encode()
    browser.files = agent.files = "/data/files"
    threading.Thread(target=agent.serve_forever, daemon=True).start()
    threading.Thread(target=forever, args=(15, store.tick), daemon=True).start()
    threading.Thread(target=forever, args=(lambda: 4 if hub.watchers else 60, view.look), daemon=True).start()
    browser.serve_forever()

if __name__ == "__main__":
    main()
