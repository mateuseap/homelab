"""Draws every Helm chart with the values of this repository. Usage: python3 tests/charts.py (needs helm and yq)"""
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "updates"))
import images  # noqa: E402

def draw(found):
    chart, app, source = found
    text = images.drawn(app, source)
    # An argument of ours that the chart already sets: some programs refuse to start.
    for block in re.findall(r"(?:\n +- [\"']?--[^\n]*)+", text):
        args = block.split("\n")[1:]
        if len(args) != len(set(args)):
            raise SystemExit(f"{chart} {source['targetRevision']}: repeated argument in{block}")
    print(f"{chart} {source['targetRevision']}: {text.count(chr(10) + 'kind:')} objects")

# Traefik names a service <namespace>-<service>-<port>: a namespace with a hyphen has to be written in the values.
values = (ROOT / "platform/monitoring/values.yaml").read_text()
for folder in {f.parent for f in (ROOT / "apps").glob("*/*.yaml")}:  # a removed app may leave an empty folder behind
    if "-" in folder.name and not (folder / "app.yaml").exists() and folder.name + "|" not in values:
        raise SystemExit(f"{folder.name} is missing from the namespaces in platform/monitoring/values.yaml")

with ThreadPoolExecutor(5) as pool:
    list(pool.map(draw, images.charts()))
