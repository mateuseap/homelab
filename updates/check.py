"""Finds newer versions of the apps pinned in this repository and opens one pull request for each.

    python3 updates/check.py                look and write updates.json
    python3 updates/check.py --propose      also open or refresh the pull requests, and publish the report (GitHub Actions)
    python3 updates/check.py --now radarr   do not let this one rest first

A pull request changes the version and nothing else. Merging it to develop releases it (release.py).
Core reads updates.json, from the branch `updates-status`, for its Updates page.
"""
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "mateuseap/homelab"
STATUS = "updates-status"
REST = timedelta(days=3)  # bad releases are usually found, and pulled, in the first days
DOTS = r"\d+(\.\d+)+"

# id: name, the ids in Core's catalog, where it comes from, which tags are releases, release notes.
IMAGES = {
    "jellyfin": ("Jellyfin", ["jellyfin"], "docker.io/jellyfin/jellyfin", r"\d+\.\d+(\.\d+)?", "https://github.com/jellyfin/jellyfin/releases/tag/v{v}"),
    "seerr": ("Seerr", ["seerr"], "ghcr.io/seerr-team/seerr", "v" + DOTS, "https://github.com/seerr-team/seerr/releases/tag/v{v}"),
    "radarr": ("Radarr", ["radarr"], "ghcr.io/home-operations/radarr", DOTS, "https://github.com/Radarr/Radarr/releases/tag/v{v}"),
    "sonarr": ("Sonarr", ["sonarr"], "ghcr.io/home-operations/sonarr", DOTS, "https://github.com/Sonarr/Sonarr/releases/tag/v{v}"),
    "prowlarr": ("Prowlarr", ["prowlarr"], "ghcr.io/home-operations/prowlarr", DOTS, "https://github.com/Prowlarr/Prowlarr/releases/tag/v{v}"),
    "bazarr": ("Bazarr", ["bazarr"], "ghcr.io/home-operations/bazarr", DOTS, "https://github.com/morpheus65535/bazarr/releases/tag/v{v}"),
    "qbittorrent": ("qBittorrent", [], "lscr.io/linuxserver/qbittorrent", DOTS + r"_v[\d.]+-ls\d+", "https://github.com/linuxserver/docker-qbittorrent/releases/tag/{v}"),
    "oauth2-proxy": ("oauth2-proxy", ["sso"], "quay.io/oauth2-proxy/oauth2-proxy", "v" + DOTS, "https://github.com/oauth2-proxy/oauth2-proxy/releases/tag/v{v}"),
    "livekit": ("LiveKit", ["pixelhub"], "docker.io/livekit/livekit-server", r"v\d+\.\d+\.\d+", "https://github.com/livekit/livekit/releases/tag/v{v}"),
    # Not only the even ones, the stable line: the fixes arrive in the other one first.
    "nginx": ("nginx", ["compilers", "bichos", "rabisco", "testemunha"], "docker.io/nginxinc/nginx-unprivileged", r"1\.\d+\.\d+-alpine-slim", "https://nginx.org/en/CHANGES"),
    "trivy": ("Trivy", [], "ghcr.io/aquasecurity/trivy", r"\d+\.\d+\.\d+", "https://github.com/aquasecurity/trivy/releases/tag/v{v}"),
    "curl": ("curl", ["compilers", "bichos", "rabisco", "testemunha"], "docker.io/curlimages/curl", DOTS, "https://curl.se/changes.html"),
    "python": ("Python", ["sso"], "docker.io/library/python", r"3\.13\.\d+-alpine", "https://docs.python.org/3.13/whatsnew/changelog.html"),
    # Only inside the major version: the next one needs a dump and a restore.
    "postgres": ("PostgreSQL", ["postgres", "backups"], "docker.io/library/postgres", r"16\.\d+-alpine", "https://www.postgresql.org/docs/16/release.html"),
    "redis": ("Redis", ["chesskernel"], "docker.io/library/redis", r"7\.\d+\.\d+-alpine", "https://github.com/redis/redis/releases/tag/{v}"),
}
CHARTS = {
    "monitoring": ("Grafana and Prometheus", ["grafana", "prometheus"], "https://prometheus-community.github.io/helm-charts", "kube-prometheus-stack", "https://github.com/prometheus-community/helm-charts/releases/tag/kube-prometheus-stack-{v}"),
    "loki": ("Loki", ["loki"], "https://grafana-community.github.io/helm-charts", "loki", "https://github.com/grafana-community/helm-charts/releases/tag/loki-{v}"),
    "alloy": ("Alloy", ["alloy"], "https://grafana.github.io/helm-charts", "alloy", "https://github.com/grafana/alloy/releases"),
    "cert-manager": ("cert-manager", ["cert-manager"], "https://charts.jetstack.io", "cert-manager", "https://github.com/cert-manager/cert-manager/releases/tag/v{v}"),
    "sealed-secrets": ("Sealed Secrets", ["sealed-secrets"], "https://bitnami.github.io/sealed-secrets", "sealed-secrets", "https://github.com/bitnami/sealed-secrets/releases"),
}
# A one-line change is not enough for these. Core shows the version and leads to the procedure.
BY_HAND = {
    "9router": ("9Router", ["9router"], "Rewrites its database when it starts, so it is tried on a copy first.", "https://github.com/decolua/9router/releases"),
    "argocd": ("ArgoCD", ["argocd"], "It is what applies the other updates, so it cannot undo its own.", "https://github.com/argoproj/argo-cd/releases/tag/v{v}"),
    "k3s": ("k3s", ["k3s", "traefik", "coredns"], "Restarts the whole server, and brings Traefik and CoreDNS along.", "https://github.com/k3s-io/k3s/releases/tag/v{v}"),
}


