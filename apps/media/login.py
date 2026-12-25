"""Turns a Google sign-in into the app's own session, so nobody types a password.

/login is each app's own page, with a Google button in place of the password form. It needs no
session. Jellyfin draws its own button from its branding settings, and only gets that CSS early.
/google is behind the Google gate and signs in to the app. The apps keep their own login,
which still protects them from other containers and pods; only this pod knows the passwords.

Jellyfin and Seerr give each person an account of their own, made at the first sign-in and without
administration. The other apps have a single account, so whoever may open them is an administrator there.
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

APPS = os.environ.get("APPS_HOST", "10.42.0.1")
GATE = os.environ.get("GATE", "oauth2-proxy:4180")
ACCESS = os.environ.get("ACCESS", "access.sso:8080")
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
JSON = {"Content-Type": "application/json"}


def call(host, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(host, timeout=15)
    try:
        conn.request(method, path, body, headers or {})
        res = conn.getresponse()
        return res.status, res.headers, res.read()
    finally:
        conn.close()


def cookies(headers):
    return headers.get_all("Set-Cookie") or []


def creds(app):
    return os.environ[f"{app}_USER"], os.environ[f"{app}_PASSWORD"]


def arr(app, port):
    user, password = creds(app)
    body = urlencode({"username": user, "password": password, "rememberMe": "true"})
    return cookies(call(f"{APPS}:{port}", "POST", "/login", body, FORM)[1])


def seerr(guest):
    user, password = guest_account(guest) if guest else creds("JELLYFIN")
    body = json.dumps({"username": user, "password": password, **({"email": guest} if guest else {})})
    return cookies(call(f"{APPS}:15055", "POST", "/api/v1/auth/jellyfin", body, JSON)[1])


def jellyfin(device, guest):
    return jellyfin_login(*(guest_account(guest) if guest else creds("JELLYFIN")), "Jellyfin Web", "Browser", device)


def jellyfin_login(user, password, client, name, device):
    who = f'MediaBrowser Client="{client}", Device="{name}", DeviceId="{device}", Version="1"'
    status, _, body = call(f"{APPS}:18096", "POST", "/Users/AuthenticateByName",
                           json.dumps({"Username": user, "Pw": password}), {**JSON, "Authorization": who})
    if status != 200:
        return None
    data = json.loads(body)
    return {"token": data["AccessToken"], "user": data["User"]["Id"], "server": data["ServerId"]}


class Admin:
    """The owner's session in Jellyfin, kept to manage the guests' accounts."""
    token = None

    @classmethod
    def ask(cls, method, path, body=None):
        for fresh in (False, True):
            if fresh or not cls.token:
                session = jellyfin_login(*creds("JELLYFIN"), "Homelab", "Login service", "homelab-login-service")
                cls.token = session and session["token"]
            status, _, answer = call(f"{APPS}:18096", method, path, json.dumps(body) if body is not None else None,
                                     {**JSON, "Authorization": f'MediaBrowser Token="{cls.token}"'})
            if status != 401:
                break
        if status not in (200, 204):
            raise RuntimeError(f"Jellyfin answered {status} to {method} {path.split('?')[0]}")
        return json.loads(answer) if answer else None


guests = threading.Lock()


def guest_account(email):
    """The person's own account, open and without administration. Nobody types or sees its password."""
    password = hmac.new(creds("JELLYFIN")[1].encode(), email.encode(), hashlib.sha256).hexdigest()
    with guests:
        users = Admin.ask("GET", "/Users")
        user = next((u for u in users if u["Name"].lower() == email), None)
        if not user:
            user = Admin.ask("POST", "/Users/New", {"Name": email, "Password": password})
            # Starts with the owner's choice of audio and subtitles, which each person can change.
            mine = next(u for u in users if u["Name"].lower() == creds("JELLYFIN")[0].lower())["Configuration"]
            same = {k: v for k, v in mine.items() if k.startswith("Subtitle") or k in ("AudioLanguagePreference", "PlayDefaultAudioTrack")}
            Admin.ask("POST", f"/Users/Configuration?userId={user['Id']}", {**user["Configuration"], **same})
        elif user["Policy"]["IsAdministrator"]:
            raise RuntimeError("a guest's address is the name of an administrator")
        if user["Policy"]["IsDisabled"] or not user["Policy"]["IsHidden"]:
            Admin.ask("POST", f"/Users/{user['Id']}/Policy", {**user["Policy"], "IsDisabled": False, "IsHidden": True})
        if not jellyfin_login(email, password, "Homelab", "Login service", "homelab-login-check"):
            Admin.ask("POST", f"/Users/Password?userId={user['Id']}", {"NewPw": password})  # the owner's password changed
    return email, password


