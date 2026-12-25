"""Takes the known vulnerabilities out of images of other projects, without waiting for them. See docs/operations/updates.md.

    python3 updates/safe.py read <image>...   what is known about it
    python3 updates/safe.py make <image>...   repairs it, reads it again and tries it, on this machine
    python3 updates/safe.py publish <image>...  the same, and puts it in the registry

The image stays the one of its project. Only what has a known fix is changed, inside it:
packages of the system are updated, Go programs are built again from their own code, and libraries move to the version with the fix.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import check

ROOT = check.ROOT
OURS = "ghcr.io/mateuseap/safe"
GO = "golang:alpine"
BOX = "busybox:musl"  # images without a shell borrow this one while they are built
CACHE = Path(os.environ.get("TRIVY_CACHE", Path.home() / ".cache/homelab-trivy"))

# Programs whose own information is not enough to build them again. `ask` gets the version from the program.
WEB = "https://github.com/{repo}/releases/download/{tag}"
PROGRAMS = {
    "helm": dict(repo="helm/helm", ask="version --template {{.Version}}", make="apk add --no-cache make && make build BINDIR=/out VERSION={tag} && mv /out/helm"),
    "kustomize": dict(repo="kubernetes-sigs/kustomize", dir="kustomize", package=".", ask="version", tag="kustomize/{asked}"),
    "git-lfs": dict(repo="git-lfs/git-lfs", package=".", ask="version", prep="go generate ./commands"),
    "metrics-server": dict(repo="kubernetes-sigs/metrics-server", flags="-X k8s.io/client-go/pkg/version.gitVersion={tag}"),
    "traefik": dict(flags="-s -w -X github.com/traefik/traefik/v3/pkg/version.Version={v}", prep=f"wget -qO- {WEB}/traefik-{{tag}}.src.tar.gz | tar xz ./webui/static"),
    "prometheus": dict(prep=f"wget -qO- {WEB}/prometheus-web-ui-{{v}}.tar.gz | tar xz -C web/ui && bash scripts/compress_assets.sh"),
    "argocd": dict(node="cd ui && npm install -g corepack && corepack enable && pnpm install --frozen-lockfile && NODE_ENV=production NODE_ONLINE_ENV=online NODE_OPTIONS=--max-old-space-size=6144 pnpm build", keep="ui/dist"),
    "livekit-server": dict(repo="livekit/livekit"),
    "dex": dict(cgo="musl"),
    # Their versions have no tag. These are the commits that klipper-helm itself builds.
    "mapkubeapis": dict(repo="helm/helm-mapkubeapis", ref="a8a487a350db0ca85fb4247afb7e220d5f254b6f"),
    "helm-set-status": dict(repo="k3s-io/helm-set-status", ref="aa683c2b38a34bbd7261c5cd59e8d7c02e9d5c6e"),
    "alloy": dict(repo="grafana/alloy", dir="collector", cgo="glibc", node="cd internal/web/ui && npm ci && npm run build", keep="internal/web/ui/dist",
        make="cd /src && make alloy SKIP_UI_BUILD=1 SKIP_CODE_GENERATION=1 RELEASE_BUILD=1 VERSION={tag} GO_TAGS='netgo embedalloyui promtail_journal_enabled' && mv build/alloy"),
}
# What an image carries and never uses here. Taking it out is better than repairing it.
UNUSED = {
    "argoproj/argocd": ["usr/bin/pebble"],
    "dexidp/dex": ["usr/local/bin/gomplate"],  # fills templates of settings, and ArgoCD writes them whole
    "home-operations/bazarr": [f"app/bin/libs/{p}" for p in ("js2py", "Js2Py-*.dist-info", "pyjsparser", "pyjsparser-*.dist-info", "cloudscraper/interpreters/js2py.py")],  # another interpreter is the one in use
    "grafana/grafana": [f"usr/share/grafana/data/plugins-bundled/{p}" for p in "cloudwatch elasticsearch grafana-azure-monitor-datasource grafana-postgresql-datasource grafana-pyroscope-datasource influxdb jaeger mssql mysql opentsdb stackdriver tempo zipkin".split()],
}
# A plugin of Grafana built again has no signature of its project. The values of the chart accept these two by name.
UNSIGNED = "usr/share/grafana/data/plugins-bundled/{}/MANIFEST.txt"
NPM = "usr/local/lib/node_modules/npm", "usr/local/lib/node_modules/corepack", "opt/yarn"
NEEDS_NPM = {"seerr-team/seerr": ("node", "dist/index.js")}  # its command is only `npm start`, and this is what it does

# Images whose system has holes that its distribution leaves open. What matters in them moves to one that closes them.
MOVED = {
    "jellyfin/jellyfin": dict(base="ubuntu:26.04", copy=["/jellyfin"], run="""apt-get update && export DEBIAN_FRONTEND=noninteractive && apt-get upgrade -y && apt-get install -y --no-install-recommends ca-certificates curl \\
 && curl -fsSL https://repo.jellyfin.org/jellyfin_team.gpg.key -o /etc/apt/keyrings/jellyfin.asc \\
 && echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/jellyfin.asc] https://repo.jellyfin.org/ubuntu resolute main" > /etc/apt/sources.list.d/jellyfin.list \\
 && apt-get update && apt-get install -y --no-install-recommends jellyfin-ffmpeg8 openssl locales libicu78 libfontconfig1 libfreetype6 libjemalloc2 libdrm2 fonts-noto-cjk fonts-wqy-zenhei fonts-ipafont-gothic fonts-unfonts-core \\
 && locale-gen en_US.UTF-8 && rm -rf /var/lib/apt/lists/* && mkdir -p /usr/lib/jellyfin /config /cache && chmod 777 /config /cache \\
 && ln -s /usr/lib/x86_64-linux-gnu/libjemalloc.so.2 /usr/lib/jellyfin/ && rm -f /usr/bin/pebble"""),
}

# What nobody in the world fixed yet, and why it can stay until somebody does. Core shows these words.
ACCEPTED = {
    "CVE-2026-85394": "Forges a sign-in in the OIDC of Bazarr, which is off here. It also refuses the kind of token that the attack needs.",
    "CVE-2024-23342": "Measures the time of signatures made with a private key. Bazarr never makes one: the library only arrives with its OIDC, which is off here.",
    "CVE-2026-37236": "Goes around a proxy that decides by the method of the request. The one in front of ArgoCD asks who you are instead, and ArgoCD checks every permission again.",
}

# Repaired ones that are not good enough, in a way that the trial does not see. They are made again.
FAILED = {
    "sha256:fb2b1744f4be1d214dcf0ef854a178057d1c556909f9ec99d0281282ccd82cf9": "metrics-server built with Go 1.27, which spoiled the description of the Kubernetes API.",
    "sha256:856ababd20acc34fd1413c94231dee3b10cf362e6037d5157f7629ed3e05103d": "ArgoCD whose git-lfs kept six vulnerabilities that have a fix.",
}

# How each one shows that it works: what it is started with, and where it answers.
TRY = {
    "redis": dict(run=["redis-server", "--save", ""], exec=["redis-cli", "ping"]),
    "postgres": dict(env=["POSTGRES_PASSWORD=x"], exec=["psql", "-U", "postgres", "-h", "127.0.0.1", "-c", "create table t(a int); insert into t values (1); select * from t"]),
    "nginxinc/nginx-unprivileged": dict(get=":8080/"),
    "python": dict(run=["python3", "-c", "import ssl, sqlite3, http.server, ctypes, zoneinfo; print(ssl.OPENSSL_VERSION)"]),
    "curlimages/curl": dict(run=["-sSf", "https://api.github.com/zen"]),
    "grafana/loki": dict(get=":3100/ready", run=["-config.file=/etc/loki/local-config.yaml"]),
    "grafana/alloy": dict(get=":12345/-/ready", run=["run", "/etc/alloy/config.alloy", "--storage.path=/tmp", "--server.http.listen-addr=0.0.0.0:12345"]),
    "grafana/grafana": dict(get=":3000/api/health", env=["GF_PLUGINS_ALLOW_LOADING_UNSIGNED_PLUGINS=loki,prometheus"]),
    "bitnami/sealed-secrets-controller": dict(run=["--version"]),
    "oauth2-proxy/oauth2-proxy": dict(get=":4180/ping", run=["--http-address=0.0.0.0:4180", "--email-domain=*", "--client-id=x", "--client-secret=x", "--cookie-secret=0123456789abcdef", "--provider=github"]),
    "prometheus/prometheus": dict(get=":9090/-/ready"),
    "prometheus/node-exporter": dict(get=":9100/metrics"),
    "prometheus-operator/prometheus-config-reloader": dict(run=["--version"]),
    "rancher/local-path-provisioner": dict(entry="local-path-provisioner", run=["--version"]),
    "rancher/mirrored-coredns-coredns": dict(run=["-conf", "/dev/null", "-plugins"]),
    "rancher/mirrored-library-traefik": dict(get=":8080/ping", run=["--ping=true", "--api.insecure=true"], also=[":8080/dashboard/"]),
    "rancher/mirrored-metrics-server": dict(run=["--version"]),
    "rancher/klipper-lb": dict(entry="sh", run=["-c", "iptables --version && nft --version"]),
    "rancher/klipper-helm": dict(entry="sh", run=["-c", "helm version && helm plugin list && helm mapkubeapis --help > /dev/null && helm set-status --help > /dev/null"]),
    "livekit/livekit-server": dict(get=":7880/", run=["--dev", "--bind", "0.0.0.0"]),
    "argoproj/argocd": dict(entry="sh", run=["-c", "argocd version --client && helm version && kustomize version && git lfs version && git --version && ls -d /usr/local/bin/argocd-*"]),
    "dexidp/dex": dict(entry="sh", run=["-c", "dex version && dex serve /nowhere 2>&1 | grep -q nowhere"]),
    "jetstack/cert-manager-controller": dict(run=["--help"]),
    "jetstack/cert-manager-webhook": dict(run=["--help"]),
    "jetstack/cert-manager-cainjector": dict(run=["--help"]),
    "jetstack/cert-manager-startupapicheck": dict(run=["--help"]),
    "jetstack/cert-manager-acmesolver": dict(run=["--help"]),
    "prometheus-operator/prometheus-operator": dict(run=["--version"]),
    "kube-state-metrics/kube-state-metrics": dict(entry="/kube-state-metrics", run=["version"]),
    "kiwigrid/k8s-sidecar": dict(entry="python", run=["-c", "import kubernetes, requests"]),
    "busybox": dict(run=["true"]),
    "rancher/mirrored-library-busybox": dict(run=["true"]),
    "jellyfin/jellyfin": dict(get=":8096/health", exec=["/usr/lib/jellyfin-ffmpeg/ffmpeg", "-version"]),
    "seerr-team/seerr": dict(get=":5055/api/v1/status", exec=["node", "-e", "const E=require('email-templates');new E({message:{from:'a@b.c'},transport:{jsonTransport:true},send:true,preview:false}).send({message:{to:'a@b.c',subject:'x',html:'<p>x</p>'}}).then(()=>process.exit(0),e=>{console.error(e);process.exit(1)})"]),
    "home-operations/radarr": dict(get=":7878/ping", also=[":7878/login"]),
    "home-operations/sonarr": dict(get=":8989/ping", also=[":8989/login"]),
    "home-operations/prowlarr": dict(get=":9696/ping", also=[":9696/login"]),
    "home-operations/bazarr": dict(get=":6767/api/system/ping"),
    "linuxserver/qbittorrent": dict(get=":8080/"),
    "clamav/clamav": dict(entry="clamscan", run=["--version"]),
    "restic/restic": dict(run=["version"]),
    "aquasecurity/trivy": dict(run=["--version"]),
    "decolua/9router": dict(get=":20128/api/health"),
}

class CannotRepair(Exception):
    """Something a person can read."""

def sh(*args, input=None, ok=True, timeout=5400, cwd=None):
    res = subprocess.run(args, capture_output=True, text=True, input=input, timeout=timeout, cwd=cwd)
    if ok and res.returncode:
        raise CannotRepair(f"{' '.join(args[:4])}: {(res.stderr or res.stdout).strip()[-4000:]}")
    return res.stdout

def bare(image):
    return re.sub(r"^((docker\.io|ghcr\.io|quay\.io|lscr\.io|registry\.k8s\.io|public\.ecr\.aws/docker)/)?(library/)?", "", re.sub(r"(:[\w.-]+)?(@sha256:.*)?$", "", image))

def tag_of(image):
    found = re.search(r":([\w.-]+)(@|$)", image.split("/")[-1])
    return found[1] if found else ""

def key(image):
    """The name of an image inside a ConfigMap, where only some characters fit. platform/safe/policy.yaml does the same."""
    return re.sub(r"[/:@]", "_", image)

# Reading.

def trivy(*args):
    image = re.search(r"(?m)^TRIVY=(.+)$", (ROOT / "agent/images.env").read_text())[1]
    CACHE.mkdir(parents=True, exist_ok=True)
    sock = ["-v", "/var/run/docker.sock:/var/run/docker.sock"]
    return sh("docker", "run", "--rm", "-v", f"{CACHE}:/cache", *sock, image, "--cache-dir", "/cache", *args)

def lists():
    """Today's lists of vulnerabilities, once."""
    trivy("image", "--download-db-only", "-q")

def scan(image, here=False):
    """What is known about an image: critical and high, one line for each program or package."""
    report = json.loads(trivy("image", "--image-src", "docker" if here else "remote", "--platform", "linux/amd64", "--scanners", "vuln", "--severity", "CRITICAL,HIGH",
                              "--skip-db-update", "--skip-java-db-update", "--cache-backend", "memory", "--timeout", "10m", "-q", "-f", "json", image))
    return [{"id": v["VulnerabilityID"], "level": v["Severity"].lower(), "name": v["PkgName"], "has": v["InstalledVersion"], "fixed": v.get("FixedVersion") or "", "kind": part["Type"],
             "path": v.get("PkgPath") or (part["Target"] if part["Type"] in ("gobinary", "dotnet-core") else ""), "title": (v.get("Title") or "")[:120]} for part in report.get("Results") or [] for v in part.get("Vulnerabilities") or []]

def count(found):
    """Critical and high, each vulnerability of a package once, as Core counts them."""
    seen = {(v["id"], v["name"]): v["level"] for v in found}
    return [sum(level == "critical" for level in seen.values()), sum(level == "high" for level in seen.values())]

def left(found):
    """What stays, one line for each vulnerability of a package."""
    return [dict(zip(("id", "name", "level", "fixed"), v)) | ({"why": ACCEPTED[v[0]]} if v[0] in ACCEPTED else {}) for v in sorted({(v["id"], v["name"], v["level"], v["fixed"]) for v in found})]

def upto(findings):
    """The smallest version of a package that fixes all of these, and stays in its major version when one there does."""
    order = check.order
    fixes = [f for v in findings if (f := [c.strip() for c in v["fixed"].split(",") if c.strip() and not re.search(r"-\w", c.strip())])]
    # A project fixes several lines at once: 1.82.2 and 1.83.2 both have it, and 1.83.1 does not.
    has_it = lambda c, line: (near := max((f for f in line if order(f)[:2] <= order(c)[:2]), key=order, default=None)) and order(c) >= order(near)
    good = sorted({c for line in fixes for c in line if order(c) > order(findings[0]["has"]) and all(has_it(c, other) for other in fixes)}, key=order)
    return next((c for c in good if order(c)[0] == order(findings[0]["has"])[0]), next(iter(good), None))

def by_package(found):
    out = {}
    for v in found:
        out.setdefault((v["path"], v["name"], v["has"]), []).append(v)
    return {k: to for k, group in out.items() if (to := upto(group))}

# Repairing. Each part gives the stages it needs and the lines that go in the final one.

def quoted(text):
    return json.loads(text) if text.startswith('"') else text

def go_for(line, libc):
    """The Go to build with: the line that the project used, with today's patches. Go repairs its last two lines, and a new one changes how programs behave:
    1.27 writes JSON in another way, and metrics-server built with it spoiled the description of the Kubernetes API that ArgoCD reads."""
    newest = check.order(sh("docker", "run", "--rm", GO, "go", "env", "GOVERSION").strip().removeprefix("go"))[:2]
    kept = line and newest[0] == check.order(line)[0] and newest[1] - check.order(line)[1] <= 1
    return f"golang:{line + '-' if kept else ''}{'bookworm' if libc == 'glibc' else 'alpine'}"

def program(image, path, folder):
    """What a Go program says about how it was built."""
    box = sh("docker", "create", image, "x").strip()
    try:
        sh("docker", "cp", f"{box}:/{path}", str(folder / "program"))
    finally:
        sh("docker", "rm", box)
    os.chmod(folder / "program", 0o755)
    said, hint = sh("docker", "run", "--rm", "-v", f"{folder}:/b:ro", GO, "go", "version", "-m", "/b/program"), PROGRAMS.get(Path(path).name, {})
    line = lambda pattern: (re.search(rf"(?m)^\t{pattern}", said) or [None, ""])[1]
    module, main = line(r"mod\t(\S+)"), line(r"path\t(\S+)")
    repo = hint.get("repo") or "/".join(module.removeprefix("github.com/").split("/")[:2])
    built = {"flags": quoted(line(r"build\t-ldflags=(.+)")), "tags": ",".join(t for t in line(r"build\t-tags=(\S+)").split(",") if not t.startswith("fips140")), "rev": hint.get("ref") or line(r"build\tvcs\.revision=([0-9a-f]{40})$")}
    asked = ""
    if hint.get("ask"):
        asked = re.search(r"v?\d+\.\d+\.\d+", sh("docker", "run", "--rm", "--entrypoint", "", image, f"/{path}", *hint["ask"].split()))[0]
    wanted = hint["tag"].format(asked=asked) if hint.get("tag") else "v" + (asked or line(r"mod\t\S+\t(v\d+\.\d+\.\d+)(?:\+dirty)?(?:\t|$)") or check.plain(tag_of(image))).removeprefix("v")
    tags = dict(reversed(row.split("\t")) for row in sh("git", "ls-remote", "--tags", f"https://github.com/{repo}").splitlines())
    named = [t.removesuffix("^{}").removeprefix("refs/tags/") for t, commit in tags.items() if built["rev"] and commit == built["rev"]]
    spelled = [wanted, wanted.lstrip("v"), wanted.lstrip("v").removesuffix(".0")]
    tag = next((t for t in spelled if f"refs/tags/{t}" in tags and (not named or t in named)), None) or next((t for t in named if re.fullmatch(r"v?[\d.]+", t)), "")
    if not tag and not built["rev"]:
        raise CannotRepair(f"I do not know from which code {path} was built.")
    base = re.sub(r"/v\d+$", "", module)
    package = hint.get("package") or "./" + main.removeprefix(module).strip("/")
    fill = lambda text: text.format(repo=repo, tag=tag, v=tag.lstrip("v"), asked=asked)
    return {"repo": repo, "tag": tag, "ref": f"refs/tags/{tag}:refs/tags/{tag}" if tag else built["rev"], "dir": hint.get("dir", ""), "package": package, "module": base, "flags": fill(hint["flags"]) if "flags" in hint else built["flags"],
            "tags": built["tags"], "prep": fill(hint.get("prep", "")), "go": (re.search(r": go(\d+\.\d+)", said) or [None, ""])[1], "node": hint.get("node"), "make": fill(hint["make"]) if "make" in hint else None, "keep": hint.get("keep"), "cgo": hint.get("cgo")}

def go_programs(image, found, folder):
    """Builds each program again, from the same code, with today's Go and the modules that have the fix."""
    wanted, made, stages, lines = {}, {}, [], []
    for (path, name, has), to in by_package(found).items():
        modules = wanted.setdefault(path, {})
        modules[name] = max(to, modules.get(name, to), key=check.order)
    for path, modules in wanted.items():
        p = program(image, path, folder)
        news = tuple(sorted(f"{name}@v{to.removeprefix('v')}" for name, to in modules.items() if name != "stdlib" and not (p["module"] and name.startswith(p["module"]))))  # git-lfs does not say its own name
        made.setdefault((p["repo"], p["ref"], p["dir"]), []).append((path, p, news))
    for n, ((repo, ref, place), programs) in enumerate(made.items()):
        _, p, _ = programs[0]
        source = f"RUN git init -q . && git fetch -q --depth=1 https://github.com/{repo} {ref} && git checkout -q {p['tag'] or 'FETCH_HEAD'}"
        if p["node"]:
            stages += [f"FROM node:24-alpine AS web{n}", "RUN apk add --no-cache git python3 make g++", "WORKDIR /src", source, f"RUN {p['node']}"]
        stages += [f"FROM {go_for(max((q['go'] for _, q, _ in programs), key=check.order), p['cgo'])} AS go{n}", "RUN apt-get update && apt-get install -y libsystemd-dev" if p["cgo"] == "glibc" else "RUN apk add --no-cache git bash gcc musl-dev", "ENV GOWORK=off GOFLAGS=-mod=mod GOTOOLCHAIN=local", "WORKDIR /src", source]
        stages += [f"COPY --from=web{n} /src/{p['keep']} {p['keep']}"] if p["node"] else []
        stages += [f"WORKDIR /src/{place}"] if place else []
        stages += [f"RUN {p['prep']}"] if p["prep"] else []
        news = sorted({m for *_, m in programs for m in m})
        # Asked for all together, so that none of them brings another one back to a version without the fix.
        stages += ["RUN rm -rf vendor && go mod edit" + "".join(f" -require={m}" for m in news) + " && go mod tidy" if news else "RUN rm -rf vendor && go mod tidy"]
        for m, (path, p, _) in enumerate(programs):
            flags = f" -tags={p['tags']}" * bool(p["tags"]) + f" -ldflags={shlex.quote(p['flags'])}" * bool(p["flags"])
            stages.append(f"RUN mkdir -p /out && {p['make']} /out/{m}" if p["make"] else f"RUN CGO_ENABLED={int(bool(p['cgo']))} go build{flags} -o /out/{m} {p['package']}")
            lines.append(f"COPY --from=go{n} --chmod=755 /out/{m} /{path}")
            if (plugin := re.search(r"plugins-bundled/(\w+)/", path)):
                lines.append(rm(UNSIGNED.format(plugin[1])))
    return stages, lines

BUSY = f"RUN --mount=type=bind,from={BOX},source=/bin,target=/busy "
def script(text, mounts=""):
    """Runs a few commands inside the image, with a borrowed shell."""
    return BUSY + mounts + json.dumps(["/busy/busybox", "sh", "-ec", "export PATH=/busy:$PATH; " + text])

def rm(*paths):
    assert all(p.count("/") > 1 for p in paths), paths  # never a folder of the system
    return script("rm -rf " + " ".join(shlex.quote("/" + p) if "*" not in p else f"/{p}" for p in paths))

def node_packages(found, folder):
    """Puts the version with the fix in the folder of each package (swap.js)."""
    news = by_package(found)
    if not news:
        return [], []
    shutil.copy(ROOT / "updates/swap.js", folder)
    stages = ["FROM node:22-alpine AS node", "WORKDIR /fix", "COPY swap.js ."]
    stages += [f"RUN mkdir {n} && cd {n} && npm install --silent --no-package-lock --ignore-scripts --no-audit --no-fund {name}@{to}" for n, ((_, name, _), to) in enumerate(news.items())]
    places = [[f"/{Path(path).parent}", name] for path, name, _ in news]
    mounts = "--mount=type=bind,from=node,source=/fix,target=/fix --mount=type=bind,from=node,source=/usr/local/lib/node_modules/npm/node_modules/semver,target=/semver "
    return stages, [f"RUN {mounts}" + json.dumps(["node", "/fix/swap.js", json.dumps(places)])]

def dotnet(image, found):
    """The .NET that came inside the app, and its libraries, change for the ones with the fix. The app itself is not touched."""
    stages, lines, news = [], [], {}
    for (path, name, has), to in by_package(found).items():
        news.setdefault((name, has), {"to": to, "folder": str(Path(path).parent)})
        news[name, has]["to"] = max(news[name, has]["to"], to, key=check.order)
    musl = any("musl" in name for name, _ in news)
    for n, ((name, has), v) in enumerate(news.items()):
        to, folder = v["to"], v["folder"]
        edit = f"sed -i 's#{re.escape(name)}/{re.escape(has)}#{name}/{to}#g; s#\"{re.escape(name)}\": \"{re.escape(has)}\"#\"{name}\": \"{to}\"#g' /{folder}/*.deps.json"
        if "App.Runtime" in name:
            part = "Microsoft.AspNetCore.App" if "AspNetCore" in name else "Microsoft.NETCore.App"
            stages.append(f"FROM mcr.microsoft.com/dotnet/aspnet:{'.'.join(to.split('.')[:2])}{'-alpine' if musl else ''} AS net{n}\nRUN mv /usr/share/dotnet/shared/{part}/* /new && [ $(cat /new/.version | tail -1) = {to} ]")
            source, copy = "/new", f"cd /new && for f in *; do [ ! -e /{folder}/$f ] || cp $f /{folder}/$f; done"
        else:
            stages.append(f"FROM {BOX} AS net{n}\nADD https://api.nuget.org/v3-flatcontainer/{name.lower()}/{to}/{name.lower()}.{to}.nupkg /p.zip\nRUN mkdir /p && cd /p && unzip -q /p.zip && mkdir /new && cp $(ls -d lib/net[0-9]* | sort -t. -k1.8n | tail -1)/*.dll /new/")
            source, copy = "/new", f"cp /new/*.dll /{folder}/"
        lines.append(script(f"{copy} && {edit}", f"--mount=type=bind,from=net{n},source={source},target=/new "))
    return stages, lines

def python_packages(image, found):
    news = by_package([v for v in found if v["path"]])
    if not news:
        return [], []
    folder = str(Path(next(iter(news))[0]).parent.parent)
    minor = re.search(r"3\.\d+", sh("docker", "run", "--rm", "--entrypoint", "", image, "python3", "--version"))[0]
    stages = [f"FROM python:{minor}-alpine AS python", "RUN pip install -q --no-deps --no-compile --target /fix " + " ".join(f"{name}=={to}" for (_, name, _), to in news.items())]
    return stages, [script("rm -rf " + " ".join(f"/{Path(path).parent}" for path, *_ in news) + f" && cp -r /fix/. /{folder}/", "--mount=type=bind,from=python,source=/fix,target=/fix ")]

def moved(image, config, base, copy, run):
    """The same program over another system, with everything its image says about how to start it."""
    said = [f"ENV {k}={json.dumps(v)}" for k, v in (e.split("=", 1) for e in config.get("Env") or []) if k != "PATH"]
    said += [f"{word} {json.dumps(config[word.title()])}" for word in ("ENTRYPOINT", "CMD") if config.get(word.title())]
    said += [f"EXPOSE {port}" for port in config.get("ExposedPorts") or {}] + [f"VOLUME {json.dumps([v])}" for v in config.get("Volumes") or {}]
    said += [f"WORKDIR {config['WorkingDir']}"] if config.get("WorkingDir") else []
    said += [f"LABEL {json.dumps(k)}={json.dumps(v)}" for k, v in (config.get("Labels") or {}).items()]
    if (test := (config.get("Healthcheck") or {}).get("Test") or [""])[0] == "CMD-SHELL":
        said.append(f"HEALTHCHECK --interval=30s --timeout=30s --start-period=10s CMD {test[1]}")
    return [f"FROM {base}", f"RUN {run}", *(f"COPY --from={image} {path} {path}" for path in copy), *said]

def recipe(image, found, folder):
    """The Dockerfile that repairs this image."""
    config = json.loads(sh("docker", "image", "inspect", image))[0]["Config"]
    name, out, stages, lines = bare(image), [v for v in found if v["fixed"]], [], []
    gone = [p for p in UNUSED.get(name, [])]
    inside = lambda path, places: any(path.startswith(p) for p in places)
    if name in NEEDS_NPM or "npm" not in " ".join((config.get("Entrypoint") or []) + (config.get("Cmd") or [])):
        gone += [p for p in NPM if any(v["path"].startswith(p) for v in found)]
    if any(v["kind"] == "python-pkg" and not v["path"] for v in found):
        gone += ["usr/local/lib/python3*/site-packages/pip*", "usr/lib/python3*/site-packages/pip*", "usr/local/bin/pip*", "usr/bin/pip*", "usr/lib/python3*/ensurepip", "usr/local/lib/python3*/ensurepip"]
        out = [v for v in out if v["kind"] != "python-pkg" or v["path"]]
    out = [v for v in out if not inside(v["path"], gone)]
    of = lambda *kinds: [v for v in out if v["kind"] in kinds]
    lines += [rm(*gone)] if gone else []
    if of("alpine", "wolfi"):
        if "apk-tools" in sh("docker", "run", "--rm", "--entrypoint", "apk", image, "--version", ok=False):
            lines.append("RUN apk upgrade --no-cache")
        else:  # the installer was left out of the image, so one is borrowed
            release = re.search(r"^VERSION_ID=(\d+\.\d+)", sh("docker", "run", "--rm", "--entrypoint", "", image, "cat", "/etc/os-release"), re.M)[1]
            stages += [f"FROM alpine:{release} AS apk", "RUN apk add --no-cache apk-tools-static && sed -i s/https/http/ /etc/apk/repositories"]  # without the certificates of the web: what it downloads is signed
            lines.append("RUN --mount=type=bind,from=apk,source=/,target=/apk " + json.dumps(["/apk/sbin/apk.static", "upgrade", "--no-cache", "--root", "/", "--keys-dir", "/apk/etc/apk/keys", "--repositories-file", "/apk/etc/apk/repositories"]))
    if of("debian", "ubuntu") and name not in MOVED:
        lines.append("RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*")
    for more, new in (go_programs(image, of("gobinary"), folder), node_packages(of("node-pkg"), folder), dotnet(image, of("dotnet-core")), python_packages(image, of("python-pkg"))):
        stages, lines = stages + more, lines + new
    if not lines:
        raise CannotRepair("Nothing in it has a fix yet.")
    if name in NEEDS_NPM:
        lines.append("CMD " + json.dumps(NEEDS_NPM[name]))
    user = [f"USER {config['User']}"] if config.get("User") else []
    final = moved(image, config, **MOVED[name]) if name in MOVED else [f"FROM {image}"]
    return "\n".join(["# syntax=docker/dockerfile:1", *stages, *final, *(["USER 0"] if user else []), *lines, *user, f"LABEL com.mateuseap.repaired-from={image}"]) + "\n"