def ask(url, headers=None, method="GET"):
    """An HTTP request, with the anonymous token that registries ask for."""
    headers = {"User-Agent": "homelab-updates", **(headers or {})}
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers, method=method), timeout=60)
    except urllib.error.HTTPError as e:
        if e.code != 401 or "Authorization" in headers or "www-authenticate" not in e.headers:
            raise
        way = dict(re.findall(r'(\w+)="([^"]*)"', e.headers["www-authenticate"]))
        token = json.load(urllib.request.urlopen(f"{way['realm']}?service={way.get('service', '')}&scope={way['scope']}", timeout=60))
        return ask(url, {**headers, "Authorization": "Bearer " + (token.get("token") or token["access_token"])}, method)


def registry(image):
    host, path = image.split("/", 1)
    return f"https://{ {'docker.io': 'registry-1.docker.io', 'lscr.io': 'ghcr.io'}.get(host, host) }/v2/{path}"


def tags(image):
    base, found = registry(image), []
    url = f"{base}/tags/list?n=1000"
    while url:
        res = ask(url)
        found += json.load(res)["tags"]
        more = re.search(r"<([^>]+)>", res.headers.get("Link") or "")
        url = more and urllib.request.urljoin(url, more[1])
    return found


def digest(image, tag):
    kinds = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"
    return ask(f"{registry(image)}/manifests/{tag}", {"Accept": kinds}, "HEAD").headers["docker-content-digest"]


def github(path):
    token = os.environ.get("GH_TOKEN")
    return json.load(ask(f"https://api.github.com/{path}", {"Authorization": f"Bearer {token}"} if token else {}))


def order(version):
    """v1.10.2-alpine comes after v1.9."""
    return [int(n) for n in re.findall(r"\d+", version)]


def plain(tag):
    """The version a person reads: 7.1.1.11035, 16.16, 5.3.1."""
    return re.match(r"v?(\d+(?:\.\d+)*)", tag)[1]


def pin_of(image):
    """Finds the image as it is written here, with or without docker.io in front."""
    name = image.removeprefix("docker.io/").removeprefix("library/")
    front = r"(?:docker\.io/)?(?:library/)?" if image.startswith("docker.io/") else ""
    return re.compile(rf"(?m)((?:image: |^[A-Z0-9_]+=){front}{re.escape(name)}):([\w.-]+)(?:@sha256:[0-9a-f]{{64}})?")


def chart_pin(chart):
    return re.compile(rf"(chart: {re.escape(chart)}\n\s+targetRevision: )(v?[\d.]+)")


def files(kind):
    if kind == "chart":
        return sorted((ROOT / "argocd").glob("*.yaml"))
    return [f for top in ("apps", "platform", "agent", "charts") for f in sorted((ROOT / top).rglob("*")) if f.suffix in (".yaml", ".env") and f.is_file()]


def pinned(pattern, where):
    found = {m[2] for f in where for m in pattern.finditer(f.read_text())}
    if len(found) != 1:
        raise RuntimeError(f"expected one version in the repository, found {sorted(found) or 'none'}")
    return found.pop()


