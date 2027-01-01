"""Changes that live in git: addresses, apps, versions. Nothing here writes to git, and there is no key of GitHub on this server.

Showing one works out the change on the copy of the repository in this server, and writes the request for the owner to
send from their own GitHub account. The workflow changes.yml does it, and this file follows, tells ArgoCD, and looks at the result.
"""
import base64
import concurrent.futures
import gzip
import json
import re
import secrets
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

import facts
import r2
import repairs
import tasks
from agent import HOME, Failed, choice, follow_main, kubectl, learn, sh, switch, task, text
from tasks import many, size, unready

ROOT = HOME.parent
sys.path += [str(ROOT / "changes"), str(ROOT / "updates")]
import plan as planner  # noqa: E402
import check  # noqa: E402
import domains  # noqa: E402
import fixes  # noqa: E402
import images  # noqa: E402
from domains import LAB  # noqa: E402
from tree import No, Tree, chart_app  # noqa: E402

REPO = "mateuseap/homelab"
KEPT = Path("/var/lib/homelab-agent/requests")
STATUS = Path("/var/lib/homelab-agent/status.git")
ENV = {"KUBECONFIG": "/etc/rancher/k3s/k3s.yaml"}

# What stands between a request and its address opening.

def doh(host, kind):
    """The records of a name, as two resolvers of the world see them. None if they do not agree yet."""
    def one(url):
        req = urllib.request.Request(f"{url}?{urllib.parse.urlencode({'name': host, 'type': kind})}", headers={"Accept": "application/dns-json", "User-Agent": "homelab-agent"})
        with urllib.request.urlopen(req, timeout=10) as res:
            return sorted(a["data"].strip(".").lower() for a in json.load(res).get("Answer", []) if a["type"] == {"A": 1, "AAAA": 28, "CAA": 257}[kind])
    seen = [one("https://dns.google/resolve"), one("https://cloudflare-dns.com/dns-query")]
    return seen[0] if seen[0] == seen[1] else None

def dns(host, look=doh):
    """What to change at the registrar for this address to open, as rows. Empty when it is right."""
    if host.endswith("." + LAB):
        return []
    four, six, rows = look(host, "A"), look(host, "AAAA"), []
    if four is None or six is None:
        return [{"do": "wait", "type": "A", "name": host, "value": "still spreading through the world"}]
    if facts.SERVER not in four:
        rows.append({"do": "add", "type": "A", "name": host, "value": facts.SERVER})
    rows += [{"do": "remove", "type": "A", "name": host, "value": v} for v in four if v != facts.SERVER]
    rows += [{"do": "remove", "type": "AAAA", "name": host, "value": v} for v in six]
    parts = host.split(".")
    for up in range(len(parts) - 1):  # the closest rule about who may write certificates is the one that counts
        name = ".".join(parts[up:])
        if found := look(name, "CAA"):
            writers = [r for r in found if re.match(r'\d+ issue ', r)]
            if writers and not any("letsencrypt.org" in r for r in writers):
                rows.append({"do": "add", "type": "CAA", "name": name, "value": '0 issue "letsencrypt.org"'})
            break
    return rows

def pull_secret():
    """The key that opens the private images, as the other apps have it."""
    return base64.b64decode(kubectl("-n", "core", "get", "secret", "ghcr-pull")["data"][".dockerconfigjson"]).decode()

def newest(image, tag="latest", private=False):
    """The digest that a tag has in GitHub's registry now. None if there is no such image, or it is private."""
    name = image.removeprefix("ghcr.io/")
    given = {"Authorization": "Basic " + json.loads(pull_secret())["auths"]["ghcr.io"]["auth"]} if private else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://ghcr.io/token?service=ghcr.io&scope=repository:{name}:pull", headers=given), timeout=20) as res:
            token = json.load(res)["token"]
        kinds = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
        with urllib.request.urlopen(urllib.request.Request(f"https://ghcr.io/v2/{name}/manifests/{tag}", headers={"Authorization": f"Bearer {token}", "Accept": kinds}, method="HEAD"), timeout=20) as res:
            return res.headers["docker-content-digest"]
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            return None
        raise

def seal(namespace, name, key, value):
    return sh("kubeseal", "--raw", "--from-file=/dev/stdin", "--namespace", namespace, "--name", name, input=value, env=ENV).strip()

# Showing a change, and writing the request.

