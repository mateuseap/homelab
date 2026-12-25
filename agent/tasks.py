"""The routines. Each one says what it would do before it does it, and stops between steps when asked."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

from agent import HOME, Failed, call, choice, kubectl, learn, number, sh, switch, task

MEDIA = Path("/opt/media-stack")
STATE = Path("/var/lib/media-stack")
TRANSCODES = STATE / "config/jellyfin/cache/transcodes"
GB = 1e9

def free():
    return shutil.disk_usage("/").free

def size(n):
    return f"{n / GB:.1f} GB" if n >= GB else f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{n / 1e3:.0f} KB"

def bytes_of(text):
    """Docker writes 1.03GB."""
    amount, unit = re.fullmatch(r"([\d.]+)([kMGT]?)B", text).groups()
    return int(float(amount) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[unit])

def many(n, one, several=None):
    return f"{n} {one if n == 1 else several or one + 's'}"

def plan(items, notes=(), **more):
    """What a preview answers: the things it would touch, the heaviest first."""
    return {"items": sorted(items, key=lambda i: -(i.get("size") or 0)), "notes": list(notes), **more}

def media_env():
    return dict(re.findall(r"^([A-Z_]+)=(.*)$", (MEDIA / "env/.env").read_text(), re.M))

def ask(url, **headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as res:
        return json.loads(res.read())

def jellyfin(path):
    return ask("http://127.0.0.1:18096" + path, Authorization=f'MediaBrowser Token="{media_env()["JELLYFIN_API_KEY"]}"')

def watching():
    return [s["NowPlayingItem"]["Name"] for s in jellyfin("/Sessions") if s.get("NowPlayingItem")]

def unready():
    """Pods that should be up and are not."""
    return {f"{p['metadata']['namespace']}/{p['metadata']['name']}" for p in kubectl("get", "pods", "-A")["items"]
            if p["status"].get("phase") not in ("Running", "Succeeded") or p["status"]["phase"] == "Running" and not all(c["ready"] for c in p["status"].get("containerStatuses", []))}

def still_well(job, before):
    """Stops a cleaning if an app that was up went down since."""
    if (lost := unready() - before) and (time.sleep(45) or (lost := unready() - before)):
        raise Failed(f"Stopped: {', '.join(sorted(lost))} went down in the middle.")

# Images of the cluster.

def full_name(image):
    """The complete name that containerd uses: redis:8 is docker.io/library/redis:8."""
    first, _, rest = image.partition("/")
    if not rest:
        image = "docker.io/library/" + image
    elif "." not in first and ":" not in first and first != "localhost":
        image = "docker.io/" + image
    return image if "@" in image or ":" in image.rsplit("/", 1)[-1] else image + ":latest"

def named(o):
    """Every image that a manifest mentions, at any depth."""
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "image" and isinstance(v, str):
                yield v
            else:
                yield from named(v)
    elif isinstance(o, list):
        for v in o:
            yield from named(v)

def sort_images(images, used, wanted, keep, made):
    """(what goes, how many stay). `used`: ids and names in containers. `wanted`: names in manifests. `made` dates an image: the newest `keep` unused of each app stay."""
    digests = {w.split("@")[1] for w in wanted if "@" in w}
    old, stay = {}, 0
    for i in images:
        names = set(i.get("repoTags") or []) | set(i.get("repoDigests") or [])
        if i.get("pinned") or not i.get("repoDigests") or i["id"] in used or names & (used | wanted) or any(n.split("@")[-1] in digests for n in names):
            stay += 1
        else:
            old.setdefault(i["repoDigests"][0].split("@")[0], []).append(i)
    going = []
    for repository, group in old.items():
        group.sort(key=lambda i: made(i["id"]), reverse=True)
        stay += len(group[:keep])
        going += [{"id": i["id"], "size": int(i["size"]), "repository": repository} for i in group[keep:]]
    return going, stay

def in_containers():
    boxes = json.loads(sh("k3s", "crictl", "ps", "-a", "-o", "json"))["containers"]
    return {x for b in boxes for x in (b["imageRef"], b["image"]["image"], b.get("imageId")) if x}

def old_images(keep):
    images = json.loads(sh("k3s", "crictl", "images", "-o", "json"))["images"]
    wanted = {full_name(n) for kind in ("deploy", "sts", "ds", "cronjob", "job", "pod") for i in kubectl("get", kind, "-A")["items"] for n in named(i["spec"])}
    return sort_images(images, in_containers(), wanted, keep, lambda i: json.loads(sh("k3s", "crictl", "inspecti", i))["info"]["imageSpec"].get("created", ""))

@task("images", "Old versions of the apps", "Every deploy leaves the previous image on the disk. This removes the ones that no app uses any more.",
      group="Clean", fields=[number("keep", "Versions to keep of each app, to go back quickly", 1, 0, 5)],
      schedule={"every": "week", "at": "04:30", "on": 6}, touches="Container images of the cluster", spares="Images in use, and any image that a manifest names")
def images(job):
    going, stay = old_images(job.params["keep"])
    if job.preview:
        groups = {}
        for i in going:
            g = groups.setdefault(i["repository"], {"name": i["repository"].split("/", 1)[-1], "count": 0, "size": 0})
            g["count"] += 1
            g["size"] += i["size"]
        items = [{"name": g["name"], "detail": many(g["count"], "version"), "size": g["size"]} for g in groups.values()]
        return {"summary": f"{many(len(going), 'image')} to remove, {stay} stay", "result": plan(items, ["Images share layers, so the space that comes back differs a little from the sum."] if items else [])}
    before, start, gone, kept = unready(), free(), 0, []
    for n, i in enumerate(going):
        if n % 20 == 0:
            job.check()
            used = in_containers()
            still_well(job, before)
        if i["id"] in used:
            continue
        try:
            sh("k3s", "crictl", "--timeout", "120s", "rmi", i["id"])
            gone += 1
            job.say(f"Removed {i['repository'].split('/', 1)[-1]} ({size(i['size'])})")
        except Failed as e:
            kept.append(i["repository"])
            job.say(str(e), "warn")
        job.progress((n + 1) / len(going))
    still_well(job, before)
    freed = max(free() - start, 0)
    return {"summary": f"{many(gone, 'image')} removed" + (f", {len(kept)} could not be" if kept else ""), "freed": freed}

@task("docker", "Leftovers of the streaming server's builds", "Images that Docker keeps after an update, and the cache of builds.",
      group="Clean", fields=[number("days", "Only what is older than", 7, 1, 90, "days")],
      schedule={"every": "month", "at": "04:50", "on": 1}, touches="Docker images and build cache", spares="Volumes, containers, and every image that the streaming server's files name")
def docker(job):
    limit = time.time() - job.params["days"] * 86400
    named_here = "\n".join(p.read_text(errors="ignore") for folder in ("compose", "scripts", "env") for p in (MEDIA / folder).rglob("*") if p.is_file())
    using = set(sh("docker", "ps", "-aq", "--no-trunc", "--format", "{{.Image}}").split()) | set(sh("docker", "inspect", "--format", "{{.Image}}", *sh("docker", "ps", "-aq").split()).split())
    going = []
    for i in json.loads(sh("docker", "image", "inspect", *dict.fromkeys(sh("docker", "images", "-q", "--no-trunc").split()))):
        names = (i.get("RepoTags") or []) + (i.get("RepoDigests") or [])
        made = time.mktime(time.strptime(i["Created"][:19], "%Y-%m-%dT%H:%M:%S")) if i.get("Created") else 0
        if i["Id"] not in using and not set(names) & using and made < limit and not any(n.split("@")[-1] in named_here if "@" in n else n in named_here for n in names):
            going.append({"id": i["Id"], "name": (names or [i["Id"][7:19]])[0].split("@")[0], "size": i["Size"]})
    pieces = json.loads(sh("docker", "system", "df", "-v", "--format", "{{json .BuildCache}}") or "[]")
    cache = sum(bytes_of(p["Size"]) for p in pieces if p["InUse"] == "false" and p["LastUsedAt"][:19] < time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(limit)))
    if job.preview:
        return {"summary": f"{many(len(going), 'image')}, and {size(cache)} of build cache", "result": plan([{"name": i["name"], "detail": "image", "size": i["size"]} for i in going] + ([{"name": "Build cache", "detail": f"what is older than {job.params['days']} days", "size": cache}] if cache else []))}
    start = free()
    for i in going:
        job.check()
        job.say(f"Removing {i['name']}")
        sh("docker", "rmi", i["id"], ok=(0, 1))
    job.say("Removing the build cache")
    sh("docker", "builder", "prune", "-f", "--filter", f"until={job.params['days'] * 24}h")
    return {"summary": f"{many(len(going), 'image')} and the build cache removed", "freed": max(free() - start, 0)}

@task("transcodes", "Leftovers of playback", "When a browser cannot play a file as it is, Jellyfin writes a converted copy in pieces. Some stay behind after the film is closed.",
      group="Clean", schedule={"every": "day", "at": "05:10"}, touches="Converted pieces in Jellyfin's cache", spares="Films and series. Does nothing while someone watches")
def transcodes(job):
    files = [f for f in os.scandir(TRANSCODES) if f.is_file() and f.name.rsplit(".", 1)[-1] in ("ts", "mp4", "m4s", "m3u8", "vtt")]
    total, now = sum(f.stat().st_size for f in files), watching()
    if now:
        return {"summary": f"Someone is watching {now[0]}, so nothing was touched", "freed": 0, "result": plan([], [f"Someone is watching {now[0]}. Try again later."])}
    if job.preview:
        return {"summary": f"{many(len(files), 'piece')}, {size(total)}", "result": plan([{"name": "Converted pieces", "detail": many(len(files), "file"), "size": total}] if files else [])}
    for f in files:
        os.unlink(f.path)
    return {"summary": f"{many(len(files), 'piece')} removed", "freed": total}

@task("logs", "Old logs and downloaded packages", "The system journal, rotated logs, and the installers that apt keeps after using them.",
      group="Clean", fields=[number("days", "Keep the journal of the last", 14, 3, 90, "days")],
      schedule={"every": "week", "at": "05:20", "on": 6}, touches="/var/log/journal, rotated files of /var/log, /var/cache/apt", spares="Who signed in to the server, what was installed, and the logs of the apps")
def logs(job):
    limit = time.time() - job.params["days"] * 86400
    rotated = [p for p in Path("/var/log").rglob("*") if re.search(r"\.(gz|xz|\d+)$", p.name) and p.is_file() and not p.is_symlink() and "journal" not in p.parts and "pods" not in p.parts and "containers" not in p.parts and p.stat().st_mtime < limit
               and not p.name.startswith("auth.log") and p.parent.name != "apt"]  # who came in and what was installed: tiny, and all there is after an incident
    installers = [p for p in Path("/var/cache/apt/archives").glob("*.deb")]
    weigh = lambda files: sum(p.stat().st_size for p in files)
    if job.preview:
        journal = sum(p.stat().st_size for p in Path("/var/log/journal").rglob("*@*.journal") if p.stat().st_mtime < limit)
        rows = [("Journal", f"older than {job.params['days']} days", journal), ("Rotated logs", many(len(rotated), "file"), weigh(rotated)), ("Installers", many(len(installers), "package"), weigh(installers))]
        return {"summary": size(sum(r[2] for r in rows)), "result": plan([{"name": n, "detail": d, "size": s} for n, d, s in rows if s])}
    start = free()
    job.say(sh("journalctl", f"--vacuum-time={job.params['days']}d", "-q") or "Journal trimmed")
    for p in rotated:
        p.unlink(missing_ok=True)
    job.say(f"{many(len(rotated), 'rotated log')} removed")
    sh("apt-get", "clean")
    return {"summary": "Logs and installers removed", "freed": max(free() - start, 0)}

# The system.

# Docker restarts the streaming server. A new systemd once left the journal stopped, and k3s with it (see the runbook).
HANDS_OFF = re.compile(r"^(docker|containerd|systemd|libsystemd|libnss-|libpam-systemd|udev|libudev|libc6|libc-bin|dbus)")

def upgradable():
    out = []
    for line in sh("apt", "list", "--upgradable", env={"LC_ALL": "C"}).splitlines():
        if m := re.match(r"([^/]+)/(\S+) (\S+) \S+ \[upgradable from: ([^]]+)]", line):
            out.append({"name": m[1], "from": m[4], "to": m[3], "security": "-security" in m[2]})
    return out

@task("packages", "Updates of the operating system", "Ubuntu already installs security fixes by itself every day. This brings the rest, or does it now.",
      group="Update", fields=[choice("which", "Install", "all", ("security", "Security fixes only"), ("all", "Everything that keeps the same packages"))],
      schedule={"every": "week", "at": "05:40", "on": 6}, touches="Packages of Ubuntu", spares="Docker, systemd, k3s and the kernel in use. Never restarts the server: it says when a restart is needed")
def packages(job):
    sh("apt-get", "update", "-qq", timeout=300)
    found = [p for p in upgradable() if job.params["which"] == "all" or p["security"]]
    going, left = [p for p in found if not HANDS_OFF.match(p["name"])], [p["name"] for p in found if HANDS_OFF.match(p["name"])]
    notes = [f"{', '.join(left)} left out, because they restart more than themselves. The runbook covers them."] if left else []
    if job.preview or not going:
        return {"summary": f"{many(len(going), 'package')} to update" if going else "Everything is up to date",
                "result": plan([{"name": p["name"], "detail": f"{p['from']} to {p['to']}" + (", security" if p["security"] else "")} for p in going], notes)}
    before = unready()
    job.say(f"Installing {many(len(going), 'package')}")
    quiet = {"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_MODE": "l", "NEEDRESTART_SUSPEND": "1"}
    # In a unit of its own, so that nothing that happens to the agent leaves it half done.
    out = sh("systemd-run", "--wait", "--pipe", "--quiet", "--collect", "--unit=homelab-apt", *(f"--setenv={k}={v}" for k, v in quiet.items()), "apt-get", "install", "-y", "-q", "--only-upgrade", "--no-remove", "-o", "Dpkg::Options::=--force-confold", *(p["name"] for p in going), timeout=1800)
    for line in out.splitlines():
        if line.startswith("Setting up"):
            job.say(line)
    for unit in ("systemd-journald", "k3s", "docker"):
        if sh("systemctl", "is-active", unit, ok=(0, 3)).strip() != "active":
            job.say(f"{unit} was stopped, starting it again", "warn")
            sh("systemctl", "restart", unit)
    still_well(job, before)
    restart = Path("/var/run/reboot-required").exists()
    return {"summary": f"{many(len(going), 'package')} updated" + (". The server needs a restart to use the new kernel" if restart else ""), "result": plan([], notes)}

# Backups.

def run_job(namespace, name, manifest, wait, heard):
    """Runs a Kubernetes job to the end. `heard` receives each line as it is printed."""
    sh("k3s", "kubectl", "-n", namespace, "create", "-f", "-", input=json.dumps(manifest))
    try:
        until, lines = time.time() + wait, []
        while time.time() < until:
            status = kubectl("-n", namespace, "get", "job", name)["status"]  # before the log, so that the last lines are in it
            printed = sh("k3s", "kubectl", "-n", namespace, "logs", f"job/{name}", ok=(0, 1)).splitlines()
            for line in printed[len(lines):]:
                heard(line)
            lines = printed
            if status.get("succeeded"):
                return
            if any(c["type"] == "Failed" and c["status"] == "True" for c in status.get("conditions", [])):
                raise Failed("The job failed.\n" + "\n".join(lines[-15:]))
            time.sleep(3)
        raise Failed("It took too long.")
    finally:
        sh("k3s", "kubectl", "-n", namespace, "delete", "job", name, "--wait=false", "--ignore-not-found")

def manual_job(cron, name, change=lambda box: None):
    spec = json.loads(json.dumps(cron["spec"]["jobTemplate"]["spec"]))
    spec |= {"backoffLimit": 0, "ttlSecondsAfterFinished": 600}
    change(spec["template"]["spec"]["containers"][0])
    return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "namespace": cron["metadata"]["namespace"], "labels": {"app.kubernetes.io/managed-by": "homelab-agent"}}, "spec": spec}

def backup_jobs():
    return [c for c in kubectl("get", "cronjobs", "-A")["items"] if c["metadata"]["name"].endswith("backup")]

@task("backup", "Back up the databases now", "The same backup that runs every night at 00:00, without waiting for it. Good before a risky change. The last five are kept.",
      group="Protect", touches="One new file per database in Cloudflare R2", spares="The nightly backups, which stay apart, and the databases, which are only read", preview=False)
def backup(job):
    said = []
    def heard(line):
        if "backup ok" in line or "WARNING" in line:
            said.append(line)
            job.say(line, "warn" if "WARNING" in line else "info")
    for cron in backup_jobs():
        ns, name = cron["metadata"]["namespace"], f"backup-now-{int(time.time())}"
        job.say(f"Backing up {ns}")
        run_job(ns, name, manual_job(cron, name, lambda box: box.setdefault("env", []).append({"name": "MANUAL", "value": "1"})), 900, heard)
    good = [s for s in said if "backup ok" in s]
    if not good or len(good) != len(said):
        raise Failed("At least one database was not saved.")
    return {"summary": f"{many(len(good), 'database')} saved"}

RESTORE = r"""set -eu
E="--endpoint-url ${R2_ENDPOINT}"
apk add --no-cache aws-cli >/dev/null
export PGDATA=/tmp/check; mkdir -p "$PGDATA"; chown postgres "$PGDATA"
su-exec postgres initdb -A trust >/dev/null 2>&1
su-exec postgres pg_ctl -w -o "-c listen_addresses='' -c fsync=off -c shared_buffers=32MB" start >/dev/null
unset PGPASSWORD
for folder in $(aws s3api list-objects-v2 --bucket "$R2_BUCKET" --delimiter / $E --query 'CommonPrefixes[].Prefix' --output text); do
  name=${folder%/}
  case "$name" in manual|removed) continue ;; esac
  key=$(aws s3api list-objects-v2 --bucket "$R2_BUCKET" --prefix "$folder" $E --query 'sort_by(Contents,&LastModified)[-1].Key' --output text)
  case "$key" in *.sql.gz) ;; *) continue ;; esac
  aws s3 cp "s3://$R2_BUCKET/$key" /tmp/dump.sql.gz $E >/dev/null
  psql -q -U postgres -c 'drop database if exists restored' -c 'create database restored' >/dev/null
  gunzip -c /tmp/dump.sql.gz | psql -q -U postgres restored >/dev/null 2>/tmp/errors || true
  psql -q -U postgres restored -c analyze
  tables=$(psql -At -U postgres restored -c "select count(*) from pg_stat_user_tables")
  rows=$(psql -At -U postgres restored -c "select coalesce(sum(n_live_tup),0) from pg_stat_user_tables")
  echo "CHECK $name $(basename "$key") $(wc -c < /tmp/dump.sql.gz) $tables $rows $(grep -vc 'role .* does not exist' /tmp/errors || true)"
