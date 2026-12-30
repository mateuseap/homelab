"""Decides which Google account opens which app. Core's Access page edits the list.

Traefik asks /check after the Google gate, on every request, so a change is immediate. The owner comes
from git and opens everything, even if the list is lost. Anyone else opens what the list says and
nothing more, and an app that is not named here is only for the owner.
"""
import html
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

APPS = {f"{host}.lab.mateuseap.com": app for host, app in {
    "argo": "argocd", "grafana": "grafana", "9router": "9router", "core": "core", "jellyfin": "jellyfin",
    "seerr": "seerr", "radarr": "radarr", "sonarr": "sonarr", "prowlarr": "prowlarr", "bazarr": "bazarr", "drop": "drop",
    "licitacaonamao": "licitacao"}.items()}
try:  # the addresses closed from Core, see changes/domains.py
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hosts.json")) as f:
        APPS |= json.load(f)
except FileNotFoundError:
    pass
NEEDS = {"seerr": "jellyfin"}  # Seerr signs people in with their Jellyfin account
CORE = "https://core.lab.mateuseap.com"
EMAIL = re.compile(r"[a-z0-9._%+-]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)+")
PEOPLE = 200

DENIED = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>No access</title><style>
:root { color-scheme: light dark; --bg: #f4f3ef; --card: #fff; --text: #171613; --dim: #56534b; --line: rgb(40 34 20 / .12); }
@media (prefers-color-scheme: dark) { :root { --bg: #0d0d0c; --card: #171716; --text: #f4f3ef; --dim: #aaa8a0; --line: rgb(255 250 235 / .1); } }
body { display: grid; place-items: center; min-height: 100svh; margin: 0; padding: 16px; box-sizing: border-box; background: var(--bg); color: var(--text); font: 15px/1.5 system-ui, sans-serif; }
main { max-width: 400px; padding: 28px; border-radius: 20px; background: var(--card); box-shadow: 0 0 0 1px var(--line); }
h1 { margin: 0 0 8px; font-size: 22px; letter-spacing: -.02em; } p { margin: 0 0 20px; color: var(--dim); overflow-wrap: anywhere; } b { color: var(--text); font-weight: 500; }
a { display: inline-block; padding: 8px 14px; border-radius: 11px; box-shadow: inset 0 0 0 1px var(--line); color: inherit; text-decoration: none; }
</style></head><body><main><h1>This account has no access here</h1>
<p>You are signed in as <b>EMAIL</b>. Ask the owner to let this address in, or use another account.</p>
<a href="/oauth2/sign_out?rd=/login">Use another account</a></main></body></html>"""


class People:
    """The list, in memory and in one file. Every write replaces the whole file."""

    def __init__(self, owner, path):
        self.owner, self.path, self.lock, self.list = owner, path, threading.Lock(), {}
        try:
            with open(path) as f:
                self.list = {e: clean(apps) for e, apps in json.load(f).items() if e != owner and EMAIL.fullmatch(e)}
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, AttributeError) as e:  # nobody but the owner gets in until it is fixed
            print("the list cannot be read:", e, file=sys.stderr, flush=True)

    def allows(self, email, app):
        return email == self.owner or (app is not None and app in self.list.get(email, ()))

    def change(self, email, apps):
        """apps=None removes the person."""
        with self.lock:
            new = {e: a for e, a in self.list.items() if e != email} if apps is None else {**self.list, email: clean(apps)}
            with open(self.path + ".new", "w") as f:
                json.dump(new, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(self.path + ".new", self.path)
            self.list = new
        print(time.strftime("%FT%TZ", time.gmtime()), "access:", email, "removed" if apps is None else new[email], flush=True)


def clean(apps):
    """Known apps, once each, without the ones that miss what they depend on."""
    wanted = [a for a in dict.fromkeys(APPS.values()) if a in set(apps)]
    return [a for a in wanted if NEEDS.get(a, a) in wanted]


class Server(ThreadingHTTPServer):
    """The list has a port of its own, so the login service, which asks questions here, cannot reach it."""

    def __init__(self, port, edits):
        super().__init__(("", port), Handler)
        self.edits = edits

class Handler(BaseHTTPRequestHandler):
    people = None
    timeout = 15

    def email(self):
        # Traefik drops what the visitor sends in this header and writes what the Google gate answered.
        return self.headers.get("X-Auth-Request-Email", "").strip().lower()

    def do_GET(self):
        path, email = self.path.partition("?")[0], self.email()
        if path == "/healthz":
            return self.reply(200)
        if path == "/check":
            host = self.headers.get("X-Forwarded-Host", "").lower()
            if email and self.people.allows(email, APPS.get(host)):
                return self.reply(200, extra=[("X-Access", "owner" if email == self.people.owner else "guest")])
            print("refused:", email or "nobody", host, flush=True)
            return self.reply(403, DENIED.replace("EMAIL", html.escape(email or "nobody")).encode(), "text/html; charset=utf-8")
        if path.startswith("/allowed/"):  # for the login service, to close the sessions Jellyfin keeps by itself
            app = path.removeprefix("/allowed/")
            return self.json(200, sorted(e for e, apps in self.people.list.items() if app in apps))
        if path == "/api/access" and self.server.edits:
            return self.answer() if email == self.people.owner else self.reply(403)
        self.reply(404)

    def answer(self):
        self.json(200, {"owner": self.people.owner, "apps": list(dict.fromkeys(APPS.values())), "needs": NEEDS,
                        "people": [{"email": e, "apps": apps} for e, apps in self.people.list.items()]})

    def do_PUT(self):
        self.write(self.body)

    def do_DELETE(self):
        self.write(lambda: (parse_qs(urlsplit(self.path).query)["email"][0], None))

    def body(self):
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= 4096:
            raise ValueError("size")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data["apps"], list) or not all(isinstance(a, str) for a in data["apps"]):
            raise ValueError("apps")
        return data["email"], data["apps"]

    def write(self, read):
        # The other sites under this domain count as the same site for the cookie, so the origin is checked too.
        if self.path.partition("?")[0] != "/api/access" or not self.server.edits:
            return self.reply(404)
        if self.email() != self.people.owner or self.headers.get("Origin") != CORE:
            return self.reply(403)
        try:
            email, apps = read()
            email = email.strip().lower()
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400)
        if email == self.people.owner or not EMAIL.fullmatch(email) or (apps is not None and email not in self.people.list and len(self.people.list) >= PEOPLE):
            return self.reply(400)
        try:
            self.people.change(email, apps)
        except OSError as e:
            print("the list was not saved:", e, file=sys.stderr, flush=True)
            return self.reply(500)
        self.answer()

    def json(self, status, data):
        self.reply(status, json.dumps(data).encode(), "application/json")

    def reply(self, status, body=b"", kind="text/plain", extra=()):
        self.send_response_only(status)
        for k, v in (("Content-Type", kind), ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"), ("Content-Length", str(len(body))), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):  # one line per request of every app would drown the changes
        pass


if __name__ == "__main__":
    with open("/etc/sso/emails") as f:
        Handler.people = People(f.readline().strip().lower(), "/data/access.json")
    threading.Thread(target=Server(8081, edits=True).serve_forever, daemon=True).start()
    Server(8080, edits=False).serve_forever()