def close_accounts():
    """Jellyfin is open to the TV apps, outside the gate. Whoever lost access loses the account, and its sessions with it."""
    with guests:
        users = [u for u in Admin.ask("GET", "/Users") if "@" in u["Name"] and not u["Policy"]["IsAdministrator"] and not u["Policy"]["IsDisabled"]]
        status, _, body = call(ACCESS, "GET", "/allowed/jellyfin")
        if status != 200:
            raise RuntimeError(f"the access list answered {status}")
        allowed = json.loads(body)
        for user in users:
            if user["Name"].lower() not in allowed:
                Admin.ask("POST", f"/Users/{user['Id']}/Policy", {**user["Policy"], "IsDisabled": True})
                print("Jellyfin account closed:", user["Name"], flush=True)


def watch():
    while True:
        try:
            close_accounts()
        except (OSError, http.client.HTTPException, RuntimeError, ValueError, KeyError) as e:
            print("could not check the Jellyfin accounts:", e, file=sys.stderr, flush=True)
        time.sleep(60)


def bazarr(_guest):
    user, password = creds("BAZARR")
    body = urlencode({"username": user, "password": password})
    status, headers, _ = call(f"{APPS}:16767", "POST", "/api/system/account?action=login", body, FORM)
    return cookies(headers) if status == 204 else None  # a refusal also sets a cookie

COOKIE_LOGINS = {
    "bazarr": bazarr,
    "radarr": lambda _guest: arr("RADARR", 17878),
    "sonarr": lambda _guest: arr("SONARR", 18989),
    "prowlarr": lambda _guest: arr("PROWLARR", 19696),
    "seerr": seerr,
}

BUTTON = """<style>
.google-button { display: flex; align-items: center; justify-content: center; gap: 12px; box-sizing: border-box;
  width: 100%; height: 44px; margin: 20px 0 4px; border: 1px solid #dadce0; border-radius: 8px; background: #fff;
  color: #1f1f1f; font: 500 14px/20px Roboto, Arial, sans-serif; text-decoration: none; transition: .15s; }
.google-button:hover { background: #f7f9fe; border-color: #a8c0f0; box-shadow: 0 1px 4px rgba(0, 0, 0, .25); }
.google-button:focus-visible { outline: 3px solid #8ab4f8; outline-offset: 2px; }
</style><a class="google-button" href="/google"><svg width="20" height="20" viewBox="0 0 48 48" aria-hidden="true">
<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>
<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>
<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>
<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>
</svg>Sign in with Google</a>"""

