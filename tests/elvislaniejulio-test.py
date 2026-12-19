"""Self-check for apps/elvislaniejulio/app/server.py. Run: python3 tests/elvislaniejulio-test.py"""

import http.client
import io
import json
import os
import sys
import tempfile
import threading
import zipfile

tmp = tempfile.mkdtemp()
os.environ.update(DATA_DIR=tmp, ADMIN_PASSWORD="s3nha", SESSION_SECRET="x", MAX_TOTAL_GB="0.001", MIN_FREE_GB="0")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "apps", "elvislaniejulio", "app"))
import server  # noqa: E402

# a pre-wall upload, migrated from index.jsonl on start
for d in (server.MEDIA, server.PARTS, server.THUMBS):
    os.makedirs(d)
legacy = "L" * 22 + ".png"
open(os.path.join(server.MEDIA, legacy), "wb").write(b"\x89PNG")
with open(server.INDEX, "w") as f:
    f.write(json.dumps({"file": legacy, "name": "Antigo", "original": "a.png", "size": 4, "type": "image", "at": 1}) + "\n")
server.load_db()
assert os.path.exists(server.DB) and server.db["items"][0]["file"] == legacy

httpd = server.Server(("127.0.0.1", 0), server.Handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
PORT = httpd.server_address[1]
ME = {"X-Owner": "a" * 40}
OTHER = {"X-Owner": "b" * 40}


def req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT)
    c.request(method, path, body, headers or {})
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


def js(method, path, obj=None, headers=None):
    s, h, b = req(method, path, json.dumps(obj) if obj is not None else None, headers)
    return s, json.loads(b or b"{}")


data = os.urandom(10_000)

# guest upload in chunks, with an out-of-order chunk rejected, plus a thumbnail
s, j = js("POST", "/api/uploads", {"filename": "IMG_1.JPG", "size": len(data), "name": "Tia <Maria>",
                                   "caption": "  a\nmelhor\tfoto  "}, ME)
assert s == 201, (s, j)
uid = j["id"]
assert req("PUT", f"/api/uploads/{uid}?offset=4000", data[4000:8000])[0] == 409
assert req("PUT", f"/api/uploads/{uid}?offset=0", data[:4000])[0] == 200
assert js("GET", f"/api/uploads/{uid}")[1]["offset"] == 4000
assert req("PUT", f"/api/uploads/{uid}?offset=4000", data[4000:] + b"extra")[0] == 400  # past declared size
assert js("POST", f"/api/uploads/{uid}/done")[0] == 409  # incomplete
assert req("PUT", f"/api/uploads/{uid}?offset=4000", data[4000:])[0] == 200
assert req("PUT", f"/api/uploads/{uid}/thumb?w=300&h=400", b"<svg>")[0] == 400  # JPEG only
thumb = b"\xff\xd8\xff" + os.urandom(500)
assert req("PUT", f"/api/uploads/{uid}/thumb?w=300&h=400", thumb)[0] == 200
assert js("POST", f"/api/uploads/{uid}/done")[0] == 200
assert js("POST", f"/api/uploads/{uid}/done")[0] == 200  # retried finish is idempotent

# rejected types, sizes and quota
assert js("POST", "/api/uploads", {"filename": "x.html", "size": 10})[0] == 400
assert js("POST", "/api/uploads", {"filename": "x.mp4", "size": 0})[0] == 400
s, j = js("POST", "/api/uploads", {"filename": "x.mp4", "size": 2_000_000})
assert s == 201  # declaring a size reserves nothing; quota is charged per chunk
assert req("PUT", f"/api/uploads/{j['id']}?offset=0", b"0" * 1_500_000)[0] == 507

# public wall: newest first, mine and liked are per device, owner hashes never leak
s, j = js("GET", "/api/wall", headers=ME)
item, old = j["items"]
assert item["name"] == "Tia Maria" and item["caption"] == "a melhor foto" and item["mine"] and not old["mine"]
assert item["thumb"] == f"/thumbs/{uid}.jpg" and (item["w"], item["h"]) == (300, 400) and old["thumb"] is None
assert "owner" not in item and "likes" in item
assert not js("GET", "/api/wall", headers=OTHER)[1]["items"][0]["mine"]
s, h, b = req("GET", item["thumb"])
assert s == 200 and b == thumb and h["Content-Type"] == "image/jpeg"