def write(kind, values, said, **more):
    """Keeps the request and returns the page of GitHub that sends it, already filled in."""
    request = {"id": secrets.token_hex(5), "kind": kind, **values}
    KEPT.mkdir(parents=True, exist_ok=True)
    for old in KEPT.iterdir():
        if time.time() - old.stat().st_mtime > 7 * 86400:
            old.unlink()
    (KEPT / f"{request['id']}.json").write_text(json.dumps({"request": request, "said": said}))
    title = said["title"][0].upper() + said["title"][1:]
    body = f"Core wrote this request. Press the green button and it happens: the change is tested, released, watched, and undone if something stops answering.\n\n**{title}**\n\n" + "".join(
        f"- {f['how'].capitalize()} `{f['path']}`\n" for f in said.get("files", [])) + f"\n<!-- core-request -->\n```json\n{json.dumps(request)}\n```\n"
    return {"request": request["id"], "title": title, "issue": f"https://github.com/{REPO}/issues/new?" + urllib.parse.urlencode({"title": title, "body": body}, quote_via=urllib.parse.quote),
            "items": [{"name": f["path"], "detail": f["how"]} for f in said.get("files", [])], "notes": said["notes"], "steps": said["steps"], **more}

def show(job, kind, values, **more):
    if not job.preview:
        raise Failed("Show it first. The request that comes with it is what is carried out.")
    job.say("Working it out on a copy of the repository")
    try:
        follow_main()  # what was released a minute ago counts
    except Exception as e:
        print("follow_main:", e, file=sys.stderr, flush=True)
    try:
        tree, said = planner.plan(ROOT, {"kind": kind, **values})
    except No as e:
        raise Failed(str(e)) from None
    out = write(kind, values, said, diff=tree.diff()[:60000], **more)
    return {"summary": out["title"], "result": out}

HOST = r"[a-z0-9.-]{4,253}"
NAME = r"[a-z0-9][a-z0-9-]{1,28}[a-z0-9]"
WHO = choice("access", "Who may open it", "public", ("public", "Anyone"), ("google", "Only who I let in with Google"))
INDEX = switch("index", "Let search engines list it", True)
app_field = text("app", "App", NAME, "This is not the name of an app.")
host_field = text("host", "Address", HOST, "An address looks like app.example.com, without https:// or paths.")
name_field = text("name", "Name", NAME, "Use 3 to 30 small letters, numbers and hyphens.")
SAFE = "The other addresses, which are watched after the change. If one stops answering, everything goes back"
ask = lambda id, name, about, fields, spares=SAFE: task(id, name, about, fields=fields, lane="look", group="Ask", touches="The repository, by pull request", spares=spares)

def with_dns(job, kind, host):
    rows = dns(host)
    for row in rows:
        job.say(f"DNS: {row['do']} {row['type']} {row['name']} {row['value']}", "warn")
    return show(job, kind, job.params, dns=rows, ready=not rows)

@ask("domain-add", "Add an address", "One more address for an app, with its certificate.", [app_field, host_field, WHO, INDEX])
def domain_add(job):
    return with_dns(job, "domain-add", job.params["host"])

@ask("domain-rename", "Change an address", "Moves an app to another address, everywhere the repository mentions it.", [app_field, host_field, text("to", "New address", HOST, "An address looks like app.example.com, without https:// or paths."), switch("redirect", "Send whoever opens the old one to the new one", True)])
def domain_rename(job):
    return with_dns(job, "domain-rename", job.params["to"])

@ask("domain-remove", "Remove an address", "The app keeps running, and stops answering there.", [app_field, host_field])
def domain_remove(job):
    return show(job, "domain-remove", job.params, ready=True)

@ask("domain-settings", "Who opens an address, and who finds it", "Two different things: the first one is protection, the second is only a request to search engines.", [app_field, host_field, WHO, INDEX])
def domain_settings(job):
    return show(job, "domain-settings", job.params, ready=True)

TITLE = text("title", "Title", r"[^\n\r<>|`]{2,40}", "The title has 2 to 40 characters.")
ABOUT = text("about", "What it is for", r"[^\n\r<>|`]{10,160}", "Say what it is for in one line, from 10 to 160 characters.")
SIZE = choice("size", "Memory", "small", ("small", "Small, up to 96 MB"), ("medium", "Medium, up to 256 MB"), ("large", "Large, up to 512 MB"))
LANDING = switch("landing", "Show it on homelab.mateuseap.com", False)

@ask("app-create", "Create a project", "An app from a template: repository, image, address, certificate, database, metrics and backups.",
     [name_field, TITLE, ABOUT, choice("stack", "Kind", "site", ("site", "Site"), ("app", "Full app"), ("api", "API")), switch("database", "PostgreSQL of its own", False), host_field, WHO, INDEX, SIZE, switch("private", "Private repository", False), LANDING])