def replace(pattern, where, new):
    for f in where:
        text = f.read_text()
        changed = pattern.sub(new, text)
        if changed != text:
            f.write_text(changed)


def published(notes, version):
    """When the project released it. None if it is not a GitHub release."""
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/releases/tag/(.+)", notes)
    try:
        return m and github(f"repos/{m[1]}/releases/tags/{m[2].format(v=version)}")["published_at"]
    except urllib.error.HTTPError:
        return None


def look_image(name, services, image, release, notes):
    pattern, here = pin_of(image), files("image")
    now = pinned(pattern, here)
    newest = max((t for t in tags(image) if re.fullmatch(release, t)), key=order)
    if order(plain(newest)) <= order(plain(now)):  # the same version built again is not news
        newest = now
    change = lambda: replace(pattern, here, rf"\g<1>:{newest}@{digest(image, newest)}")
    return now, newest, published(notes, plain(newest) if "{v}" in notes and "linuxserver" not in notes else newest), change


def built_again(key):
    """The change that brings the same version, built again by its project. None if this is still the last build."""
    image, here = IMAGES[key][2], files("image")
    pattern = pin_of(image)
    now = pinned(pattern, here)
    newest = digest(image, now)
    if all(newest in m[0] for f in here for m in pattern.finditer(f.read_text())):
        return None
    return lambda: replace(pattern, here, rf"\g<1>:{now}@{newest}")

def look_chart(name, services, repo, chart, notes):
    pattern, here = chart_pin(chart), files("chart")
    now = pinned(pattern, here)
    index = ask(f"{repo}/index.yaml").read().decode()
    entries = re.search(rf"(?ms)^  {re.escape(chart)}:\n(.*?)(?=^  \w|^\w|\Z)", index)[1]
    found = [(re.search(r"^    version: [\"']?([\w.+-]+)", e, re.M)[1], re.search(r"^    created: [\"']?([^\"'\n]+)", e, re.M)[1]) for e in re.split(r"(?m)^  - ", entries)[1:] if re.search(r"^    version:", e, re.M)]
    newest, created = max(((v, c) for v, c in found if re.fullmatch(r"v?[\d.]+", v)), key=lambda x: order(x[0]))
    return now, newest, created, lambda: replace(pattern, here, rf"\g<1>{newest}")


def look_by_hand(key):
    if key == "9router":
        text = (ROOT / "apps/9router/deployment.yaml").read_text()
        newest = max((t for t in tags("docker.io/decolua/9router") if re.fullmatch(DOTS, t)), key=order)
        return re.search(r"decolua/9router@sha256:[0-9a-f]{64} # (\S+)", text)[1], newest
    if key == "k3s":
        channels = json.load(ask("https://update.k3s.io/v1-release/channels"))["data"]
        return None, next(c["latest"] for c in channels if c["name"] == "stable")
    return re.search(r"^ARGOCD_VERSION=.*?(v[\d.]+)", (ROOT / "bootstrap/install.sh").read_text(), re.M)[1], github("repos/argoproj/argo-cd/releases/latest")["tag_name"]


def look(key, before, hurry):
    """One line of the report. The second value changes the files to the new version."""
    known = IMAGES.get(key) or CHARTS.get(key)
    try:
        if not known:
            name, services, why, notes = BY_HAND[key]
            now, newest = look_by_hand(key)
            version = newest.removeprefix("v")
            return dict(id=key, name=name, services=services, pinned=now and now.removeprefix("v"), newest=version, notes=notes.format(v=version), state="hand", why=why), None
        name, services, *_, notes = known
        now, newest, released, change = (look_image if key in IMAGES else look_chart)(*known)
        rebuilt = key in IMAGES and order(newest) <= order(now) and built_again(key) is not None
    except Exception as e:  # one registry down must not hide the others
        old = before.get(key, {})
        return {**old, "id": key, "name": (known or BY_HAND[key])[0], "services": (known or BY_HAND[key])[1], "state": "unknown", "why": f"{type(e).__name__}: {e}"[:200]}, None
    version, today = plain(newest) if "-ls" not in newest else newest, datetime.now(timezone.utc)
    item = dict(id=key, name=name, services=services, pinned=plain(now), newest=plain(newest), notes=notes.format(v=version), state="current")
    if order(newest) <= order(now):
        return {**item, "rebuilt": True} if rebuilt else item, None
    seen = before.get(key, {}).get("seen") if before.get(key, {}).get("newest") == item["newest"] else None
    item["seen"] = seen or today.isoformat(timespec="seconds")
    item["released"] = datetime.fromisoformat((released or item["seen"]).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="seconds")
    until = datetime.fromisoformat(item["released"]) + REST
    if today < until and key != hurry:
        return {**item, "state": "resting", "until": until.isoformat(timespec="seconds")}, None
    return {**item, "state": "ready"}, change