# What moves behind the app's own card: CSS only, in the colour of the app, about what the app does.
STAGE = """<style>
body { margin: 0; }
.stage { position: fixed; inset: 0; overflow: hidden; pointer-events: none; }
.center, .card { position: relative; z-index: 1; }
.stage i, .stage i::before { position: absolute; content: ""; }
.center { min-height: 100vh; min-height: 100dvh; align-items: center; }
.center .content { margin: 0 16px; }
.center .panel, .card { margin-top: 0; box-shadow: 0 1px 2px rgba(0, 0, 0, .12), 0 24px 60px -20px rgba(0, 0, 0, .4); animation: stage-in .7s cubic-bezier(.22, 1, .36, 1) backwards; }
@keyframes stage-in { from { opacity: 0; transform: translateY(14px) scale(.985); } }
%s
@media (prefers-reduced-motion: reduce) { .stage *, .stage *::before, .panel, .card { animation: none !important; } }
</style><div class="stage" aria-hidden="true">%s</div>"""
# A sweep over the rings, and what it finds lights up as it passes.
RADAR = STAGE % ("""
.stage { background: radial-gradient(circle, rgba(255, 194, 48, .16), transparent 62vmin), repeating-radial-gradient(circle, transparent 0 109px, rgba(214, 150, 10, .3) 109.5px 110px);
  -webkit-mask: radial-gradient(circle, #000 20%, transparent 74%); mask: radial-gradient(circle, #000 20%, transparent 74%); }
.stage i { left: calc(50% + var(--x)); top: calc(50% + var(--y)); width: 10px; height: 10px; margin: -5px; border-radius: 50%; background: #f5b71c; box-shadow: 0 0 0 5px rgba(245, 183, 28, .25); opacity: .12; animation: blip 8s linear var(--at) infinite; }
.stage i:first-child { left: 50%; top: 50%; width: 130vmax; height: 130vmax; margin: -65vmax; border-radius: 50%; background: conic-gradient(transparent 285deg, rgba(245, 183, 28, .42)); box-shadow: none; opacity: 1; animation: sweep 8s linear infinite; }
@keyframes sweep { to { transform: rotate(1turn); } }
@keyframes blip { 0% { opacity: .1; transform: scale(.6); } 2% { opacity: 1; transform: scale(1.25); } 40%, to { opacity: .1; transform: scale(.8); } }""",
  '<i></i><i style="--x:290px;--y:-170px;--at:-6.67s"></i><i style="--x:-330px;--y:120px;--at:-2.44s"></i><i style="--x:210px;--y:260px;--at:-4.86s"></i><i style="--x:-240px;--y:-250px;--at:-.97s"></i><i style="--x:470px;--y:60px;--at:-5.84s"></i>')
# A ping that goes out through the water, again and again.
SONAR = STAGE % ("""
.stage { background: radial-gradient(circle at 50% 50%, rgba(53, 197, 244, .22), transparent 60vmin); }
.stage i { left: 50%; top: 50%; width: 150vmax; height: 150vmax; margin: -75vmax; border-radius: 50%; background: radial-gradient(closest-side, transparent 88%, rgba(38, 169, 219, .5) 99.6%, transparent); animation: ping 9s linear calc(var(--n) * -1.8s) infinite; }
@keyframes ping { from { transform: scale(.08); opacity: 1; } 70% { opacity: .35; } to { transform: scale(1); opacity: 0; } }""",
  "".join(f'<i style="--n:{n}"></i>' for n in range(5)))
# A light that prowls over what there is to find.
PROWL = STAGE % ("""
.stage { background: radial-gradient(rgba(230, 102, 0, .2) 1.2px, transparent 1.6px) 50% 50% / 24px 24px; }
.stage i { left: 50%; top: 50%; width: 560px; height: 560px; margin: -280px; overflow: hidden; border-radius: 50%; background: radial-gradient(closest-side, rgba(255, 138, 48, .26), transparent);
  -webkit-mask: radial-gradient(closest-side, #000 30%, transparent); mask: radial-gradient(closest-side, #000 30%, transparent); animation: prowl 18s ease-in-out infinite; }
.stage i::before { left: 50%; top: 50%; width: 300vmax; height: 300vmax; margin: -150vmax; background: radial-gradient(rgba(230, 102, 0, .95) 2px, transparent 2.6px) 50% 50% / 24px 24px; animation: stay 18s ease-in-out infinite; }
@keyframes prowl { 0%, to { transform: translate(-34vw, -18vh); } 20% { transform: translate(-8vw, 26vh); } 42% { transform: translate(30vw, 12vh); } 60% { transform: translate(22vw, -30vh); } 80% { transform: translate(-14vw, -26vh); } }
@keyframes stay { 0%, to { transform: translate(34vw, 18vh); } 20% { transform: translate(8vw, -26vh); } 42% { transform: translate(-30vw, -12vh); } 60% { transform: translate(-22vw, 30vh); } 80% { transform: translate(14vw, 26vh); } }""", "<i></i>")
# Lines that are said, word by word, and make room for the next.
SUBTITLES = STAGE % ("""
.stage i { left: var(--x); top: var(--y); width: var(--w); height: 11px; background: linear-gradient(90deg, rgba(190, 75, 219, .42), rgba(132, 94, 247, .42));
  -webkit-mask: var(--words); mask: var(--words); --words: repeating-linear-gradient(90deg, #000 0 44px, transparent 0 53px, #000 0 77px, transparent 0 86px, #000 0 150px, transparent 0 159px, #000 0 189px, transparent 0 198px);
  animation: say 9s cubic-bezier(.4, 0, .3, 1) var(--at) infinite both; }
@keyframes say { 0% { clip-path: inset(0 100% 0 0); opacity: 1; } 26%, 74% { clip-path: inset(0); opacity: 1; transform: none; } 86%, to { clip-path: inset(0); opacity: 0; transform: translateY(-14px); } }
@media (max-width: 700px) { .stage i:nth-child(n + 3):nth-child(-n + 8) { display: none; } }""",
  "".join(f'<i style="--x:{x}%;--y:{y}%;--w:{w}px;--at:{at}s"></i>' for x, y, w, at in ((6, 14, 330, -8), (6, 18, 210, -7.2), (66, 11, 260, -4.4), (66, 15, 350, -3.6), (3, 58, 240, -2.6), (3, 62, 300, -1.8), (74, 52, 300, -6.6), (74, 56, 190, -5.8), (24, 86, 380, -5.2), (24, 90, 250, -4.4), (58, 82, 250, -1), (58, 86, 330, -.2))))