def app_create(job):
    p = job.params
    image, values = f"ghcr.io/mateuseap/{p['name']}", dict(p)
    built = bool(newest(image))
    if not built and newest(image, private=True):
        built, values["pull"] = True, seal(p["name"], "ghcr-pull", ".dockerconfigjson", pull_secret())
        values["private"] = True
    if p["database"]:
        job.say("Making the password of the database, and sealing it. Nobody sees it, me included")
        values["sealed"] = {"DATABASE_PASSWORD": seal(p["name"], "secrets", "DATABASE_PASSWORD", secrets.token_hex(24))}
    rows = dns(p["host"])
    repository = "https://github.com/new?" + urllib.parse.urlencode({"template_owner": "mateuseap", "template_name": f"template-{p['stack']}", "owner": "mateuseap", "name": p["name"], "description": p["about"], "visibility": "private" if p["private"] else "public"})
    out = show(job, "app-create", values, dns=rows, ready=built and not rows, built=built, repository=repository)
    job.say("The first image is in the registry" if built else "There is no image yet. Create the repository, and it builds one in about two minutes", "info" if built else "warn")
    return out

@ask("app-settings", "Change a project", "Its title, its size, and whether it is on.", [name_field, TITLE, ABOUT, SIZE, switch("running", "Running", True), LANDING])
def app_settings(job):
    return show(job, "app-settings", job.params, ready=True)

@ask("app-remove", "Remove a project", "Takes the app, its settings and its data off the server. The repository on GitHub stays.", [name_field], spares="The repository on GitHub, and a last copy of the database, which stays with the backups for 90 days")
def app_remove(job):
    return show(job, "app-remove", job.params, ready=True)

@ask("update", "Update", "Moves the chosen apps to the versions on the page, all in one change.", [text("versions", "Versions", r"[a-z0-9-]+=[\w.+-]+(,[a-z0-9-]+=[\w.+-]+){0,24}", "Choose at least one.")])
def update(job):
    if not job.preview:
        raise Failed("Show it first. The request that comes with it is what is carried out.")
    versions = dict(v.split("=") for v in job.params["versions"].split(","))
    said = {"title": "update " + ", ".join(f"{k} to {v}" for k, v in versions.items()), "notes": ["Each version is tested with the settings of this server before it is released."], "steps": [], "up": [], "down": []}
    out = write("update", {"versions": versions}, said, ready=True)
    return {"summary": out["title"], "result": out}

@ask("update-policy", "Which updates go in alone", "Nothing changes by itself unless you say so here.", [choice("level", "Without asking me", "never", ("never", "Nothing"), ("fixes", "Fixes, such as 1.4.2 to 1.4.3"), ("all", "Everything that passes the tests"))])
def update_policy(job):
    return show(job, "update-policy", job.params, ready=True)

# Known vulnerabilities.

def ways():
    """What was found in each image, with what takes it out."""
    report, projects = check.last_report(), {path.split("/")[1] for path in Tree(ROOT).files("apps/*/app.yaml")}
    book, listed, refused, found = images.last_book(), repairs.listing(), repairs.refused(), tasks.known()
    met = {fixes.bare(i["image"]) for i in found}
    for image, e in book.items():  # what only runs now and then, such as the backups. The scan never meets it, and the book knows it
        if e.get("runs") and fixes.bare(image) not in met:
            safe = bool(e["given"]) and listed.get(images.key(image)) == e["given"]
            critical, high = e["after" if safe else "before"]
            if critical + high:
                found.append({"image": image.split("@")[0], "apps": [], "critical": critical, "high": high, "fixable": critical + high - sum(e["after"]), "worst": [], "repaired": safe, "asleep": True})
    pins = fixes.pins(ROOT)
    return [{**i, "way": fixes.way(i, report, book, listed, projects, refused=refused, pins=pins)} for i in found]

def tell_ways():
    if found := ways():
        learn("vulnerabilities", {"images": found})

facts.EVERY.append((900, tell_ways))

# The daily round of the robot (updates.yml), told while it happens: which images are ready, and which are being repaired.
ROUND = {}  # the last one that was told

def told_round(run, jobs):
    """A round as Core shows it, from what GitHub says about its jobs."""
    state = lambda j: "queued" if j["status"] in ("queued", "waiting", "pending") else "running" if j["status"] != "completed" else "done" if j["conclusion"] == "success" else "failed"
    made = [{"image": images.short(j["name"].removeprefix("repair (").removesuffix(")")), "state": state(j)} for j in jobs if j["name"].startswith("repair (")]
    last = next((j for j in jobs if j["name"] == "check"), None)  # it comes after all the others, and is skipped when one before it fails
    stage = "wait" if not any(j["status"] != "queued" for j in jobs if j["name"] == "read") else "read" if not made else "repair" if any(i["state"] in ("queued", "running") for i in made) else "check"
    return {"id": run["id"], "url": run["html_url"], "started": facts.when(run["run_started_at"]), "running": not (last and last["status"] == "completed") and run["status"] != "completed", "stage": stage, "images": made}

