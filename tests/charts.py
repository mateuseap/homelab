"""Draws every Helm chart with the values of this repository. Usage: python3 tests/charts.py (needs helm and yq)"""
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

KUBERNETES = "1.36.8"  # what the server runs
ROOT = Path(__file__).parent.parent


def draw(app):
    sources = app["spec"].get("sources") or [app["spec"]["source"]]
    for s in (s for s in sources if "chart" in s):
        helm = s.get("helm", {})
        args = ["helm", "template", helm.get("releaseName", app["metadata"]["name"]), s["chart"], "--repo", s["repoURL"], "--version", s["targetRevision"],
                "--namespace", app["spec"]["destination"]["namespace"], "--kube-version", KUBERNETES, "--include-crds", "--values", "-"]
        for f in helm.get("valueFiles", []):
            args += ["--values", str(ROOT / f.removeprefix("$values/"))]
        res = subprocess.run(args, input=helm.get("values", ""), capture_output=True, text=True)
        if res.returncode or "kind:" not in res.stdout:
            raise SystemExit(f"{s['chart']} {s['targetRevision']}: {res.stderr[-600:]}")
        # An argument of ours that the chart already sets: some programs refuse to start.
        for block in re.findall(r"(?:\n +- [\"']?--[^\n]*)+", res.stdout):
            args = block.split("\n")[1:]
            if len(args) != len(set(args)):
                raise SystemExit(f"{s['chart']} {s['targetRevision']}: repeated argument in{block}")
        print(f"{s['chart']} {s['targetRevision']}: {res.stdout.count(chr(10) + 'kind:')} objects")


# Traefik names a service <namespace>-<service>-<port>: a namespace with a hyphen has to be written in the values.
values = (ROOT / "platform/monitoring/values.yaml").read_text()
for folder in {f.parent for f in (ROOT / "apps").glob("*/*.yaml")}:  # a removed app may leave an empty folder behind
    if "-" in folder.name and not (folder / "app.yaml").exists() and folder.name + "|" not in values:
        raise SystemExit(f"{folder.name} is missing from the namespaces in platform/monitoring/values.yaml")

files = sorted(str(f) for f in (ROOT / "argocd").glob("platform-*.yaml"))
apps = [json.loads(line) for line in subprocess.run(["yq", "-o=json", "-I0", ".", *files], capture_output=True, text=True, check=True).stdout.splitlines()]
with ThreadPoolExecutor(5) as pool:
    list(pool.map(draw, apps))