# Trying.

def attempt(image, name):
    """Starts the image and waits for the answer that means it works."""
    how = TRY.get(name)
    if not how:
        raise CannotRepair(f"I do not know how to try {name}. Say it in TRY, in updates/safe.py.")
    box = sh("docker", "run", "-d", *[a for e in how.get("env", []) for a in ("-e", e)], *(["--entrypoint", how["entry"]] if "entry" in how else []), image, *how.get("run", [])).strip()
    state = lambda: json.loads(sh("docker", "inspect", box))[0]
    logs = lambda: subprocess.run(["docker", "logs", "--tail", "25", box], capture_output=True, text=True)
    said = ""
    try:
        for turn in range(90):
            time.sleep(1 if turn < 10 else 2)
            now = state()
            if "get" not in how and "exec" not in how:
                if now["State"]["Running"]:
                    continue
                if now["State"]["ExitCode"] == 0:
                    return
            if not now["State"]["Running"]:
                break
            if "exec" in how and (tried := subprocess.run(["docker", "exec", box, *how["exec"]], capture_output=True, text=True)).returncode:
                said = tried.stdout + tried.stderr
                continue
            address = now["NetworkSettings"]["Networks"]["bridge"]["IPAddress"]
            try:
                for path in [how["get"], *how.get("also", [])] if "get" in how else []:
                    with urllib.request.urlopen(f"http://{address}{path}", timeout=5) as res:
                        res.read()
                return
            except OSError:
                continue
        out = logs()
        raise CannotRepair(f"It was repaired and did not work: {(said or out.stdout + out.stderr).strip()[-900:]}")
    finally:
        sh("docker", "rm", "-fv", box, ok=False)