def tell_round():
    """GitHub answers anybody sixty times an hour. While a round runs only its jobs are asked for, and between two rounds only whether there is a new one."""
    path, was = f"repos/{REPO}/actions", ROUND.get("told")
    if was and was["running"]:
        run = {**ROUND["run"], "status": "in_progress"}  # it ends when its last job does
    else:
        run = next((r for r in check.github(f"{path}/workflows/updates.yml/runs?per_page=10")["workflow_runs"] if r["event"] != "pull_request"), None)
        if not run or was and was["id"] == run["id"]:
            return
    now = told_round(run, check.github(f"{path}/runs/{run['id']}/jobs?per_page=100")["jobs"])
    ROUND.update(run=run, told=now)
    learn("round", now)
    if was and was["running"] and not now["running"]:  # what came out appears right away
        repairs.prepare()
        tell_ways()

facts.EVERY.append((120, tell_round))

# The first repair needs a key that only the owner can make. When one works, this file says so.
PRESSED = Path("/var/lib/homelab-agent/repairs")
KEY = [{"text": "Only this first time: make a key that can start workflows in your repositories, and nothing else. GitHub opens with it filled in. Choose All repositories, then Generate token, and copy it",
        "url": "https://github.com/settings/personal-access-tokens/new?" + urllib.parse.urlencode({"name": "homelab-repairs", "description": "Lets Core start the repair of known vulnerabilities in each repository", "target_name": "mateuseap", "expires_in": "none", "actions": "write"})},
       {"text": "Paste it in the homelab repository as a secret with this name. It stays at GitHub, and never comes to the server", "copy": "REBUILD_TOKEN", "url": f"https://github.com/{REPO}/settings/secrets/actions/new"}]

@ask("fix", "Fix known vulnerabilities", "Repairs your apps in their own repositories, and moves the others to the version without them.", [text("what", "What", r"[a-z0-9-]+(,[a-z0-9-]+){0,40}", "Choose at least one.")])
def fix(job):
    if not job.preview:
        raise Failed("Show it first. The request that comes with it is what is carried out.")
    does = {"build": "repaired and built again", "update": "moves to {to}", "promote": "receives what already runs in staging"}
    chosen, found = set(job.params["what"].split(",")), {}
    for i in ways():
        if i["critical"] + i["high"] and i["way"]["how"] in does and i["way"]["id"] in chosen:
            found.setdefault(i["way"]["id"], []).append(i)
    if lost := chosen - set(found):
        raise Failed(f"There is nothing to fix in {', '.join(sorted(lost))} now. Look at the page again.")
    first = {k: group[0]["way"] for k, group in found.items()}
    by = lambda how: sorted(k for k, way in first.items() if way["how"] == how)
    build, promote, name = by("build"), by("promote"), lambda k: found[k][0]["way"].get("name", k)
    said = {"title": "fix the known vulnerabilities of " + ", ".join(name(k) for k in sorted(found)), "steps": KEY if build and not PRESSED.exists() else [], "up": [], "down": [],
            "images": sorted({fixes.bare(i["image"]) for group in found.values() for i in group}),
            "notes": (["Each app is repaired in its own repository: its packages move to the versions that have the fix, inside what it accepts, and its own tests run. If they fail, that app stays as it is."] if build else [])
                     + (["What only a new major version fixes needs a change in the code. It stays, and the page says so."] if build else [])
                     + ([f"Look at {', '.join(fixes.PINNED[k]['after'] for k in promote)} before you say yes: the same image goes to whoever uses the app."] if promote else [])
                     + (["If an address stops answering, the image of before comes back by itself."] if promote or set(build) & set(fixes.PINNED) else [])}
    if promote:
        fresh_backup()
    out = write("fix", {"build": build, "versions": {k: first[k]["to"] for k in by("update")}, "promote": promote}, said, ready=True)
    out["items"] = [{"name": name(k), "detail": f"{repairs.count(*repairs.sums(group))} now, {does[first[k]['how']].format(**first[k])}"} for k, group in sorted(found.items(), key=lambda x: -sum(i["critical"] * 1000 + i["high"] for i in x[1]))]
    return {"summary": out["title"], "result": out}

def fresh_backup():
    """A new image does not touch the data. Even so, production only moves with a backup of today."""
    for cron in tasks.backup_jobs():
        last = cron["status"].get("lastSuccessfulTime")
        if not last or time.time() - facts.when(last) > 26 * 3600:
            raise Failed(f"The backup of {cron['metadata']['namespace']} is not from today. Run the backup first, and ask again.")

def started(apps):
    """Whether the new version of each app is up. The old one keeps answering until it is, so from outside nobody notices one that does not start."""
    for app in apps:
        for d in kubectl("get", "deployments", "-n", app)["items"]:
            try:
                sh("k3s", "kubectl", "-n", app, "rollout", "status", f"deployment/{d['metadata']['name']}", "--timeout=240s", timeout=260)
            except (Failed, subprocess.TimeoutExpired):
                raise Failed(f"The new image of {app} did not start, and the one of before keeps answering. Revert its pull request to go back.") from None

