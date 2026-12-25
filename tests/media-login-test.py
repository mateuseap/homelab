"""Runs apps/media/login.py against fake apps. Usage: python3 tests/media-login-test.py"""
import http.client
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent.parent / "apps/media"))
for app in ("RADARR", "SONARR", "PROWLARR", "JELLYFIN", "BAZARR"):
    os.environ[f"{app}_USER"], os.environ[f"{app}_PASSWORD"] = "admin", f"pw-{app}&="
import login  # noqa: E402

seen = []
GUEST, allowed = "ana@x.com", ["ana@x.com"]
users = [{"Name": "Admin", "Id": "u", "Configuration": {"SubtitleMode": "Smart", "Theme": "y"},
          "Policy": {"IsAdministrator": True, "IsDisabled": False, "IsHidden": True}}]
CSS = b".a{}"
BAZARR = b'<head><script>{"apiKey": "k"}</script></head>'
FORM = b'<form method="POST"><input type="password"></form>'
ARR = PAGE = b"<html><body>" + FORM + b"<p>app</p><div hidden>" + FORM + b"</div></body></html>"  # Sonarr has two
SEERR = (b'<html><body><div><div><div><p>app</p><div class="px-10 py-8"><input type="password"></div>'
         b"</div></div></div><div data-rht-toaster></div><script>react()</script></body></html>")