AURORA = """#loginPage { isolation: isolate; }
#loginPage::before, #loginPage::after { content: ""; position: fixed; z-index: -1; width: 130vmax; height: 130vmax; border-radius: 50%; pointer-events: none; }
#loginPage::before { left: -55vmax; top: -70vmax; background: radial-gradient(closest-side, rgba(170, 92, 195, .5), transparent); animation: aurora-a 19s ease-in-out infinite alternate; }
#loginPage::after { right: -60vmax; bottom: -80vmax; background: radial-gradient(closest-side, rgba(0, 164, 220, .42), transparent); animation: aurora-b 23s ease-in-out infinite alternate; }
@keyframes aurora-a { to { transform: translate(38vmax, 26vmax) scale(1.15); } }
@keyframes aurora-b { to { transform: translate(-42vmax, -22vmax) scale(.9); } }
@media (prefers-reduced-motion: reduce) { #loginPage::before, #loginPage::after { animation: none; } }"""
BEHIND = {"radarr": RADAR, "sonarr": SONAR, "prowlarr": PROWL, "bazarr": SUBTITLES}

# Seerr's own page, without its scripts: React would draw the password form before the button. The language
# menu needs them too, so it goes. What is left is the slideshow behind the card, rebuilt here.
SEERR_CARD = """<div class="px-10 py-8">
<h2 class="-mt-1 text-center text-lg font-bold text-neutral-200">Sign in to continue</h2>%s""" % BUTTON
SEERR_PHOTOS = """<style>[aria-label="Language Picker"] { display: none; }
.photos { position: absolute; inset: 0; overflow: hidden; }
.photos img { position: absolute; width: 100%; height: 100%; object-fit: cover; opacity: 0; transition: opacity .3s ease-in; }
.photos .on { opacity: 1; }
.photos::after { content: ""; position: absolute; inset: 0;
  background: linear-gradient(rgba(45, 55, 72, .47), rgb(26, 32, 46)); }</style><script>
(async () => {
  const photos = await (await fetch("/api/v1/backdrops")).json(), box = document.querySelector(".min-h-screen > div");
  if (!photos.length) return;
  box.className = "photos";
  let turn = 0;
  const next = () => {
    const img = new Image();
    img.alt = "";
    img.onload = () => {
      const old = box.querySelectorAll("img");
      box.append(img);
      img.offsetWidth; // starts the fade
      img.className = "on";
      setTimeout(() => old.forEach(e => e.remove()), 400);
    };
    img.src = "https://image.tmdb.org/t/p/w1280" + photos[turn++ % photos.length];
  };
  next();
  setInterval(next, 6000);
})();
</script></body>"""

