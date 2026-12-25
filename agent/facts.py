"""What the server knows about itself, sent to `ops` from time to time. Core shows it."""
import concurrent.futures
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import time
import urllib.error
from datetime import datetime
from pathlib import Path

from agent import call, kubectl, learn, sh

VOLUMES = Path("/var/lib/rancher/k3s/storage")
MEDIA_STATE = Path("/var/lib/media-stack")
SERVER = "179.197.71.43"

def when(text):
    return datetime.fromisoformat(text).timestamp() if text else None

def weigh(*paths):
    return sum(int(line.split()[0]) for line in sh("du", "-sxB1", *(str(p) for p in paths if Path(p).exists()), ok=(0, 1)).splitlines()) if any(Path(p).exists() for p in paths) else 0

def server():
    use, media = shutil.disk_usage("/"), shutil.disk_usage("/srv/media") if os.path.ismount("/srv/media") else None
    images = json.loads(sh("k3s", "crictl", "imagefsinfo"))["status"]
    fs = images.get("imageFilesystems") or images.get("image_filesystems") or []
    volumes = [{"name": m[2], "namespace": m[1], "size": weigh(p)} for p in VOLUMES.iterdir() if (m := re.match(r"pvc-[0-9a-f-]{36}_([^_]+)_(.+)", p.name))]
    parts = {"images": sum(int(f["usedBytes"]["value"]) for f in fs), "docker": weigh("/var/lib/docker", "/var/lib/containerd"), "library": os.stat(MEDIA_STATE / "media-pool.xfs").st_blocks * 512,
             "apps": sum(v["size"] for v in volumes) + weigh(MEDIA_STATE / "config", MEDIA_STATE / "clamav-db"), "logs": weigh("/var/log"), "swap": sum(int(line.split()[2]) * 1024 for line in Path("/proc/swaps").read_text().splitlines()[1:] if line.startswith("/"))}
    parts["system"] = max(use.used - sum(parts.values()), 0)
    waiting = sh("apt-get", "-s", "-qq", "dist-upgrade", ok=(0, 100)).count("\nInst ")
    learn("server", {"disk": {"total": use.total, "used": use.used, "free": use.free, "parts": parts}, "library": media and {"total": media.total, "used": media.used, "free": media.free},
                     "volumes": sorted(volumes, key=lambda v: -v["size"])[:20], "packages": waiting, "restart": Path("/var/run/reboot-required").exists(), "up": float(Path("/proc/uptime").read_text().split()[0]),
                     "kernel": os.uname().release, "system": re.search(r'PRETTY_NAME="([^"]+)', Path("/etc/os-release").read_text())[1]})

# The library.

sent = {}

def poster(kind, item):
    """Sends the small poster once, under a name that changes when it does."""
    file = MEDIA_STATE / f"config/{'radarr' if kind == 'film' else 'sonarr'}/MediaCover/{item['id']}/poster-500.jpg"
    if not file.exists():
        return None
    mark = (file.stat().st_mtime_ns, file.stat().st_size)
    name = f"{kind}-{item['id']}-{hashlib.sha256(repr(mark).encode()).hexdigest()[:10]}.jpg"
    if name not in sent:
        call("PUT", f"/files/{name}", raw=file.read_bytes())
        sent[name] = True
    return name

def files_of(media, path):
    folder = Path("/srv/media") / str(path).removeprefix("/media/")
    return [f for f in folder.rglob("*") if f.is_file()] if folder.is_dir() else []

def film(m):
    f = m.get("movieFile") or {}
    info, extra = f.get("mediaInfo") or {}, files_of(m, m["path"])
    return {"id": f"film-{m['id']}", "kind": "film", "title": m["title"], "original": m.get("originalTitle"), "year": m.get("year"), "minutes": m.get("runtime"), "about": m.get("overview", "")[:600], "genres": m.get("genres", [])[:3],
            "score": (m.get("ratings", {}).get("imdb") or m.get("ratings", {}).get("tmdb") or {}).get("value"), "added": when(m.get("added")), "size": sum(x.stat().st_size for x in extra), "here": bool(m.get("hasFile")),
            "quality": (f.get("quality") or {}).get("quality", {}).get("name"), "video": info.get("videoCodec"), "audio": info.get("audioLanguages"), "subtitles": sorted({x.name.split(".")[-2] for x in extra if x.suffix == ".srt"}),
            "files": [{"name": Path(f["path"]).name, "size": f["size"]}] if f else [], "poster": poster("film", m)}

def series(s, episodes):
    stats, extra = s.get("statistics", {}), files_of(s, s["path"])
    return {"id": f"series-{s['id']}", "kind": "series", "title": s["title"], "year": s.get("year"), "minutes": s.get("runtime"), "about": s.get("overview", "")[:600], "genres": s.get("genres", [])[:3], "score": (s.get("ratings") or {}).get("value"),
            "added": when(s.get("added")), "size": sum(x.stat().st_size for x in extra), "here": stats.get("episodeFileCount", 0) > 0, "seasons": stats.get("seasonCount"), "episodes": stats.get("episodeFileCount"), "of": stats.get("episodeCount"),
            "subtitles": sorted({x.name.split(".")[-2] for x in extra if x.suffix == ".srt"}), "files": [{"name": Path(f["path"]).name, "size": f["size"], "season": f.get("seasonNumber")} for f in episodes], "poster": poster("series", s)}