def repaired(job, request, said, commit=None):
    """Puts the new images to work, and reads them again. The numbers of before and after are the proof."""
    names = set(said["images"])
    if request.get("build"):
        PRESSED.touch()
    for a in releases():
        if a["waiting"] and a["image"] in names:
            job.say(f"Starting the new {a['image'].split('/')[-1]}")
            restart(a)
            sh("k3s", "kubectl", "-n", a["namespace"], "rollout", "status", f"deployment/{a['name']}", "--timeout=240s", timeout=260)
    pinned = sorted({*request.get("build", []), *request.get("promote", [])} & set(fixes.PINNED))
    if pinned and commit:
        applied(job, commit)
        started(pinned)
    until = time.monotonic() + 300
    while unready() and time.monotonic() < until:
        time.sleep(10)
    label = lambda image: name.split("/")[-1] if (name := fixes.bare(image)) in names else None
    # Staging and production share the names of their images, and only one of them was repaired.
    rows, then, now = repairs.proof(job, label, lambda i: next((a for a in fixes.PINNED if a in i["apps"] and a in pinned), None) if "/originlabsbr/" in i["image"] and set(i["apps"]) & set(fixes.PINNED) else label(i["image"]))
    job.seen = [r for r in job.seen if r["state"] != "ok"] + rows
    return {"summary": f"{many(then, 'known vulnerability', 'known vulnerabilities')} before, {now} now"}

# Following a request until it is true.

def status_of(id):
    if not STATUS.exists():
        sh("git", "init", "-q", "--bare", str(STATUS))
    git = ("git", "-C", str(STATUS))
    sh(*git, "fetch", "-q", "--depth=1", f"https://github.com/{REPO}", "requests-status")
    found = subprocess.run([*git, "show", f"FETCH_HEAD:requests/{id}.json"], capture_output=True, text=True)
    return json.loads(found.stdout) if found.returncode == 0 else None

def nudge(*apps):
    """ArgoCD looks every three minutes. This makes it look now."""
    for app in ("root", *apps):
        sh("k3s", "kubectl", "-n", "argocd", "annotate", "application", app, "argocd.argoproj.io/refresh=normal", "--overwrite", ok=(0, 1))
    sh("k3s", "kubectl", "-n", "argocd", "annotate", "applicationset", "apps", "argocd.argoproj.io/application-set-refresh=true", "--overwrite", ok=(0, 1))

def meaning(r, said):
    """One or two sentences for whoever looks at the page and did not follow the conversation."""
    kind, at, stopped = r["kind"], said.get("host"), bool(said.get("down")) and not said.get("up")
    return {
        "domain-add": lambda: f"{r['app']} starts to open at {at} too, with a certificate of its own. {'Only who you let in can open it.' if r['access'] == 'google' else 'Anyone can open it.'}",
        "domain-rename": lambda: f"{r['app']} leaves {r['host']} and opens at {r['to']}. {'The old address sends people to the new one.' if r['redirect'] else 'The old address stops answering.'}",
        "domain-settings": lambda: f"Changes who may open {r['host']} and whether search engines may list it. {r['app']} itself does not change.",
        "domain-remove": lambda: f"{r['host']} stops opening {r['app']}. The app keeps running, and nothing it holds is deleted.",
        "app-create": lambda: f"A new project, {r['title']}: its server side, its certificate and its page in Grafana. It opens at {at}.",
        "app-settings": lambda: f"{r['name']} stops answering{f' at {at}' if at else ''}. Everything it holds stays on the server, and it can be turned on again." if stopped else f"{r['name']} gets new settings{f', and keeps opening at {at}' if at else ''}. What it holds does not change.",
        "app-remove": lambda: f"{r['name']} leaves the server for good, with its settings and its data. A last copy of its database is kept for 90 days, and its code stays on GitHub.",
        "update": lambda: "Newer versions of what runs here. Each one was tested against the settings of this homelab first.",
        "fix": lambda: "Takes out the known vulnerabilities: your apps are repaired and tested in their own repositories, and the others move to the version without them.",
        "update-policy": lambda: "Changes which new versions may be installed without asking you.",
    }.get(kind, lambda: said["title"][0].upper() + said["title"][1:] + ".")()

DONE = {"check": .1, "build": .15, "test": .2, "merge": .45, "release": .55, "watch": .65}

