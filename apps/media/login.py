"""Turns a Google sign-in into the app's own session, so nobody types a password.

Traefik sends the login page of each app here. The apps keep their own login, which still
protects them from other containers and pods; only this pod knows the passwords.
"""
import http.client
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

APPS = os.environ.get("APPS_HOST", "10.42.0.1")
GATE = os.environ.get("GATE", "oauth2-proxy:4180")
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
JSON = {"Content-Type": "application/json"}


def call(host, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(host, timeout=15)
    try:
        conn.request(method, path, body, headers or {})
        res = conn.getresponse()
        return res.status, res.headers.get_all("Set-Cookie") or [], res.read()
    finally:
        conn.close()


def creds(app):
    return os.environ[f"{app}_USER"], os.environ[f"{app}_PASSWORD"]


def arr(app, port):
    user, password = creds(app)
    body = urlencode({"username": user, "password": password, "rememberMe": "true"})
    return call(f"{APPS}:{port}", "POST", "/login", body, FORM)[1]


def seerr():
    user, password = creds("JELLYFIN")
    body = json.dumps({"username": user, "password": password})
    return call(f"{APPS}:15055", "POST", "/api/v1/auth/jellyfin", body, JSON)[1]


def jellyfin(device):
    user, password = creds("JELLYFIN")
    who = f'MediaBrowser Client="Jellyfin Web", Device="Browser", DeviceId="{device}", Version="1"'
    status, _, body = call(f"{APPS}:18096", "POST", "/Users/AuthenticateByName",
                           json.dumps({"Username": user, "Pw": password}), {**JSON, "Authorization": who})
    if status != 200:
        return None
    data = json.loads(body)
    return {"token": data["AccessToken"], "user": data["User"]["Id"], "server": data["ServerId"]}


COOKIE_LOGINS = {
    "radarr": lambda: arr("RADARR", 17878),
    "sonarr": lambda: arr("SONARR", 18989),
    "prowlarr": lambda: arr("PROWLARR", 19696),
    "seerr": seerr,
}

# Jellyfin keeps its session in localStorage, so the browser itself has to store it.
JELLYFIN_PAGE = b"""<!doctype html><meta charset="utf-8"><title>Jellyfin</title><p>Entrando...</p><script>
(async () => {
  let device = localStorage.getItem("_deviceId2");
  if (!device) {
    device = btoa(navigator.userAgent + "|" + Date.now()).replaceAll("=", "1");
    localStorage.setItem("_deviceId2", device);
  }
  const res = await fetch("/google", {method: "POST", headers: {"Content-Type": "application/json"},
                                      body: JSON.stringify({device})});
  if (!res.ok) { document.querySelector("p").textContent = "Login falhou (" + res.status + ")."; return; }
  const s = await res.json();
  localStorage.setItem("jellyfin_credentials", JSON.stringify({Servers: [{
    ManualAddress: location.origin, LastConnectionMode: 2, manualAddressOnly: true, Name: "Jellyfin",
    Id: s.server, UserId: s.user, AccessToken: s.token, DateLastAccessed: Date.now()}]}));
  localStorage.setItem("enableAutoLogin", "true");
  location.replace("/web/");
})();
</script>"""


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body=b"", headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def signed_in(self):
        # Traefik already checked. Pods can reach this port without Traefik, so check again.
        cookie = self.headers.get("Cookie", "")
        return bool(cookie) and call(GATE, "GET", "/oauth2/auth", headers={"Cookie": cookie})[0] == 202

    def do_GET(self):
        if self.path == "/healthz":
            return self.reply(200, b"ok")
        if not self.signed_in():
            return self.reply(401)
        app = self.headers.get("Host", "").split(".")[0]
        if app == "jellyfin":
            return self.reply(200, JELLYFIN_PAGE, [
                ("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY"),
                ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'")])
        login = COOKIE_LOGINS.get(app)
        if not login:
            return self.reply(404)
        cookies = login()
        if not cookies:
            return self.reply(502, f"{app} recusou a senha guardada em media-logins.".encode(),
                              [("Content-Type", "text/plain; charset=utf-8")])
        # The apps are reached over plain HTTP inside the node, so they leave Secure out.
        cookies = [c if "; secure" in c.lower() else c + "; Secure" for c in cookies]
        self.reply(302, headers=[("Location", "/"), *(("Set-Cookie", c) for c in cookies)])

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if self.headers.get("Content-Type") != "application/json" or size > 2048:
            return self.reply(400)
        try:
            device = json.loads(self.rfile.read(size))["device"]
        except (ValueError, KeyError, TypeError):
            return self.reply(400)
        if not isinstance(device, str) or not re.fullmatch(r"[A-Za-z0-9+/=_-]{8,1024}", device):
            return self.reply(400)
        if self.headers.get("Host", "").split(".")[0] != "jellyfin":
            return self.reply(404)
        if not self.signed_in():
            return self.reply(401)
        session = jellyfin(device)
        self.reply(200 if session else 502, json.dumps(session).encode(), [("Content-Type", "application/json")])

    def log_message(self, fmt, *args):
        print(self.headers.get("Host") if self.headers else "-", fmt % args, flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