def coming(queue, kind):
    return [{"id": q["id"], "kind": kind, "title": (q.get("movie") or q.get("series") or {}).get("title") or q.get("title"), "size": q.get("size"), "left": q.get("sizeleft"), "state": q.get("trackedDownloadState") or q.get("status"), "eta": when(q.get("estimatedCompletionTime"))} for q in queue["records"]]

def library():
    from tasks import ask, media_env
    keys = media_env()
    radarr = lambda path: ask(f"http://127.0.0.1:17878/api/v3/{path}", **{"X-Api-Key": keys["RADARR_API_KEY"]})
    sonarr = lambda path: ask(f"http://127.0.0.1:18989/api/v3/{path}", **{"X-Api-Key": keys["SONARR_API_KEY"]})
    titles = [film(m) for m in radarr("movie")] + [series(s, sonarr(f"episodefile?seriesId={s['id']}")) for s in sonarr("series")]
    pool = shutil.disk_usage("/srv/media")
    learn("library", {"titles": sorted(titles, key=lambda t: -t["size"]), "coming": coming(radarr("queue?includeMovie=true&pageSize=50"), "film") + coming(sonarr("queue?includeSeries=true&pageSize=50"), "series"),
                      "disk": {"total": pool.total, "used": pool.used, "free": pool.free}, "size": sum(t["size"] for t in titles)})

# Addresses.

def hosts_of(ingresses, routes):
    """Each public host once, with its namespace, service, and what stands in front of it."""
    out = {}
    for i in ingresses:
        ways = i["metadata"].get("annotations", {}).get("traefik.ingress.kubernetes.io/router.middlewares", "").split(",")
        for r in i["spec"].get("rules", []):
            if not r.get("host") or "acme.cert-manager.io/http01-solver" in i["metadata"].get("labels", {}):
                continue
            h = out.setdefault(r["host"], {"host": r["host"], "namespace": i["metadata"]["namespace"], "services": [], "ways": []})
            h["services"] += [p["backend"]["service"]["name"] for p in r["http"]["paths"] if p["backend"].get("service")]
            h["ways"] += [w.split("@")[0] for w in ways if w]
    for i in routes:
        for r in i["spec"]["routes"]:
            for host in re.findall(r"Host\(`([^`]+)`\)", r["match"]):
                h = out.setdefault(host, {"host": host, "namespace": i["metadata"]["namespace"], "services": [], "ways": []})
                h["services"] += [s["name"] for s in r.get("services", []) if s.get("kind") != "TraefikService"]
                h["ways"] += [f"{m.get('namespace', i['metadata']['namespace'])}-{m['name']}" for m in r.get("middlewares", [])]
    return [{**h, "services": sorted(set(h["services"])), "ways": sorted(set(h["ways"]))} for h in out.values() if not h["host"].endswith(".invalid")]  # a rule that waits for its first host

def probe(host):
    """What a stranger meets at this address: where it points, its certificate, its first answer, and what it asks of search engines."""
    out = {"points": [], "here": False, "since": None, "until": None, "secure": False, "status": None, "to": None, "noindex": False, "why": None}
    try:
        out["points"] = sorted({a[4][0] for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
        out["here"] = out["points"] == [SERVER]  # a forgotten second record breaks the certificate
    except OSError:
        return {**out, "why": "This name does not exist in the DNS yet."}
    try:
        with socket.create_connection((host, 443), 10) as raw, ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            out |= {"since": ssl.cert_time_to_seconds(tls.getpeercert()["notBefore"]), "until": ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]), "secure": True}
    except ssl.SSLError:
        return {**out, "why": "The certificate is not valid yet."}
    except OSError as e:
        return {**out, "why": f"Does not answer: {e}"}
    try:
        conn = http.client.HTTPSConnection(host, timeout=10)
        conn.request("GET", "/", headers={"User-Agent": "homelab-agent", "Accept": "text/html"})
        res = conn.getresponse()
        page = res.read(200_000).decode(errors="ignore")
        out |= {"status": res.status, "to": res.headers.get("Location"), "noindex": "noindex" in (res.headers.get("X-Robots-Tag") or "").lower() or bool(re.search(r"""<meta[^>]+name=["']robots["'][^>]+noindex""", page, re.I))}
        conn.close()
    except (OSError, http.client.HTTPException) as e:
        out["why"] = f"Does not answer: {e}"
    return out

def addresses():
    from gitops import belongs
    listed = hosts_of(kubectl("get", "ingresses", "-A")["items"], kubectl("get", "ingressroutes.traefik.io", "-A")["items"])
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        return {"hosts": sorted(({**h, "gate": "sso-google" in h["ways"] or any(w.endswith("-google") for w in h["ways"]), **p, **belongs(h["host"])} for h, p in zip(listed, pool.map(probe, (h["host"] for h in listed)))), key=lambda h: h["host"])}

def tell_addresses():
    learn("addresses", addresses())

EVERY = [(600, server), (120, library), (900, tell_addresses)]