@task("request", "A change you asked for", "Follows a change from your click on GitHub until it is live.", fields=[text("id", "Request", r"[a-f0-9]{10}", "This is not a request.")], preview=False, lane="change", group="Ask")
def follow(job):
    file = KEPT / f"{job.params['id']}.json"
    if not file.exists():
        raise Failed("This request is too old. Show the change again.")
    kept = json.loads(file.read_text())
    request, said, start, told, nudged = kept["request"], kept["said"], time.monotonic(), 0, False
    built = {}
    app = request.get("app") or request.get("name")
    result = {"title": said["title"], "about": meaning(request, said), "request": request["id"], "host": said.get("host"), "versions": request.get("versions") or {}}
    if request["kind"] == "fix":  # its steps are not the ones of the others
        result |= {"repairs": bool(request["build"]), "releases": bool(request["versions"])}
    job.flush(True, result=result)  # so the page says which change this is from the start
    job.say("Waiting for you to send it on GitHub")
    while True:
        job.check()
        try:
            status = status_of(request["id"])
        except (Failed, subprocess.TimeoutExpired):
            status = None  # GitHub did not answer this time
        if status:
            for step in status["steps"][told:]:
                job.say(step["name"])
                job.progress(DONE.get(step["id"], .5))
            told = len(status["steps"])
            for repo, good in status.get("built", {}).items():
                if repo not in built:
                    job.say(f"{repo}: {'repaired, with its tests' if good else 'could not be repaired, so it stays as it is'}", "info" if good else "warn")
            built = status.get("built", {})
            if status.get("released") and not nudged:
                nudge(*([app] if app else ["--all"] if request["kind"] in ("fix", "update") else []))
                nudged = True
                job.say("ArgoCD was told, and is applying it")
            if status["state"] != "working":
                break
        elif time.monotonic() - start > 30 * 60:
            raise Failed("Nobody sent the request in 30 minutes. Nothing was changed.")
        if time.monotonic() - start > 80 * 60:
            raise Failed("GitHub took too long. Look at the log there.")
        time.sleep(8)
    result |= {"pulls": status["pulls"], "log": status["log"]}
    if status["state"] not in ("done", "late"):
        raise Failed(status["summary"])
    return {**verify(job, request, said, status.get("released")), "result": {**result, "items": job.seen}}

def settle(host, good, minutes=6):
    """Looks at an address until it is as it should be, or the time is over."""
    until = time.monotonic() + minutes * 60
    while not good(found := facts.probe(host)) and time.monotonic() < until:
        time.sleep(10)
    return found

def applied(job, commit, minutes=8):
    """Waits until ArgoCD has put this commit to work in every app."""
    until = time.monotonic() + minutes * 60
    while time.monotonic() < until:
        apps = [a for a in kubectl("get", "applications.argoproj.io", "-n", "argocd")["items"] if REPO in json.dumps(a["spec"])]
        states = [(a["status"].get("sync", {}), a["status"].get("health", {}).get("status")) for a in apps]
        if all(s.get("status") == "Synced" and commit in [s.get("revision"), *(s.get("revisions") or [])] and health in ("Healthy", "Suspended", None) for s, health in states):
            return
        time.sleep(10)
    job.say("ArgoCD is still applying it. Going on with what is there", "warn")

def verify(job, request, said, commit=None):
    """What a stranger meets now, which is the only thing that counts."""
    job.seen = []
    job.progress(.7)
    if commit and request.get("versions"):
        applied(job, commit)
        listed = repairs.listing()  # the new versions were born repaired. One that does not start goes back to the image of its project
        job.seen = repairs.move(job, {i: e["given"] for i, e in images.last_book().items() if e["id"] in request["versions"] and e["given"] and listed.get(images.key(i)) == e["given"]})
    job.progress(.85)
    if request.get("kind") == "fix":
        return repaired(job, request, said, commit)
    for host in said.get("up", []):
        gated = request.get("access") == "google"
        found = settle(host, lambda p: p["secure"] and p["status"] not in (None, 404) and p["status"] < 500 and not (gated and p["status"] == 200))
        if not found["secure"] or found["status"] is None or found["status"] >= 500 or found["status"] == 404:
            raise Failed(f"{host} was released and does not open yet. {found['why'] or 'It answers ' + str(found['status'])}")
        if gated and found["status"] == 200:
            raise Failed(f"{host} opens without signing in. Look at it now.")
        job.seen.append({"name": host, "detail": "asks to sign in with Google" if gated else "opens, with its certificate", "state": "ok"})
        job.say(f"{host} {job.seen[-1]['detail']}")
    for host in said.get("down", []):
        job.say(f"Looking at {host} from outside")
        gone = lambda p: p["status"] in (None, 404, 503)  # Traefik answers 503 for an app that is off, and 404 for an address it does not know
        good = gone(settle(host, gone, 3))
        job.seen.append({"name": host, "detail": "no longer answers" if good else "still answers", "state": "ok" if good else "warn"})
        job.say(f"{host} {job.seen[-1]['detail']}", "info" if good else "warn")
    if said.get("destroys"):
        destroy(job, said["destroys"])
    learn("addresses", facts.addresses())
    return {"summary": said["title"][0].upper() + said["title"][1:]}