class Fake(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/login":
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(PAGE)
        if self.path in ("/web/index.html", "/Branding/Css"):
            self.send_response(200 if self.path != "/Branding/Css" or CSS else 204)
            self.end_headers()
            return self.wfile.write(CSS if self.path == "/Branding/Css" else b"<head></head><body>jf</body>")
        if self.path == "/":
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(BAZARR if "bazarr=ok" in self.headers.get("Cookie", "") else b"password form")
        if self.path == "/Users":
            return self.answer(users)
        if self.path == "/allowed/jellyfin":
            return self.answer(allowed)
        if self.path == "/check":  # the access list: the guest only opens the media apps with accounts
            who, host = self.headers["X-Auth-Request-Email"], self.headers["X-Forwarded-Host"].split(".")[0]
            self.send_response(200 if who == "me@x.com" or host in ("jellyfin", "seerr", "unknown") else 403)
            self.send_header("X-Access", "owner" if who == "me@x.com" else "guest")
            return self.end_headers()
        who = {"sso=good": "me@x.com", "sso=guest": GUEST}.get(self.headers.get("Cookie"))
        self.send_response(202 if who else 401)
        if who:
            self.send_header("X-Auth-Request-Email", who)
        self.end_headers()

    def answer(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        seen.append((self.path, body, self.headers.get("Authorization", "")))
        if self.path == "/Users/New":
            users.append({"Name": json.loads(body)["Name"], "Id": "g", "Configuration": {"SubtitleMode": "Default", "Theme": "x"},
                          "Policy": {"IsAdministrator": False, "IsDisabled": False, "IsHidden": True}})
            return self.answer(users[-1])
        if self.path == "/Users/g/Policy":
            users[-1]["Policy"] = json.loads(body)
        if self.path.startswith("/Users/") and self.path != "/Users/AuthenticateByName":
            self.send_response(204)
            return self.end_headers()
        ok = ("pw-" in body or GUEST in body) and "wrong" not in body
        bazarr = self.path.startswith("/api/system/account")
        self.send_response(204 if ok and bazarr else 200 if ok else 401)
        if (ok or bazarr) and self.path != "/Users/AuthenticateByName":
            self.send_header("Set-Cookie", "a=1; Path=/; HttpOnly")
            self.send_header("Set-Cookie", "b=2; Path=/")
        self.end_headers()
        self.wfile.write(json.dumps({"AccessToken": "t", "User": {"Id": "u"}, "ServerId": "s"}).encode())

    def log_message(self, *_):
        pass


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"127.0.0.1:{server.server_port}"


fake = serve(Fake)
real_call = login.call
login.GATE = fake
login.call = lambda host, *a, **k: real_call(fake, *a, **k)
login.Handler.log_message = lambda *_: None
bridge = serve(login.Handler)


def ask(host, method="GET", path="/google", cookie="sso=good", body=None, ctype="application/json"):
    conn = http.client.HTTPConnection(bridge, timeout=5)
    headers = {"Host": f"{host}.lab.example.com", **({"Cookie": cookie} if cookie else {})}
    if body is not None:
        headers["Content-Type"] = ctype
    conn.request(method, path, body, headers)
    res = conn.getresponse()
    return res.status, res.headers, res.read()


for app, path in {"radarr": "/login", "sonarr": "/login", "prowlarr": "/login", "seerr": "/api/v1/auth/jellyfin",
                  "bazarr": "/api/system/account?action=login"}.items():
    seen.clear()
    status, headers, _ = ask(app)
    assert (status, headers["Location"], len(headers.get_all("Set-Cookie"))) == (302, "/", 2), app
    assert seen[0][0] == path, seen
    assert all(c.endswith("; Secure") for c in headers.get_all("Set-Cookie"))
assert "rememberMe=true" in seen[0][1] or seen[0][0] != "/login"
assert "password=pw-RADARR%26%3D" in (ask("radarr"), seen[-1][1])[1], "the password must be form encoded"

seen.clear()
for cookie in (None, "sso=bad"):  # a pod that skips Traefik gets nothing
    for app in ("radarr", "seerr", "jellyfin"):
        assert ask(app, cookie=cookie)[0] == 401
    assert ask("jellyfin", "POST", "/google", cookie, '{"device":"abcdefgh"}')[0] == 401
assert not seen, "no login may happen without a Google session"

assert ask("unknown")[0] == 404
for app in ("radarr", "sonarr", "prowlarr", "seerr", "bazarr"):  # the login page is open and has the button
    PAGE = {"seerr": SEERR, "bazarr": b'<link rel="stylesheet" href="./a.css"><script>react()</script><p>app</p>'}.get(app, ARR)
    status, _, page = ask(app, path="/login?returnUrl=/", cookie=None)
    assert status == 200 and b'href="/google"' in page and (b"<p>app</p>" in page or app == "bazarr"), app
    assert b"password" not in page and b"react()" not in page, app
    assert page.count(b'<div class="stage" aria-hidden="true">') == (app != "seerr"), app  # Seerr has its own slideshow
    assert b"prefers-reduced-motion" in page or app == "seerr", app
assert b'<link rel="stylesheet" href="./a.css">' in page
# Bazarr's page: a live session gets it as is, anything else goes through Google and a new session
assert ask("bazarr", path="/movies/1", cookie="sso=good; bazarr=ok")[::2] == (200, BAZARR.replace(b"<head>", b"<head>" + login.BAZARR_LEAVES))
for cookie in (None, "sso=good", "sso=good; bazarr=old"):
    status, headers, page = ask("bazarr", path="/movies/1", cookie=cookie)
    assert (status, headers["Location"], page) == (302, "/google", b""), cookie
for path in ("/web/", "/web/index.html"):  # Jellyfin's page, open, with its CSS already inside
    assert ask("jellyfin", path=path, cookie=None)[::2] == (200, b"<head><style>.a{}" + login.AURORA.encode() + b"</style></head><body>jf</body>")
CSS = b""
assert ask("jellyfin", path="/web/", cookie=None)[::2] == (200, b"<head><style>" + login.AURORA.encode() + b"</style></head><body>jf</body>")
assert ask("radarr", path="/web/", cookie=None)[0] == 404
assert ask("jellyfin", path="/login")[0] == 404 and ask("radarr", path="/other")[0] == 404
PAGE = b"<html><body>a page without the form</body>"
assert ask("radarr", path="/login", cookie=None)[0] == 502, "an unknown page must not be shown"
status, headers, page = ask("jellyfin", path="/google")
assert status == 200 and b"jellyfin_credentials" in page and "default-src 'none'" in headers["Content-Security-Policy"]
status, _, body = ask("jellyfin", "POST", "/google", body='{"device":"abcdefgh"}')
assert (status, json.loads(body)) == (200, {"token": "t", "user": "u", "server": "s"})
assert 'DeviceId="abcdefgh"' in seen[-1][2]
for bad in ('{"device":"a\\", Token=\\"x"}', '{"device":1}', "[]", "x", '{"device":"%s"}' % ("a" * 3000)):
    assert ask("jellyfin", "POST", "/google", body=bad)[0] == 400, bad
assert ask("jellyfin", "POST", "/google", body='{"device":"abcdefgh"}', ctype="text/plain")[0] == 400
assert ask("radarr", "POST", "/google", body='{"device":"abcdefgh"}')[0] == 404

# A guest gets an account of their own, once, without administration, and only where the list allows
seen.clear()
assert ask("radarr", cookie="sso=guest")[0] == 401 and not seen
for _ in range(2):
    assert ask("jellyfin", "POST", "/google", "sso=guest", '{"device":"abcdefgh"}')[0] == 200
    assert ask("seerr", cookie="sso=guest")[0] == 302
created = [json.loads(b) for p, b, _ in seen if p == "/Users/New"]
assert [c["Name"] for c in created] == [GUEST] and len(created[0]["Password"]) == 64
assert [json.loads(b) for p, b, _ in seen if p.startswith("/Users/Configuration")] == [{"SubtitleMode": "Smart", "Theme": "x"}]
last = [json.loads(b) for p, b, _ in seen if p == "/api/v1/auth/jellyfin"][-1]
assert last == {"username": GUEST, "password": created[0]["Password"], "email": GUEST}, "never the owner's account"
assert not any("pw-JELLYFIN" in b for p, b, a in seen if "Jellyfin Web" in a)
login.close_accounts()
assert not users[-1]["Policy"]["IsDisabled"], "still on the list"
allowed.clear()
login.close_accounts()
assert users[-1]["Policy"]["IsDisabled"] and not users[0]["Policy"]["IsDisabled"], "the guest's account closes, never the owner's"
assert ask("jellyfin", "POST", "/google", "sso=guest", '{"device":"abcdefgh"}')[0] == 200 and not users[-1]["Policy"]["IsDisabled"]
users[-1]["Policy"]["IsAdministrator"] = True
assert ask("jellyfin", "POST", "/google", "sso=guest", '{"device":"abcdefgh"}')[0] == 502, "an administrator is not a guest"

os.environ["RADARR_PASSWORD"] = "wrong"
os.environ["JELLYFIN_PASSWORD"] = os.environ["BAZARR_PASSWORD"] = "wrong"
assert ask("radarr")[0] == 502 and ask("seerr")[0] == 502 and ask("bazarr")[0] == 502
assert ask("jellyfin", "POST", "/google", body='{"device":"abcdefgh"}')[0] == 502
print("media login: all checks passed")