done
"""

@task("restore", "Prove that the backups work", "Downloads the newest backup of each database, restores it into a temporary one and counts what came back.",
      group="Protect", schedule={"every": "week", "at": "02:00", "on": 6}, preview=False, touches="Nothing. The temporary database disappears at the end", spares="The real databases, which are not opened")
def restore(job):
    items, bad = [], []
    def heard(line):
        if not line.startswith("CHECK "):
            return
        _, name, file, weight, tables, rows, errors = line.split()
        good = int(tables) > 0 and int(errors) == 0
        text = f"{many(int(tables), 'table')}, {int(rows):,} rows" + ("" if int(errors) == 0 else f", {errors} errors")
        items.append({"name": name, "detail": f"{file}: {text}", "size": int(weight), "state": "ok" if good else "bad"})
        job.say(f"{name}: {text}", "info" if good else "error")
        if not good:
            bad.append(name)
    for cron in backup_jobs():
        ns, name = cron["metadata"]["namespace"], f"restore-check-{int(time.time())}"
        job.say(f"Restoring what {ns} saved")
        def check_instead(box):
            box["args"], box["resources"] = [RESTORE], {"requests": {"cpu": "20m", "memory": "64Mi"}, "limits": {"memory": "512Mi"}}
        run_job(ns, name, manual_job(cron, name, check_instead), 1200, heard)
    if bad or not items:
        raise Failed(f"Could not restore {', '.join(bad) or 'anything'}.")
    return {"summary": f"{many(len(items), 'backup')} restored and read", "result": plan(items)}

# The cluster itself, and the small volumes that no database backup covers.

K3S, COPIES = Path("/var/lib/rancher/k3s"), Path("/var/backups/homelab")
SMALL = {"sso_access": "Who may open what", "ops_ops": "Routines and their history", "9router_9router-data": "9Router", "mixtape_mixtape-data": "Mixtape"}

# What the streaming apps make again by themselves.
AGAIN = {"cache", "log", "logs", "Backups", "MediaCover"}

def copy_whole(source, to, skip=()):
    """Copies a file or a folder. A SQLite database is copied by SQLite, so it comes out right even while it is in use."""
    if source.is_dir():
        to.mkdir(parents=True, exist_ok=True)
        for child in source.iterdir():
            if (child.is_dir() or child.is_file()) and child.name not in skip and not child.name.endswith(("-wal", "-shm")):
                copy_whole(child, to / child.name, skip)
        return
    with source.open("rb") as f:
        database = f.read(16) == b"SQLite format 3\0"
    if not database:
        shutil.copy2(source, to)
        return
    with closing(sqlite3.connect(f"file:{urllib.parse.quote(str(source))}?mode=ro", uri=True)) as live, closing(sqlite3.connect(to)) as copy:
        live.backup(copy)
        if copy.execute("pragma quick_check").fetchone()[0] != "ok":
            raise Failed(f"The copy of {source.name} came out broken.")

@task("cluster", "Copy the cluster itself", "What Kubernetes knows, its key, and the small volumes: who may open what, the history of the routines, 9Router, Mixtape and the settings of the streaming apps. It is the way back from a bad update of k3s.",
      fields=[number("keep", "Copies to keep", 7, 2, 30)], group="Protect", schedule={"every": "day", "at": "01:15"}, preview=False,
      touches="One new file in /var/backups/homelab, that only root reads", spares="What is copied stays in use the whole time. The databases of the apps have backups of their own")
def cluster_copy(job):
    COPIES.mkdir(mode=0o700, parents=True, exist_ok=True)
    for cut in COPIES.glob("*.part"):  # of a copy that did not end
        cut.unlink()
    parts = {"cluster": ("Kubernetes", [K3S / "server/db/state.db", K3S / "server/token"])}
    parts |= {name: (label, [p]) for name, label in SMALL.items() for p in (K3S / "storage").glob(f"pvc-*_{name}")}
    parts |= {"streaming": ("Streaming apps", [STATE / "config"])} if (STATE / "config").is_dir() else {}
    items, file = [], COPIES / f"{time.strftime('%Y-%m-%d-%H%M%S')}.tar.gz"
    with tempfile.TemporaryDirectory(dir=COPIES, prefix=".making-") as making:
        for n, (name, (label, sources)) in enumerate(parts.items()):
            job.check()
            folder = Path(making, name)
            folder.mkdir()
            for source in sources:
                copy_whole(source, folder if source.is_dir() else folder / source.name, AGAIN if name == "streaming" else ())
            weight = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
            items.append({"name": label, "size": weight})
            job.say(f"{label}: {size(weight)}")
            job.progress((n + 1) / (len(parts) + 1))
        with os.fdopen(os.open(file.with_suffix(".part"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", compresslevel=6) as tar:
            tar.add(making, arcname=".")
    file.with_suffix(".part").rename(file)
    for old in sorted(COPIES.glob("*.tar.gz"))[:-job.params["keep"]]:
        old.unlink()
    return {"summary": f"{many(len(items), 'part')} copied, {size(file.stat().st_size)}", "result": plan(items)}

# Vulnerabilities.

BOXES = Path("/run/k3s/containerd/io.containerd.runtime.v2.task/k8s.io")
SCANNED = Path("/var/lib/homelab-agent/trivy")
LEVELS = ("CRITICAL", "HIGH")

REPAIRED = "com.mateuseap.repaired-from"  # what a repaired image says about where it came from (updates/safe.py)

def running_images():
    """One running container of each image, with the folder where its files are. Docker does not show that folder, so its images are read from a copy.
    A repaired image goes by the name of the one it replaces."""
    from repairs import streaming_asks
    out = {}
    def meet(id, image, labels, root):
        came = labels().get(REPAIRED) if image.startswith("ghcr.io/mateuseap/safe") else None
        return out.setdefault(id, {"image": came or image, "repaired": bool(came), "root": root, "apps": set()})["apps"]
    for b in json.loads(sh("k3s", "crictl", "ps", "-o", "json"))["containers"]:
        says = lambda: json.loads(sh("k3s", "crictl", "inspecti", "-o", "json", b["imageRef"]))["info"]["imageSpec"]["config"].get("Labels") or {}
        meet(b["imageRef"], b["image"].get("userSpecifiedImage") or b["image"]["image"], says, str(BOXES / b["id"] / "rootfs")).add(b["labels"]["io.kubernetes.pod.namespace"])
    up = sh("docker", "ps", "-q").split()
    asks = {i.split("@")[-1]: i for i in streaming_asks().values()} if up else {}  # Docker may know an image only by its digest, and the list has its version
    for b in json.loads(sh("docker", "inspect", *up)) if up else []:
        meet(b["Image"], asks.get(b["Config"]["Image"].split("@")[-1], b["Config"]["Image"]), lambda: b["Config"].get("Labels") or {}, None).add(b["Name"].strip("/").removeprefix("media-"))
    return out

def read_report(report):
    """Counts of what matters in a Trivy report, and the worst findings that already have a fix."""
    seen = {}
    for part in report.get("Results") or []:
        for v in part.get("Vulnerabilities") or []:
            if v["Severity"] in LEVELS:
                seen[v["VulnerabilityID"], v["PkgName"]] = {"id": v["VulnerabilityID"], "package": v["PkgName"], "has": v.get("InstalledVersion"), "fixed": v.get("FixedVersion") or None, "level": v["Severity"].lower(), "title": (v.get("Title") or "")[:160]}
    found = sorted(seen.values(), key=lambda v: (v["level"] != "critical", not v["fixed"], v["id"]))
    return {"critical": sum(v["level"] == "critical" for v in found), "high": sum(v["level"] == "high" for v in found), "fixable": sum(bool(v["fixed"]) for v in found), "worst": found[:12]}

KNOWN = SCANNED.parent / "vulnerabilities.json"

def known():
    return json.loads(KNOWN.read_text()) if KNOWN.exists() else []

def scan(job, only=None):
    """Reads the images that run, or the ones that `only` says yes to, one at a time and with little processor. What was found before about the others stays."""
    from repairs import given
    image = given(re.search(r"(?m)^TRIVY=(.+)$", (HOME / "images.env").read_text())[1])
    work = SCANNED / "work"
    work.mkdir(parents=True, exist_ok=True)  # where Trivy unpacks what it downloads
    trivy = ("docker", "run", "--rm", "--cpus", "0.6", "--memory", "900m", "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "--cap-add", "DAC_READ_SEARCH", "--read-only", "--tmpfs", "/tmp", "-e", "TMPDIR=/cache/work", "-v", f"{SCANNED.resolve()}:/cache")
    look = ("--scanners", "vuln", "--severity", ",".join(LEVELS), "--skip-db-update", "--offline-scan", "-q", "-f", "json")
    job.say("Downloading today's list of vulnerabilities")
    sh(*trivy, image, "--cache-dir", "/cache", "image", "--download-db-only", "-q", timeout=900)
    running, before = running_images(), {i["image"]: i for i in known()}
    chosen = sorted(((id, i) for id, i in running.items() if only is None or only(i["image"])), key=lambda x: x[1]["image"])
    out = []
    for n, (id, i) in enumerate(chosen):
        job.check()
        name = i["image"].split("@")[0]
        try:
            work.mkdir(exist_ok=True)
            if i["root"]:
                command = ("-v", f"{i['root']}:/app:ro", image, "--cache-dir", "/cache", "rootfs", *look, "/app")
            else:
                sh("docker", "save", id, "-o", str(work / "image.tar"), timeout=600)
                command = (image, "--cache-dir", "/cache", "image", "--cache-backend", "memory", "--input", "/cache/work/image.tar", *look)
            report = json.loads(sh(*trivy, "--network", "none", *command, timeout=900))
        except (Failed, ValueError, subprocess.TimeoutExpired) as e:
            job.say(f"{name}: could not be read. {str(e)[-200:]}", "warn")
            continue
        finally:
            shutil.rmtree(work, ignore_errors=True)
        found = {"image": name, "apps": sorted(i["apps"]), "repaired": i["repaired"], **read_report(report)}
        if (left := before.get(name, {}).get("left")) == found["fixable"]:
            found["left"] = left
        out.append(found)
        job.say(f"{name}: {found['critical']} critical, {found['high']} high, {found['fixable']} with a fix", "warn" if found["critical"] else "info")
        job.progress((n + 1) / len(chosen)) if only is None else None
    return out

def tell_known(found):
    """Keeps what was found, and tells it with what can be done about each image."""
    import gitops
    found.sort(key=lambda i: (-i["critical"], -i["high"]))
    KNOWN.write_text(json.dumps(found))
    gitops.tell_ways()

@task("vulnerabilities", "Look for known vulnerabilities", "Reads the packages inside each running app and compares them with the public lists of vulnerabilities. Slow on purpose: one app at a time, with little processor.",
      group="Protect", schedule={"every": "day", "at": "03:00"}, preview=False, touches="Nothing. It only reads", spares="")
def vulnerabilities(job):
    out = scan(job)
    tell_known(out)
    critical, fixable = sum(i["critical"] for i in out), sum(i["fixable"] for i in out)
    return {"summary": f"{many(len(out), 'image')} read: {critical} critical, {sum(i['high'] for i in out)} high, {fixable} with a fix",
            "result": plan([{"name": i["image"], "detail": f"{i['critical']} critical, {i['high']} high, {i['fixable']} with a fix", "state": "bad" if i["critical"] else "warn" if i["high"] else "ok"} for i in out])}

# A look at everything.

@task("checkup", "Check everything", "One look at the whole server: apps, addresses, certificates, backups, disk and services of the system.",
      group="Protect", schedule={"every": "day", "at": "07:00"}, preview=False, touches="Nothing. It only looks")
def checkup(job):
    import facts
    rows = []
    def row(name, good, detail, warn=False):
        rows.append({"name": name, "detail": detail, "state": "ok" if good else "warn" if warn else "bad"})
        job.say(f"{name}: {detail}", "info" if good else "warn" if warn else "error")
    apps = kubectl("get", "applications.argoproj.io", "-n", "argocd")["items"]
    off = [a["metadata"]["name"] for a in apps if a["status"].get("sync", {}).get("status") != "Synced" or a["status"].get("health", {}).get("status") != "Healthy"]
    row("Apps in ArgoCD", not off, f"{len(apps)} as declared in git" if not off else f"{', '.join(off)} differ from git or are not healthy")
    down = unready()
    row("Pods", not down, "all ready" if not down else f"not ready: {', '.join(sorted(down))}")
    job.progress(0.2)
    addresses = facts.addresses()["hosts"]
    lost = [a["host"] for a in addresses if a["status"] is None or a["status"] >= 500]
    row("Public addresses", not lost, f"{len(addresses)} answer" if not lost else f"{', '.join(lost)} do not answer")
    # cert-manager renews with a third of the life left, and lives are getting shorter, so a share says more than a number of days
    soon = [a["host"] for a in addresses if a["until"] and a["until"] - time.time() < (a["until"] - a["since"]) / 4]
    row("Certificates", not soon, "all renewed in time" if not soon else f"{', '.join(soon)} should have been renewed by now", warn=True)
    elsewhere = [a["host"] for a in addresses if a["points"] and not a["here"]]
    row("DNS", not elsewhere, "every name points only here" if not elsewhere else f"{', '.join(elsewhere)} also points somewhere else", warn=True)
    ajar = [a["host"] for a in addresses if a["gate"] and a["status"] == 200]
    row("Private apps", not ajar, "closed to strangers" if not ajar else f"{', '.join(ajar)} opened without signing in")
    job.progress(0.6)
    for cron in backup_jobs():
        at = cron.get("status", {}).get("lastSuccessfulTime")
        age = (time.time() - facts.when(at)) / 3600 if at else None
        row(f"Backup of {cron['metadata']['namespace']}", age is not None and age < 26, f"{age:.0f} hours ago" if age is not None else "never finished")
    use = shutil.disk_usage("/")
    row("Disk", use.used / use.total < 0.8, f"{use.used / use.total:.0%} used, {size(use.free)} free", warn=use.used / use.total < 0.9)
    failed = [line.split()[0] for line in sh("systemctl", "--failed", "--plain", "--no-legend").splitlines() if line]
    row("Services of the system", not failed, "none failed" if not failed else f"failed: {', '.join(failed)}")
    pending = Path("/var/run/reboot-required").exists()
    row("Restart", not pending, "not needed" if not pending else "the server needs one to use the new kernel", warn=True)
    learn("addresses", {"hosts": addresses})
    bad, warn = sum(r["state"] == "bad" for r in rows), sum(r["state"] == "warn" for r in rows)
    return {"summary": "Everything is well" if not bad + warn else f"{bad + warn} of {len(rows)} need attention", "result": plan(rows)}
