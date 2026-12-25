"""Takes titles out of the library whole: the files, what was still being shared, and the request in Seerr."""
import json
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import facts
from agent import Failed, sh, task, text
from tasks import STATE, jellyfin, many, media_env, plan, size

QBIT, SEERR, POOL = "http://127.0.0.1:18080/api/v2", "http://127.0.0.1:15055/api/v1", "/srv/media"
# kind: (where, its key, how a title is called there, how others point to it, the same thing in Seerr)
KINDS = {"film": ("http://127.0.0.1:17878/api/v3", "RADARR_API_KEY", "movie", "movieId", "movie"), "series": ("http://127.0.0.1:18989/api/v3", "SONARR_API_KEY", "series", "seriesId", "tv")}

def web(method, url, form=None, **headers):
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data, headers, method=method), timeout=60) as res:
        got = res.read()
        return (json.loads(got) if got[:1] in (b"{", b"[") else None), res.headers

class Title:
    def __init__(self, id, keys):
        self.kind, number = id.rsplit("-", 1)
        self.number, (self.base, key, self.noun, self.pointer, self.seerr) = int(number), KINDS[self.kind]
        self.key = {"X-Api-Key": keys[key]}
        try:
            self.about = self.ask(f"{self.noun}/{self.number}")
        except urllib.error.HTTPError as e:
            raise Failed("One of these titles is not in the library any more. Reload the page.") if e.code == 404 else e
        self.name, self.folder = self.about["title"], Path(self.about["path"]).name

    def ask(self, path, method="GET"):
        return web(method, f"{self.base}/{path}", **self.key)[0]

    def arriving(self):
        return [q["id"] for q in self.ask(f"queue/details?{self.pointer}={self.number}")]

    def shared(self):
        """The torrents it came from, except the ones that also brought another title."""
        hashes = {h["downloadId"] for h in self.ask(f"history/{self.noun}?{self.pointer}={self.number}") if h.get("downloadId")}
        return sorted(h.lower() for h in hashes if {r[self.pointer] for r in self.ask(f"history?pageSize=200&downloadId={h}")["records"]} <= {self.number})

class Qbit:
    def __init__(self, env):
        self.host = {"Host": "127.0.0.1:8080"}  # it refuses a Host with another port
        self.host["Cookie"] = web("POST", f"{QBIT}/auth/login", {"username": env["QBIT_USER"], "password": env["QBIT_PASSWORD"]}, **self.host)[1]["Set-Cookie"].split(";")[0]

    def has(self, hashes):
        return [t["hash"] for t in web("GET", f"{QBIT}/torrents/info?hashes={'|'.join(hashes)}", **self.host)[0]] if hashes else []

    def forget(self, hashes):
        web("POST", f"{QBIT}/torrents/delete", {"hashes": "|".join(hashes), "deleteFiles": "true"}, **self.host)

def seerr_key():
    return {"X-Api-Key": json.loads((STATE / "config/seerr/settings.json").read_text())["main"]["apiKey"]}

def request_of(title):
    """The number of the title in Seerr, when somebody asked for it there or it was seen in the library."""
    try:
        return ((web("GET", f"{SEERR}/{title.seerr}/{title.about['tmdbId']}", **seerr_key())[0] or {}).get("mediaInfo") or {}).get("id")
    except (OSError, KeyError):
        return None

def watched(titles):
    playing = [s["NowPlayingItem"].get("Path") or "" for s in jellyfin("/Sessions") if s.get("NowPlayingItem")]
    return [t.name for t in titles if any(f"/{t.folder}/" in p for p in playing)]

@task("library-remove", "Remove from the library", "Deletes the files, the subtitles and what was still being shared, and forgets the request in Seerr.",
      fields=[text("titles", "Titles", r"(film|series)-\d+(,(film|series)-\d+){0,49}", "Choose at least one title.")], group="Library",
      touches="The chosen titles, in Radarr or Sonarr, qBittorrent and Seerr", spares="Every other title")
def remove(job):
    env = media_env()
    titles = [Title(i, env) for i in dict.fromkeys(job.params["titles"].split(","))]
    if busy := watched(titles):
        raise Failed(f"Someone is watching {busy[0]} now.")
    try:
        qbit = Qbit(env)
    except (OSError, TypeError):
        raise Failed("qBittorrent does not answer, so what is still being shared could not go together. Try again later.") from None
    found = [(t, facts.files_of(None, t.about["path"]), t.arriving(), qbit.has(t.shared()), request_of(t)) for t in titles]
    if job.preview:
        items = []
        for t, files, arriving, torrents, asked in found:
            videos, subtitles = [f for f in files if f.suffix in (".mkv", ".mp4", ".avi", ".m4v", ".ts")], [f for f in files if f.suffix in (".srt", ".ass")]
            parts = [many(len(videos), "file") if videos else "nothing downloaded", subtitles and many(len(subtitles), "subtitle"), arriving and "the download in progress", torrents and "the copy being shared", asked and "its request in Seerr"]
            items.append({"name": t.name, "detail": ", ".join(p for p in parts if p), "size": sum(f.stat().st_size for f in files)})
        return {"summary": f"{many(len(items), 'title')}, {size(sum(i['size'] for i in items))}", "result": plan(items, ["This cannot be undone, but each one can be asked for again in Seerr."])}
    before = shutil.disk_usage(POOL).free
    for n, (t, _, arriving, torrents, asked) in enumerate(found):
        job.check()
        for q in arriving:
            t.ask(f"queue/{q}?removeFromClient=true&blocklist=false", "DELETE")
        if torrents:
            qbit.forget(torrents)
        t.ask(f"{t.noun}/{t.number}?deleteFiles=true&{'addImportExclusion' if t.kind == 'film' else 'addImportListExclusion'}=false", "DELETE")
        if asked:
            try:
                web("DELETE", f"{SEERR}/media/{asked}", **seerr_key())
            except OSError:
                job.say(f"Seerr kept the request of {t.name}. Remove it there, in Manage.", "warn")
        if left := facts.files_of(None, t.about["path"]):
            raise Failed(f"{many(len(left), 'file')} of {t.name} did not go.")
        job.say(f"Removed {t.name}")
        job.progress((n + 1) / len(found))
    sh("fstrim", POOL, ok=(0, 1, 32))  # gives the space back to the server, not only to the library
    facts.library()
    return {"summary": f"Removed {many(len(found), 'title')}" if len(found) > 1 else f"Removed {found[0][0].name}", "freed": max(shutil.disk_usage(POOL).free - before, 0)}