# media is public, sandboxed, ranged
f = item["file"]
s, h, b = req("GET", f"/media/{f}")
assert s == 200 and b == data and h["Content-Type"] == "image/jpeg" and "sandbox" in h["Content-Security-Policy"]
s, h, b = req("GET", f"/media/{f}", headers={"Range": "bytes=100-199"})
assert s == 206 and b == data[100:200] and h["Content-Range"] == f"bytes 100-199/{len(data)}"
assert req("GET", f"/media/{f}", headers={"Range": "bytes=-10"})[2] == data[-10:]
s, h, b = req("GET", f"/media/{f}", headers={"Range": "bytes=5-2"})
assert s == 200 and b == data and "Content-Range" not in h
assert req("GET", "/media/../db.json")[0] == 404
assert req("GET", "/favicon.svg")[1]["Content-Type"] == "image/svg+xml"

# likes toggle per device
assert js("POST", f"/api/media/{f}/like")[0] == 400
assert js("POST", f"/api/media/{f}/like", headers=OTHER)[1] == {"likes": 1, "liked": True}
assert js("POST", f"/api/media/{f}/like", headers=ME)[1] == {"likes": 2, "liked": True}
assert js("POST", f"/api/media/{f}/like", headers=OTHER)[1] == {"likes": 1, "liked": False}
assert js("POST", f"/api/media/{f}/like?on=1", headers=ME)[1] == {"likes": 1, "liked": True}  # double tap never unlikes
assert js("PATCH", f"/api/media/{f}", [], ME)[0] == 400

# only the owner (or admin) edits and deletes
assert js("PATCH", f"/api/media/{f}", {"caption": "hack"}, OTHER)[0] == 403
assert js("PATCH", f"/api/media/{f}", {"caption": "hack"})[0] == 403
assert js("PATCH", f"/api/media/{f}", {"caption": "nova legenda"}, ME)[1]["caption"] == "nova legenda"
assert js("DELETE", f"/api/media/{f}", headers=OTHER)[0] == 403
assert js("DELETE", f"/api/media/{legacy}", headers=ME)[0] == 403  # migrated items have no owner

# admin
assert req("GET", "/api/media")[0] == 401
assert js("POST", f"/api/media/{f}/feature")[0] == 401
assert req("POST", "/admin/login", "password=errada")[1]["Location"] == "/admin?erro=1"
s, h, _ = req("POST", "/admin/login", "password=s3nha")
cookie = {"Cookie": h["Set-Cookie"].split(";")[0]}
assert "HttpOnly" in h["Set-Cookie"] and "Secure" in h["Set-Cookie"]
s, j = js("GET", "/api/media", headers=cookie)
assert j["items"][1]["size"] == len(data)
assert js("POST", f"/api/media/{f}/feature", headers=cookie)[0] == 401  # needs the CSRF header
assert js("POST", f"/api/media/{f}/feature", headers={**cookie, "X-Admin": "1"})[1] == {"featured": True}
assert js("GET", "/api/wall")[1]["items"][0]["featured"]

s, h, b = req("POST", "/admin/zip", f"files={f}", cookie)
with zipfile.ZipFile(io.BytesIO(b)) as z:
    (name,) = z.namelist()
    assert "Tia-Maria" in name and z.read(name) == data
assert req("POST", "/admin/zip", f"files={f}")[0] == 401

# delete removes file, thumb and entry; admin can delete anything
assert js("DELETE", f"/api/media/{f}", headers=ME)[0] == 200
assert not os.path.exists(os.path.join(server.MEDIA, f)) and not os.path.exists(os.path.join(server.THUMBS, uid + ".jpg"))
assert js("DELETE", f"/api/media/{legacy}", headers=cookie)[0] == 200
assert js("GET", "/api/wall")[1]["items"] == []
assert json.load(open(server.DB))["items"] == []

# idle uploads are swept as a pair, orphans too
old_t = server.time.time() - server.PART_TTL - 10
for fn in os.listdir(server.PARTS):
    os.utime(os.path.join(server.PARTS, fn), (old_t, old_t))
orphan = os.path.join(server.PARTS, "zzzzzzzzzzzzzzzzzzzz.part.ab12.chunk")
open(orphan, "w").close()
os.utime(orphan, (old_t, old_t))
server.sweep_parts()
assert os.listdir(server.PARTS) == [], os.listdir(server.PARTS)

# likes are rate limited per client IP
server.likes_seen.clear()
codes = [js("POST", f"/api/media/{legacy}/like", headers={"X-Owner": f"{n:040d}"})[0] for n in range(62)]
assert codes.count(429) == 2, codes

httpd.shutdown()
print("ok")
