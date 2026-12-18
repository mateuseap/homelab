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

os.makedirs(server.MEDIA)
os.makedirs(server.PARTS)
httpd = server.Server(("127.0.0.1", 0), server.Handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
PORT = httpd.server_address[1]


def req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT)
    c.request(method, path, body, headers or {})
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


def js(method, path, obj=None, headers=None):
    s, h, b = req(method, path, json.dumps(obj) if obj is not None else None, headers)
    return s, json.loads(b or b"{}")


data = os.urandom(10_000)

# guest upload in chunks, with an out-of-order chunk rejected
s, j = js("POST", "/api/uploads", {"filename": "IMG_1.JPG", "size": len(data), "name": "Tia <Maria>"})
assert s == 201, (s, j)
uid = j["id"]
s, _, _ = req("PUT", f"/api/uploads/{uid}?offset=4000", data[4000:8000])
assert s == 409
assert req("PUT", f"/api/uploads/{uid}?offset=0", data[:4000])[0] == 200
assert js("GET", f"/api/uploads/{uid}")[1]["offset"] == 4000
assert req("PUT", f"/api/uploads/{uid}?offset=4000", data[4000:] + b"extra")[0] == 400  # past declared size
assert js("POST", f"/api/uploads/{uid}/done")[0] == 409  # incomplete
assert req("PUT", f"/api/uploads/{uid}?offset=4000", data[4000:])[0] == 200
assert js("POST", f"/api/uploads/{uid}/done")[0] == 200

# rejected types, sizes and quota
assert js("POST", "/api/uploads", {"filename": "x.html", "size": 10})[0] == 400
assert js("POST", "/api/uploads", {"filename": "x.mp4", "size": 0})[0] == 400
s, j = js("POST", "/api/uploads", {"filename": "x.mp4", "size": 2_000_000})
assert s == 201  # declaring a size reserves nothing; quota is charged per chunk
assert req("PUT", f"/api/uploads/{j['id']}?offset=0", b"0" * 1_500_000)[0] == 507
assert js("POST", f"/api/uploads/{uid}/done")[0] == 200  # retried finish is idempotent

# admin is gated
assert req("GET", "/api/media")[0] == 401
assert req("GET", f"/media/{uid}.jpg")[0] == 302
assert req("POST", "/admin/login", "password=errada")[1]["Location"] == "/admin?erro=1"
s, h, _ = req("POST", "/admin/login", "password=s3nha")
cookie = {"Cookie": h["Set-Cookie"].split(";")[0]}
assert "HttpOnly" in h["Set-Cookie"] and "Secure" in h["Set-Cookie"]

s, j = js("GET", "/api/media", headers=cookie)
item = j["items"][0]
assert item["name"] == "Tia Maria" and item["type"] == "image" and item["size"] == len(data)

s, h, b = req("GET", f"/media/{item['file']}", headers=cookie)
assert s == 200 and b == data and h["Content-Type"] == "image/jpeg" and "sandbox" in h["Content-Security-Policy"]
s, h, b = req("GET", f"/media/{item['file']}", headers={**cookie, "Range": "bytes=100-199"})
assert s == 206 and b == data[100:200] and h["Content-Range"] == f"bytes 100-199/{len(data)}"
s, h, b = req("GET", f"/media/{item['file']}", headers={**cookie, "Range": "bytes=-10"})
assert s == 206 and b == data[-10:]
s, h, b = req("GET", f"/media/{item['file']}", headers={**cookie, "Range": "bytes=5-2"})
assert s == 200 and b == data and "Content-Range" not in h
assert req("GET", "/media/../index.jsonl", headers=cookie)[0] == 404

s, h, b = req("POST", "/admin/zip", f"files={item['file']}", cookie)
assert s == 200
with zipfile.ZipFile(io.BytesIO(b)) as z:
    (name,) = z.namelist()
    assert "Tia-Maria" in name and z.read(name) == data

assert req("POST", "/admin/zip", f"files={item['file']}")[0] == 401
# idle uploads are swept as a pair, orphans too
s, j = js("POST", "/api/uploads", {"filename": "y.mp4", "size": 100})
old = server.time.time() - server.PART_TTL - 10
for f in os.listdir(server.PARTS):
    os.utime(os.path.join(server.PARTS, f), (old, old))
open(os.path.join(server.PARTS, "zzzzzzzzzzzzzzzzzzzz.part.ab12.chunk"), "w").close()
os.utime(os.path.join(server.PARTS, "zzzzzzzzzzzzzzzzzzzz.part.ab12.chunk"), (old, old))
server.sweep_parts()
assert os.listdir(server.PARTS) == [], os.listdir(server.PARTS)

httpd.shutdown()
print("ok")
