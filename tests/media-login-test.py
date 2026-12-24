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
CSS = b".a{}"
BAZARR = b'{"apiKey": "k"}'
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
        self.send_response(202 if self.headers.get("Cookie") == "sso=good" else 401)
        self.end_headers()

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        seen.append((self.path, body, self.headers.get("Authorization", "")))
        ok = "pw-" in body and "wrong" not in body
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
assert b'<link rel="stylesheet" href="./a.css">' in page
# Bazarr's page: a live session gets it as is, anything else goes through Google and a new session
assert ask("bazarr", path="/movies/1", cookie="sso=good; bazarr=ok")[::2] == (200, BAZARR)
for cookie in (None, "sso=good", "sso=good; bazarr=old"):
    status, headers, page = ask("bazarr", path="/movies/1", cookie=cookie)
    assert (status, headers["Location"], page) == (302, "/google", b""), cookie
for path in ("/web/", "/web/index.html"):  # Jellyfin's page, open, with its CSS already inside
    assert ask("jellyfin", path=path, cookie=None)[::2] == (200, b"<head><style>.a{}</style></head><body>jf</body>")
CSS = b""
assert ask("jellyfin", path="/web/", cookie=None)[::2] == (200, b"<head></head><body>jf</body>")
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

os.environ["RADARR_PASSWORD"] = "wrong"
os.environ["JELLYFIN_PASSWORD"] = os.environ["BAZARR_PASSWORD"] = "wrong"
assert ask("radarr")[0] == 502 and ask("seerr")[0] == 502 and ask("bazarr")[0] == 502
assert ask("jellyfin", "POST", "/google", body='{"device":"abcdefgh"}')[0] == 502
print("media login: all checks passed")