def destroy(job, name):
    """The app already left git. Takes what is left of it off the server, after a last copy of its database."""
    sh("git", "-C", str(ROOT), "fetch", "-q", "--depth=50", "origin", "main")
    if subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"FETCH_HEAD:apps/{name}/app.yaml"], capture_output=True).returncode == 0:
        raise Failed(f"{name} is still in the repository, so I did not touch it.")
    found = json.loads(sh("k3s", "kubectl", "get", "namespace", name, "--ignore-not-found", "-o", "json") or "{}")
    if not found:
        return
    if found["metadata"].get("labels", {}).get("homelab.mateuseap.com/made-by") != "core":
        raise Failed(f"{name} was not created from Core, so I did not touch it.")
    for ns, box in databases():
        if ns == name:
            box["replicas"] or sh("k3s", "kubectl", "-n", name, "scale", "statefulset", box["name"], "--replicas=1")
            sh("k3s", "kubectl", "-n", name, "rollout", "status", f"statefulset/{box['name']}", "--timeout=120s")
            job.say(f"Last copy of the database: {dump(name, box['name'], 'removed')}")
    sh("k3s", "kubectl", "-n", "argocd", "delete", "application", name, "--ignore-not-found", "--timeout=60s")
    sh("k3s", "kubectl", "delete", "namespace", name, "--timeout=180s", timeout=240)
    job.say(f"{name} left the server")

# The databases of the projects. The others have a backup of their own.

def databases():
    return [(s["metadata"]["namespace"], {"name": s["metadata"]["name"], "replicas": s["spec"]["replicas"]}) for s in kubectl("get", "statefulsets", "-A", "-l", "homelab.mateuseap.com/backup=postgres")["items"]]

def dump(namespace, name, folder=None):
    got = subprocess.run(["k3s", "kubectl", "-n", namespace, "exec", f"{name}-0", "--", "pg_dump", "-U", "app", "--clean", "--if-exists", "app"], capture_output=True, timeout=600)
    if got.returncode or b"PostgreSQL database dump complete" not in got.stdout[-400:]:
        raise Failed(f"The database of {namespace} was not saved: {got.stderr.decode()[-300:]}")
    stamp, small = time.strftime("%Y-%m-%d-%H%M%S"), gzip.compress(got.stdout)
    key = f"removed/{namespace}-{stamp}.sql.gz" if folder else f"{namespace}/{stamp}.sql.gz"
    r2.put(key, small)
    return f"{key}, {size(len(small))}"

def copies():
    """The apps that keep everything in one SQLite file, and leave a clean copy of it, copy.db, for whoever comes to take it."""
    where = {v["metadata"]["name"]: next(iter((v["spec"].get(kind) or {}).get("path") for kind in ("local", "hostPath") if v["spec"].get(kind)), "") for v in kubectl("get", "persistentvolumes")["items"]}
    return [(c["metadata"]["namespace"], Path(where[name]) / "copy.db") for c in kubectl("get", "persistentvolumeclaims", "-A", "-l", "homelab.mateuseap.com/backup=sqlite")["items"] if where.get(name := c["spec"].get("volumeName", ""))]

def take(namespace, path):
    """Sends that copy away, after opening it: a file that does not open is not a backup."""
    if not path.exists() or time.time() - path.stat().st_mtime > 2 * 86400:
        raise Failed(f"{namespace} left no copy of its database in the last two days")
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)) as db:
            said = db.execute("pragma quick_check").fetchone()[0]
    except sqlite3.Error as e:
        said = str(e)
    if said != "ok":
        raise Failed(f"The copy of the database of {namespace} is broken: {said[:200]}")
    key, small = f"{namespace}/{time.strftime('%Y-%m-%d-%H%M%S')}.db.gz", gzip.compress(path.read_bytes())
    r2.put(key, small)
    return f"{key}, {size(len(small))}"

@task("projects", "Back up the databases of your projects", "One file per database, for Sotto and the projects created from Core. The older apps have a backup of their own at midnight.",
      group="Protect", schedule={"every": "day", "at": "00:30"}, preview=False, touches="One new file per database in Cloudflare R2. The ones older than 14 days leave", spares="The databases, which are only read. The newest three files always stay")
def save_projects(job):
    found, lost = [(ns, lambda ns=ns, box=box: dump(ns, box["name"])) for ns, box in databases() if box["replicas"]] + [(ns, lambda ns=ns, path=path: take(ns, path)) for ns, path in copies()], []
    for ns, save in found:
        job.check()
        try:
            job.say(f"{ns}: {save()}")
        except Failed as e:  # the others still have their turn, and what is old stays
            job.say(str(e), "warn")
            lost.append(ns)
            continue
        limit = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 14 * 86400))
        for old in r2.names(ns)[:-3]:
            if old.split("/")[1] < limit:
                r2.delete(old)
    limit = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 90 * 86400))
    for old in r2.names("removed"):
        if (m := re.search(r"-(\d{4}-\d\d-\d\d)-\d{6}\.sql\.gz$", old)) and m[1] < limit:
            r2.delete(old)
    if lost:
        raise Failed(f"Not saved: {', '.join(lost)}. The files of before are still there.")
    return {"summary": f"{many(len(found), 'database')} saved" if found else "No project has a database yet"}