def run(*args, ok=True, env=None):
    res = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=env)
    if ok and res.returncode:
        raise RuntimeError(f"{' '.join(args[:3])}: {(res.stderr or res.stdout)[-800:]}")
    return res


def propose(item, change):
    """Leaves one open pull request with the change, if the checks pass with it."""
    key, branch, title = item["id"], f"update/{item['id']}", f"chore: update {item['name']} to {item['newest']}"
    mine = json.loads(run("gh", "pr", "list", "--head", branch, "--state", "all", "--limit", "20", "--json", "number,title,state").stdout)
    same = next((p for p in mine if p["title"] == title), None)
    if same:  # closing it is how one says no; merged and still offered means that release.py undid it
        return {**item, "pr": same["number"], "state": {"CLOSED": "skipped", "MERGED": "undone"}.get(same["state"], "ready")}
    run("git", "switch", "-qC", branch, "origin/develop")
    try:
        change()
        checks = run("bash", "tests/all.sh", ok=False)
        if checks.returncode:
            return {**item, "state": "failed", "why": "Our settings do not fit the new version: " + (checks.stderr or checks.stdout).strip()[-300:]}
        run("git", "commit", "-qam", title)
        run("git", "push", "-qf", "origin", branch)
    finally:
        run("git", "checkout", "-q", "--", ".")
        run("git", "switch", "-q", "--detach", "origin/develop")
    how = ("- The server copies the app's settings, starts the new version and tests it, sign-in page included. If a test fails, version and settings go back by themselves."
           if "images.env" in run("git", "diff", "--name-only", f"origin/develop...{branch}").stdout else
           "- After the merge, ArgoCD applies it. If a public address stops answering, the update is undone by itself.")
    body = f"#### Changes made\n\n- Update {item['name']} from {item['pinned']} to {item['newest']}, released on {item['released'][:10]} ([what changed]({item['notes']})).\n- Nothing else changes: settings, secrets and our own changes stay as they are, and the manifests still build with them.\n{how}\n- To refuse this version, close the pull request. The next one will be offered.\n"
    number = next((p["number"] for p in mine if p["state"] == "OPEN"), None)
    if number:
        run("gh", "pr", "edit", str(number), "--title", title, "--body", body)
    else:
        url = run("gh", "pr", "create", "--base", "develop", "--head", branch, "--title", title, "--body", body, "--assignee", REPO.split("/")[0]).stdout
        number = int(url.strip().rsplit("/", 1)[1])
    return {**item, "pr": number}


def last_report():
    try:
        return {i["id"]: i for i in json.load(ask(f"https://raw.githubusercontent.com/{REPO}/{STATUS}/updates.json"))["items"]}
    except (urllib.error.HTTPError, ValueError, KeyError):
        return {}


def main():
    hurry = sys.argv[sys.argv.index("--now") + 1] if "--now" in sys.argv else None
    before = last_report()
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lambda k: look(k, before, hurry), [*IMAGES, *CHARTS, *BY_HAND]))
    items = []
    for item, change in found:
        if change and "--propose" in sys.argv:
            try:
                item = propose(item, change)
            except RuntimeError as e:
                item = {**item, "state": "failed", "why": str(e)[-300:]}
        items.append(item)
        print(f"{item['id']:15} {item.get('pinned') or '-':14} {item.get('newest') or '-':14} {item['state']:8} {item.get('why', '')}")
    report = {"checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "repo": REPO, "items": items}
    (ROOT / "updates.json").write_text(json.dumps(report, indent=1) + "\n")
    if "--propose" in sys.argv:  # where Core reads it
        file = f"repos/{REPO}/contents/updates.json"
        sha = run("gh", "api", f"{file}?ref={STATUS}", "--jq", ".sha").stdout.strip()
        run("gh", "api", "-X", "PUT", file, "-f", "message=chore: update the version report", "-f", f"branch={STATUS}", "-f", f"sha={sha}",
            "-f", "content=" + base64.b64encode((ROOT / "updates.json").read_bytes()).decode(), "--silent")


if __name__ == "__main__":
    main()
