"""Runs platform/sso/access.py. Usage: python3 tests/access-test.py"""
import http.client
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent.parent / "platform/sso"))
import access  # noqa: E402

OWNER, FRIEND, file = "me@example.com", "ana.b@gmail.com", tempfile.mkdtemp() + "/access.json"
access.Handler.people = access.People(OWNER, file)
server, questions = access.Server(0, edits=True), access.Server(0, edits=False)
for s in (server, questions):
    threading.Thread(target=s.serve_forever, daemon=True).start()


def ask(method, path, email=None, host=None, body=None, origin=access.CORE, at=server):
    conn = http.client.HTTPConnection("127.0.0.1", at.server_port, timeout=5)
    headers = {k: v for k, v in {"X-Auth-Request-Email": email, "X-Forwarded-Host": host and f"{host}.lab.mateuseap.com", "Origin": origin}.items() if v}
    conn.request(method, path, body if body is None or isinstance(body, str) else json.dumps(body), headers)
    res = conn.getresponse()
    return res.status, res.read()


def check(email, host):
    return ask("GET", "/check", email, host)[0]


def put(email, *apps, **kw):
    status, body = ask("PUT", "/api/access", kw.pop("by", OWNER), body={"email": email, "apps": list(apps)}, **kw)
    return next(p["apps"] for p in json.loads(body)["people"] if p["email"] == email.lower().strip()) if status == 200 else status


# With an empty list only the owner gets in, everywhere, a new host included
assert check(OWNER, "jellyfin") == check(OWNER, "argo") == check(OWNER, "brand-new") == check("Me@Example.com", "core") == 200
assert check(FRIEND, "jellyfin") == check(None, "jellyfin") == check("", "core") == 403

# One app opens and the others stay closed
assert put(FRIEND, "jellyfin") == ["jellyfin"]
assert check(FRIEND, "jellyfin") == check(FRIEND.upper(), "jellyfin") == 200
assert [check(FRIEND, h) for h in ("seerr", "grafana", "argo", "9router", "core", "radarr", "brand-new", "jellyfin.evil")] == [403] * 8
assert check(f"x{FRIEND}", "jellyfin") == check(FRIEND + ".br", "jellyfin") == 403
assert json.loads(ask("GET", "/allowed/jellyfin")[1]) == [FRIEND] and json.loads(ask("GET", "/allowed/grafana")[1]) == []

# Drop asks here too, with its own host: only who was let in creates there
assert check(OWNER, "drop") == 200 and check(FRIEND, "drop") == 403
assert check(OWNER, "licitacaonamao") == 200 and check(FRIEND, "licitacaonamao") == 403
assert put("eva@gmail.com", "drop") == ["drop"] and check("eva@gmail.com", "drop") == 200 and check("eva@gmail.com", "core") == 403

# Seerr needs Jellyfin. Unknown and repeated names are dropped
assert put(FRIEND, "seerr") == [] and put(FRIEND, "seerr", "jellyfin", "jellyfin", "root") == ["jellyfin", "seerr"]
assert put(" Bia@Gmail.com ", "grafana") == ["grafana"] and check("bia@gmail.com", "grafana") == 200

# Only the owner, from Core's page, reads or changes the list. Having access to Core is not enough
assert put(FRIEND, "jellyfin", "core") == ["core", "jellyfin"] and check(FRIEND, "core") == 200
before = Path(file).read_text()
assert ask("GET", "/api/access", OWNER, at=questions)[0] == put(FRIEND, "argocd", at=questions) == ask("DELETE", f"/api/access?email={FRIEND}", OWNER, at=questions)[0] == 404
assert ask("GET", "/check", FRIEND, "jellyfin", at=questions)[0] == 200
for who in (FRIEND, "", None):
    assert ask("GET", "/api/access", who)[0] == put(FRIEND, "argocd", by=who) == ask("DELETE", f"/api/access?email={FRIEND}", who)[0] == 403
for origin in (None, "https://pixelhub.lab.mateuseap.com", "null", "https://core.lab.mateuseap.com.evil.io"):
    assert put(FRIEND, "argocd", origin=origin) == ask("DELETE", f"/api/access?email={FRIEND}", OWNER, origin=origin)[0] == 403
for body in ("", "x", "[]", "{}", {"email": FRIEND}, {"email": 1, "apps": []}, {"email": FRIEND, "apps": "core"}, {"email": FRIEND, "apps": [1]},
             {"email": "no-at", "apps": []}, {"email": "a b@c.d", "apps": []}, {"email": "a@b.c\n", "apps": 1}, {"email": OWNER, "apps": []},
             {"email": "<img>@x.com", "apps": []}, {"email": "a" * 5000 + "@x.com", "apps": []}):
    assert ask("PUT", "/api/access", OWNER, body=body)[0] == 400, body
assert ask("DELETE", "/api/access", OWNER)[0] == ask("DELETE", f"/api/access?email={OWNER}", OWNER)[0] == 400
assert ask("PUT", "/check", OWNER, body={})[0] == ask("GET", "/etc/passwd", OWNER)[0] == 404
assert Path(file).read_text() == before

# The page that refuses shows the address, and never as markup
status, page = ask("GET", "/check", "<script>@x.com", "jellyfin")
assert status == 403 and b"<script>" not in page and b"&lt;script&gt;@x.com" in page

# The list survives a restart. A broken or missing one lets only the owner in
again = access.People(OWNER, file)
assert again.list == access.Handler.people.list and again.allows(FRIEND, "jellyfin")
for broken in ("{", "[]", '{"a@b.c": 1}', ""):
    Path(file).write_text(broken)
    again = access.People(OWNER, file)
    assert again.list == {} and again.allows(OWNER, "core") and not again.allows(FRIEND, "jellyfin"), broken

# Removing takes effect at once
assert ask("DELETE", f"/api/access?email={FRIEND}", OWNER)[0] == 200 and check(FRIEND, "jellyfin") == 403
print("access: all checks passed")