# New images of our own apps.

def names_of(digests, images):
    """Every digest that means the same content on this server. The registry can give one image two of them, and Kubernetes tells only the first."""
    return digests | {d for i in images for all in [{n.rsplit("@", 1)[-1] for n in i.get("repoDigests") or []}] if all & digests for d in all}

def releases():
    """Our own images, what runs and what the registry has. The ones that ask for it are restarted alone."""
    here = json.loads(sh("k3s", "crictl", "images", "-o", "json"))["images"]
    pods = kubectl("get", "pods", "-A")["items"]
    ours = [(d, c) for d in kubectl("get", "deployments", "-A")["items"] for c in d["spec"]["template"]["spec"]["containers"] if re.fullmatch(r"ghcr\.io/(mateuseap|originlabsbr)/[a-z0-9-]+:latest", c["image"]) and d["spec"]["replicas"]]
    def one(found):
        d, c = found
        image, ns, name = c["image"].removesuffix(":latest"), d["metadata"]["namespace"], d["metadata"]["name"]
        running = {s["imageID"].rsplit("@", 1)[-1] for p in pods if p["metadata"]["namespace"] == ns and p["metadata"]["name"].startswith(name + "-") for s in p["status"].get("containerStatuses", []) if s["name"] == c["name"] and s["ready"]}
        running = names_of(running, here)
        try:
            there = newest(image) or newest(image, private=True)
        except OSError:
            there = None
        return {"namespace": ns, "name": name, "image": image, "waiting": bool(there and running and there not in running), "follow": d["metadata"].get("labels", {}).get("homelab.mateuseap.com/follow") == "true",
                "digest": there, "since": max((p["status"].get("startTime") or "" for p in pods if p["metadata"]["namespace"] == ns and p["metadata"]["name"].startswith(name + "-")), default=None)}
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, ours))

def follow_images():
    found = releases()
    learn("releases", {"apps": found})
    for a in found:
        if a["waiting"] and a["follow"]:
            restart(a)

def restart(a):
    sh("k3s", "kubectl", "-n", a["namespace"], "rollout", "restart", f"deployment/{a['name']}")

facts.EVERY.append((300, follow_images))

def belongs(host):
    """The app of an address, as the changes call it, and why it cannot be changed from here when that is so."""
    tree = Tree(ROOT)
    app = domains.owner(tree, host)
    try:
        domains.editable(tree, app or "")
    except No as e:
        return {"app": app, "fixed": str(e)}
    return {"app": app, "fixed": None}

def tell_projects():
    """The projects created from Core, as they are declared."""
    tree = Tree(ROOT)
    mine = [chart_app(tree, path.split("/")[1]) for path in tree.files("apps/*/app.yaml")]
    learn("projects", {"projects": [{"running": True, "database": False, "landing": False, **{k: p[k] for k in ("name", "title", "about", "stack", "size", "running", "database", "landing", "hosts") if k in p}} for p in mine]})

facts.EVERY.append((300, tell_projects))

@task("rollout", "Put the newest image to work", "The apps in this homelab that are ours follow the image called latest. This starts the newest one and waits until it answers.",
      fields=[text("app", "App", NAME, "This is not the name of an app.")], group="Update", touches="The app, which starts again with the new image", spares="Its data and settings. The old copy keeps answering until the new one is ready")
def rollout(job):
    mine = [a for a in releases() if a["namespace"] == job.params["app"]]
    if not mine:
        raise Failed("This app does not follow an image of ours.")
    waiting = [a for a in mine if a["waiting"]]
    if job.preview or not waiting:
        return {"summary": f"{many(len(waiting), 'new image')} waiting" if waiting else "It already runs the newest image", "result": {"items": [{"name": a["name"], "detail": "a newer image is waiting" if a["waiting"] else "already the newest"} for a in mine], "notes": []}}
    before = unready()
    for a in waiting:
        job.say(f"Starting the new {a['name']}")
        restart(a)
        sh("k3s", "kubectl", "-n", a["namespace"], "rollout", "status", f"deployment/{a['name']}", "--timeout=240s", timeout=260)
    if lost := unready() - before:
        raise Failed(f"{', '.join(sorted(lost))} did not come back.")
    learn("releases", {"apps": (after := releases())})
    if still := [a["name"] for a in after if a["namespace"] == job.params["app"] and a["waiting"]]:
        raise Failed(f"{' and '.join(still)} started, and still not with the newest image.")
    return {"summary": f"{job.params['app']} runs the newest image"}