def seerr_page(html):
    html = re.sub(r"<script\b.*?</script>", "", html, flags=re.S)
    html, cards = re.subn(r'<div class="px-10 py-8">.*(?=(</div>){4}<div data-rht-toaster)', lambda _: SEERR_CARD, html, flags=re.S)
    html, ends = re.subn("</body>", lambda _: SEERR_PHOTOS, html)
    return html, cards if ends == 1 else 0

# Bazarr draws its page with JavaScript, password form included. This is the same card without the form.
# Its stylesheets only bring the font.
BAZARR_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Bazarr</title>
<link rel="icon" href="/images/favicon.ico">STYLESHEETS<style>
:root { color-scheme: light dark; --page: #f1f3f5; --card: rgba(255, 255, 255, .9); --line: #dee2e6; --text: #000; --dim: #495057; }
@media (prefers-color-scheme: dark) {
  :root { --page: #141414; --card: rgba(36, 36, 36, .9); --line: #424242; --text: #c9c9c9; --dim: #828282; } }
body { margin: 0; font-family: Roboto, "open sans", "Helvetica Neue", Helvetica, Arial, sans-serif; color: var(--text); }
main { display: flex; align-items: center; justify-content: center; box-sizing: border-box; min-height: 100vh; padding: 16px;
  background: radial-gradient(80% 50% at 50% -20%, rgba(218, 119, 242, .2), transparent 70%),
    radial-gradient(80% 50% at 50% 120%, rgba(190, 75, 219, .15), transparent 70%), var(--page); }
.card { box-sizing: border-box; width: 100%; max-width: 400px; padding: 20px; border: 1px solid var(--line); border-radius: 8px;
  background: var(--card); text-align: center; box-shadow: 0 20px 40px -12px rgba(134, 46, 156, .1), 0 36px 28px -7px rgba(0, 0, 0, .05); }
.card img { display: block; margin: 0 auto 10px; }
.card h1 { margin: 0 0 10px; font-size: 22px; font-weight: 700; line-height: 1.4; }
.card p { margin: 0 0 16px; font-size: 14px; line-height: 1.45; color: var(--dim); }
.card hr { margin: 0; border: 0; border-top: 1px solid var(--line); }
</style></head><body><main><div class="card"><img src="/images/logo128.png" width="64" height="64" alt="Bazarr logo">
<h1>Bazarr</h1><p>Sign in to continue</p><hr>""" + BUTTON + "</div></main></body></html>"

# After a sign-out Bazarr goes to /login without loading it, and that would be its own page, which asks for the password.
BAZARR_LEAVES = b"""<script>for (const how of ["pushState", "replaceState"]) {
  const go = history[how];
  history[how] = function (state, title, url) {
    if (new URL(url ?? "", location).pathname === "/login") return location.replace("/login");
    return go.apply(this, arguments);
  };
}</script>"""

FORM_TAG = r"<form\b.*?</form>"

def login_page(app, port):
    status, _, body = call(f"{APPS}:{port}", "GET", "/login")
    html = body.decode()
    if app == "bazarr":
        page = BAZARR_PAGE.replace("STYLESHEETS", "".join(re.findall(r'<link rel="stylesheet"[^>]*>', html)))
        changes = 1
    elif app == "seerr":
        page, changes = seerr_page(html)
    else:
        page, changes = re.subn(FORM_TAG, lambda _: BUTTON, html, count=1, flags=re.S)
        page = re.sub(FORM_TAG, "", page, flags=re.S)  # Sonarr also has hidden password reset forms
    page = page.replace("</body>", BEHIND.get(app, "") + "</body>")
    # An update that changes the page must not bring the password form back.
    return page.encode() if status == 200 and changes == 1 and 'type="password"' not in page else None

def jellyfin_index():
    """Jellyfin loads its custom CSS after drawing the page, so the password form flashes. Send both together."""
    status, _, page = call(f"{APPS}:18096", "GET", "/web/index.html")
    css_status, _, css = call(f"{APPS}:18096", "GET", "/Branding/Css")
    return status, page.replace(b"</head>", b"<style>" + (css if css_status == 200 else b"") + AURORA.encode() + b"</style></head>", 1)

PORTS = {"radarr": 17878, "sonarr": 18989, "prowlarr": 19696, "seerr": 15055, "bazarr": 16767}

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

    def visitor(self):
        """The guest's address, "" for the owner, None for whoever may not enter."""
        # Traefik already checked. Pods can reach this port without Traefik, so check again.
        cookie = self.headers.get("Cookie", "")
        if not cookie:
            return None
        status, headers, _ = call(GATE, "GET", "/oauth2/auth", headers={"Cookie": cookie})
        email = (headers.get("X-Auth-Request-Email") or "").lower()
        if status != 202 or not email:
            return None
        status, headers, _ = call(ACCESS, "GET", "/check", headers={"X-Auth-Request-Email": email, "X-Forwarded-Host": self.headers.get("Host", "")})
        return None if status != 200 else "" if headers.get("X-Access") == "owner" else email

    def do_GET(self):
        if self.path == "/healthz":
            return self.reply(200, b"ok")
        app = self.headers.get("Host", "").split(".")[0]
        path = self.path.split("?")[0]
        if path == "/login" and app in PORTS:
            page = login_page(app, PORTS[app])
            return self.reply(200 if page else 502, page or f"A tela de login do {app} mudou.".encode(),
                              [("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY")])
        if path in ("/web/", "/web/index.html") and app == "jellyfin":
            return self.reply(*jellyfin_index(), [("Content-Type", "text/html; charset=utf-8")])
        if app == "bazarr" and path != "/google":
            # Bazarr forgets every session when it restarts, and then its own page asks for the password.
            # Only the page of a live session carries the key that its scripts use.
            page = call(f"{APPS}:16767", "GET", "/", headers={"Cookie": self.headers.get("Cookie", "")})[2]
            if b'"apiKey"' not in page:
                return self.reply(302, headers=[("Location", "/google")])
            return self.reply(200, page.replace(b"<head>", b"<head>" + BAZARR_LEAVES, 1), [("Content-Type", "text/html; charset=utf-8")])
        if path != "/google":
            return self.reply(404)
        visitor = self.visitor()
        if visitor is None:
            return self.reply(401)
        if app == "jellyfin":
            return self.reply(200, JELLYFIN_PAGE, [
                ("Content-Type", "text/html; charset=utf-8"), ("X-Frame-Options", "DENY"),
                ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'")])
        login = COOKIE_LOGINS.get(app)
        if not login:
            return self.reply(404)
        try:
            session = login(visitor)
        except RuntimeError as e:
            print(app, e, file=sys.stderr, flush=True)
            session = None
        if not session:
            return self.reply(502, f"{app} recusou a senha guardada em media-logins.".encode(),
                              [("Content-Type", "text/plain; charset=utf-8")])
        # The apps are reached over plain HTTP inside the node, so they leave Secure out.
        session = [c if "; secure" in c.lower() else c + "; Secure" for c in session]
        self.reply(302, headers=[("Location", "/"), *(("Set-Cookie", c) for c in session)])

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
        visitor = self.visitor()
        if visitor is None:
            return self.reply(401)
        try:
            session = jellyfin(device, visitor)
        except RuntimeError as e:
            print("jellyfin", e, file=sys.stderr, flush=True)
            session = None
        self.reply(200 if session else 502, json.dumps(session).encode(), [("Content-Type", "application/json")])

    def log_message(self, fmt, *args):
        print(self.headers.get("Host") if self.headers else "-", fmt % args, flush=True)


def fits(app):
    """After an update of the app: can the page still be changed, and does the sign-in still work?"""
    if app == "jellyfin":
        return jellyfin_index()[0] == 200 and bool(jellyfin("homelab-update-check", ""))
    return bool(login_page(app, PORTS[app])) and bool(COOKIE_LOGINS[app](""))


if __name__ == "__main__":
    if sys.argv[1:2] == ["check"]:
        sys.exit(0 if fits(sys.argv[2]) else f"{sys.argv[2]}: the sign-in does not work with this version")
    threading.Thread(target=watch, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