def make(image, publish=False, before=None):
    """One image, from what its project published to one without what has a fix. Gives what changed, or says why not."""
    name, before = bare(image), before if before is not None else scan(image)
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        sh("docker", "pull", "-q", "--platform", "linux/amd64", image)
        slug, version, found = re.sub(r"[^a-z0-9]+", "-", name), tag_of(image) or "x", before
        tag = f"{OURS}:{slug}-{version}-{time.strftime('%Y%m%d%H%M')}"
        for _ in range(2):  # the code of a version may ask for older modules than the program that its project published
            text = recipe(image, found, folder)
            print(text, flush=True)
            (folder / "Dockerfile").write_text(text)
            (folder / "program").unlink(missing_ok=True)
            sh("docker", "buildx", "build", "--load", "--platform", "linux/amd64", "--provenance=false", "-t", tag, str(folder))
            after = scan(tag, here=True)
            if not (more := [v for v in after if v["fixed"] and v["kind"] == "gobinary"]):
                break
            found = found + more
    if sum(count(after)) >= sum(count(before)):
        raise CannotRepair(f"The repair changed nothing: {count(before)} before, {count(after)} after.")
    attempt(tag, name)
    given = tag
    if publish:
        sh("docker", "push", "-q", tag)
        given = f"{tag}@{next(d for d in json.loads(sh('docker', 'image', 'inspect', tag))[0]['RepoDigests'] if d.startswith(OURS)).split('@')[1]}"
    return {"image": image, "given": given, "before": count(before), "after": count(after), "left": left(after), "at": int(time.time())}

def main():
    how, images = sys.argv[1], sys.argv[2:]
    lists()
    for image in images:
        if how == "read":
            found = scan(image)
            print(image, count(found))
            for (path, name, has), to in by_package(found).items():
                print("  ", name, has, "->", to, path)
        else:
            out = os.environ.get("OUT")
            try:
                made = make(image, how == "publish")
            except Exception as e:
                print(f"{image}: {type(e).__name__}: {e}")
                if not out:
                    sys.exit(1)
                made = {"image": image, "why": str(e)[-600:]}  # the round goes on, and the page says so
            print(json.dumps(made, indent=1))
            if out:
                Path(out).write_text(json.dumps(made))

if __name__ == "__main__":
    main()
