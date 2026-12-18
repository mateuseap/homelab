"""Guest photo and video upload for Elvislani & Julio. Python stdlib only.

Guests (no login) upload in chunks so no single request outlives Traefik's
60s read timeout. The admin (password) lists, views and downloads everything.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socketserver
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", "/data")
MEDIA = os.path.join(DATA, "media")
PARTS = os.path.join(DATA, "parts")
INDEX = os.path.join(DATA, "index.jsonl")
PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SECRET = (os.environ.get("SESSION_SECRET") or secrets.token_hex(32)).encode()
GB = 1024**3
MAX_FILE = int(float(os.environ.get("MAX_FILE_GB", "4")) * GB)
MAX_TOTAL = int(float(os.environ.get("MAX_TOTAL_GB", "30")) * GB)
MIN_FREE = int(float(os.environ.get("MIN_FREE_GB", "10")) * GB)
CHUNK_MAX = 16 * 1024 * 1024
PART_TTL = 24 * 3600
MAX_OPEN = 100  # in-progress uploads; bounds tiny-file and inode abuse
MIN_CHARGE = 64 * 1024  # each file counts at least this much toward the quota

TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "gif": "image/gif", "heic": "image/heic",
    "heif": "image/heif", "avif": "image/avif", "mp4": "video/mp4",
    "mov": "video/quicktime", "m4v": "video/x-m4v", "webm": "video/webm",
    "3gp": "video/3gpp", "mkv": "video/x-matroska",
}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,40}$")
lock = threading.Lock()
login_lock = threading.Lock()


def token():
    return hmac.new(SECRET, b"admin", hashlib.sha256).hexdigest()


def used_bytes():
    total = 0
    for d in (MEDIA, PARTS):
        for e in os.scandir(d):
            try:
                if not e.name.endswith(".json"):
                    total += max(e.stat().st_size, MIN_CHARGE)
            except FileNotFoundError:  # chunk temp files come and go outside the lock
                pass
    return total


def has_room(n):
    return used_bytes() + n <= MAX_TOTAL and shutil.disk_usage(DATA).free - n >= MIN_FREE


def sweep_parts():
    """Drop uploads idle for PART_TTL. Activity is the newest of the meta and part mtimes."""
    now = time.time()
    for e in os.scandir(PARTS):
        base = os.path.join(PARTS, e.name.split(".")[0])
        try:
            if e.name.endswith(".json"):
                part = base + ".part"
                last = max(e.stat().st_mtime, os.path.getmtime(part) if os.path.exists(part) else 0)
                if now - last > PART_TTL:
                    os.remove(e.path)
                    if os.path.exists(part):
                        os.remove(part)
            elif (not os.path.exists(os.path.join(PARTS, e.name.split(".")[0] + ".json"))
                  and now - e.stat().st_mtime > PART_TTL):
                os.remove(e.path)  # orphaned part or chunk
        except OSError:
            pass


def read_index():
    if not os.path.exists(INDEX):
        return []
    with open(INDEX) as f:
        return [json.loads(line) for line in f if line.strip()]


def clean_name(s, limit=60):
    s = re.sub(r"[^\w .-]", "", s or "", flags=re.UNICODE).strip()
    return s[:limit]


class Handler(BaseHTTPRequestHandler):
    server_version = "elvislaniejulio"
    timeout = 120  # idle sockets must not pin threads

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as e:  # never drop the connection silently; clients retry 5xx
            self.log_error("unhandled: %r", e)
            self.close_connection = True
            try:
                self.json(500, {"error": "erro interno"})
            except OSError:
                pass

    def log_message(self, fmt, *args):
        if not self.path.startswith("/healthz"):
            super().log_message(fmt, *args)

    # helpers
    def send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, code, obj):
        self.send(code, json.dumps(obj), "application/json", {"Cache-Control": "no-store"})

    def page(self, name):
        with open(os.path.join(HERE, name), "rb") as f:
            self.send(200, f.read(), "text/html; charset=utf-8", {"Cache-Control": "no-cache"})

    def is_admin(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "lj_admin" and hmac.compare_digest(v.encode(), token().encode()):
                return True
        return False

    def body(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > limit:
            raise ValueError("body too large")
        return self.rfile.read(n)

    def path_parts(self):
        u = urllib.parse.urlsplit(self.path)
        return u.path, urllib.parse.parse_qs(u.query)

    # routing
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path, q = self.path_parts()
        if path == "/healthz":
            return self.send(200, "ok")
        if path == "/":
            return self.page("index.html")
        if path == "/admin":
            return self.page("admin.html" if self.is_admin() else "login.html")
        m = re.fullmatch(r"/api/uploads/([^/]+)", path)
        if m and ID_RE.match(m.group(1)):
            part = os.path.join(PARTS, m.group(1) + ".part")
            if not os.path.exists(part):
                return self.json(404, {"error": "unknown upload"})
            return self.json(200, {"offset": os.path.getsize(part)})
        if not self.is_admin():
            return self.send(401 if path.startswith("/api/") else 302, "", headers={"Location": "/admin"})
        if path == "/api/media":
            items = read_index()
            return self.json(200, {"items": items, "used": used_bytes(), "quota": MAX_TOTAL})
        m = re.fullmatch(r"/media/([A-Za-z0-9_-]+\.[a-z0-9]+)", path)
        if m:
            return self.serve_media(m.group(1), "dl" in q)
        self.send(404, "not found")

    def do_POST(self):
        path, _ = self.path_parts()
        try:
            if path == "/api/uploads":
                return self.create_upload()
            m = re.fullmatch(r"/api/uploads/([^/]+)/done", path)
            if m and ID_RE.match(m.group(1)):
                return self.finish_upload(m.group(1))
            if path == "/admin/login":
                return self.login()
            if path == "/admin/zip":
                if not self.is_admin():
                    return self.send(401, "login required")
                return self.zip_download()
        except ValueError as e:
            return self.json(400, {"error": str(e)})
        self.send(404, "not found")

    def do_PUT(self):
        path, q = self.path_parts()
        m = re.fullmatch(r"/api/uploads/([^/]+)", path)
        if not (m and ID_RE.match(m.group(1))):
            return self.send(404, "not found")
        uid = m.group(1)
        part = os.path.join(PARTS, uid + ".part")
        meta_path = os.path.join(PARTS, uid + ".json")
        try:
            with open(meta_path) as f:
                meta = json.load(f)
            offset = int(q.get("offset", ["-1"])[0])
            n = int(self.headers.get("Content-Length") or 0)
        except (OSError, ValueError):
            return self.json(404, {"error": "unknown upload"})
        if n <= 0 or n > CHUNK_MAX or offset + n > meta["size"]:
            return self.json(400, {"error": "bad chunk"})
        # Read the chunk into a side file outside the lock (slow phones must not
        # block each other); a dropped connection never leaves a torn tail.
        tmp = f"{part}.{secrets.token_hex(4)}.chunk"
        try:
            with open(tmp, "wb") as out:
                left = n
                while left:
                    buf = self.rfile.read(min(left, 1 << 20))
                    if not buf:
                        return self.json(400, {"error": "short chunk"})
                    out.write(buf)
                    left -= len(buf)
            with lock:
                have = os.path.getsize(part)
                if offset != have:
                    return self.json(409, {"offset": have})
                if not has_room(n):
                    return self.json(507, {"error": "espaço esgotado"})
                with open(tmp, "rb") as src, open(part, "ab") as dst:
                    shutil.copyfileobj(src, dst)
            self.json(200, {"offset": have + n})
        except FileNotFoundError:
            self.json(404, {"error": "unknown upload"})
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    # actions
    def create_upload(self):
        req = json.loads(self.body(4096) or b"{}")
        filename = str(req.get("filename", ""))[:200]
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        size = int(req.get("size", 0))
        if ext not in TYPES:
            raise ValueError("tipo de arquivo não suportado")
        if not 0 < size <= MAX_FILE:
            raise ValueError("arquivo grande demais")
        with lock:
            sweep_parts()
            if sum(1 for e in os.scandir(PARTS) if e.name.endswith(".json")) >= MAX_OPEN:
                return self.json(503, {"error": "muitos envios ao mesmo tempo, tente de novo"})
            # Quota is charged per chunk as bytes land, so declaring a huge size reserves nothing.
            if not has_room(MIN_CHARGE):
                return self.json(507, {"error": "espaço esgotado"})
            uid = secrets.token_urlsafe(16)
            meta = {"id": uid, "ext": ext, "size": size, "name": clean_name(req.get("name")),
                    "original": clean_name(filename, 120)}
            with open(os.path.join(PARTS, uid + ".json"), "w") as f:
                json.dump(meta, f)
            open(os.path.join(PARTS, uid + ".part"), "wb").close()
        self.json(201, {"id": uid, "chunk": 4 * 1024 * 1024})

    def finish_upload(self, uid):
        part = os.path.join(PARTS, uid + ".part")
        meta_path = os.path.join(PARTS, uid + ".json")
        with lock:
            try:
                with open(meta_path) as f:
                    meta = json.load(f)
            except OSError:
                if any(f.startswith(uid + ".") for f in os.listdir(MEDIA)):
                    return self.json(200, {"ok": True})  # retried after a lost response
                return self.json(404, {"error": "unknown upload"})
            if not os.path.exists(part):
                return self.json(404, {"error": "unknown upload"})
            if os.path.getsize(part) != meta["size"]:
                return self.json(409, {"offset": os.path.getsize(part)})
            file = f"{uid}.{meta['ext']}"
            os.replace(part, os.path.join(MEDIA, file))
            os.remove(meta_path)
            entry = {"file": file, "name": meta["name"], "original": meta["original"],
                     "size": meta["size"], "type": TYPES[meta["ext"]].split("/")[0],
                     "at": int(time.time())}
            with open(INDEX, "a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.json(200, {"ok": True})

    def login(self):
        form = urllib.parse.parse_qs(self.body(4096).decode())
        given = form.get("password", [""])[0]
        with login_lock:  # one guess per second across all connections
            time.sleep(1)
        if PASSWORD and hmac.compare_digest(given.encode(), PASSWORD.encode()):
            cookie = f"lj_admin={token()}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax"
            return self.send(303, "", headers={"Location": "/admin", "Set-Cookie": cookie})
        self.send(303, "", headers={"Location": "/admin?erro=1"})

    def serve_media(self, file, download):
        full = os.path.join(MEDIA, file)
        if not os.path.isfile(full):
            return self.send(404, "not found")
        size = os.path.getsize(full)
        start, end = 0, size - 1
        partial = False
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:
                start = max(size - int(rng.group(2)), 0)
            if start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            partial = start <= end  # inverted ranges are ignored (RFC 9110)
            if not partial:
                start, end = 0, size - 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", TYPES[file.rsplit(".", 1)[1]])
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        self.send_header("Cache-Control", "private, max-age=86400")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{file}"')
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(full, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left:
                buf = f.read(min(left, 1 << 20))
                if not buf:
                    break
                self.wfile.write(buf)
                left -= len(buf)

    def zip_download(self):
        form = urllib.parse.parse_qs(self.body(1 << 20).decode())
        wanted = set(form.get("files", [""])[0].split(","))
        items = [i for i in read_index() if i["file"] in wanted]
        if not items:
            raise ValueError("nada selecionado")
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", 'attachment; filename="elvislani-e-julio.zip"')
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        # ZIP_STORED: photos and videos are already compressed. The response is
        # close-delimited (HTTP/1.0 handler), so zipfile streams with data descriptors.
        with zipfile.ZipFile(self.wfile, "w", zipfile.ZIP_STORED) as z:
            for i in items:
                stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(i["at"]))
                who = clean_name(i["name"]).replace(" ", "-") or "convidado"
                arc = f"{stamp}_{who}_{i['file']}"
                with open(os.path.join(MEDIA, i["file"]), "rb") as src, \
                        z.open(arc, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # skip HTTPServer's socket.getfqdn() reverse lookup, which can hang startup
        socketserver.TCPServer.server_bind(self)


def main():
    os.makedirs(MEDIA, exist_ok=True)
    os.makedirs(PARTS, exist_ok=True)
    if not PASSWORD:
        print("warning: ADMIN_PASSWORD is empty, admin login disabled", flush=True)
    port = int(os.environ.get("PORT", "8080"))
    Server(("", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
