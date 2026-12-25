"""Checks the dashboards. Offline: python3 check.py FOLDER. With the real data: python3 check.py FOLDER PROMETHEUS_URL LOKI_URL"""
import json, re, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path

FOLDER = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "out"
boards = {f.stem: (f, json.loads(f.read_text())) for f in sorted(FOLDER.rglob("*.json"))}
wrong, empty, ran = [], 0, 0
DEFAULT_EMPTY = "Nothing here in this period"

def offline(name, f, d):
    say = lambda what: wrong.append(f"{name}: {what}")
    boxes = [(p["title"], p["gridPos"]) for p in d["panels"]]
    if d["uid"] != name: say("the file is not named after its uid")
    if len(d["panels"]) > 12: say(f"{len(d['panels'])} panels, at most 12")
    if max(b["y"] + b["h"] for _, b in boxes) > 40: say("more than two screens tall")
    if f.stat().st_size > 200_000: say("too big for a ConfigMap applied by the client")
    for t, b in boxes:
        if b["x"] + b["w"] > 24: say(f"{t} leaves the grid")
    for (t, a), (u, b) in combinations(boxes, 2):
        if a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]: say(f"{t} covers {u}")
    text = json.dumps(d)
    for uid in set(re.findall(r'"/d/([a-z0-9-]+)[?"]', text)):
        if uid not in boards: say(f"links to {uid}, which does not exist")
    for c in set(re.findall(r'"#[0-9a-f]{4}00"', text)): say(f"{c} is transparent in gradients")

def get(url, **p):
    try: return json.load(urllib.request.urlopen(url + "?" + urllib.parse.urlencode(p), timeout=60))["data"]["result"]
    except urllib.error.HTTPError as e: return e.read().decode()[:300]

def live(name, d, prom, loki):
    global empty, ran
    now = time.time(); span = {"now-24h": 86400, "now-5d": 432000, "now-1h": 3600}[d["time"]["from"]]
    known = {"$__rate_interval": "5m", "$__range": f"{span}s", "$__auto": "5m", "$__interval": "5m", "$__from": str(int((now - span) * 1000))}
    known |= {"$" + v["name"]: v.get("allValue") or v["current"]["value"] for v in d["templating"]["list"]}
    asked = [(p["title"], t, p["fieldConfig"]["defaults"].get("noValue") == DEFAULT_EMPTY) for p in d["panels"] for t in p["targets"]] + [(a["name"], {**a, "expr": a["expr"]}, False) for a in d["annotations"]["list"]]
    for title, t, needed in asked:
        expr = t["expr"]
        for k in sorted(known, key=len, reverse=True): expr = expr.replace(k, known[k])
        if t["datasource"]["type"] == "loki": r = get(loki + "/loki/api/v1/query_range", query=expr, start=int((now - span) * 1e9), end=int(now * 1e9), limit=5, step=max(300, span // 100))
        elif t.get("instant"): r = get(prom + "/api/v1/query", query=expr, time=now)
        else: r = get(prom + "/api/v1/query_range", query=expr, start=now - span, end=now, step=max(60, span // 800))
        ran += 1
        if isinstance(r, str): wrong.append(f"{name}: {title}: {r}\n    {expr}")
        elif not r and needed: empty += 1; print(f"empty: {name}: {title}: {expr[:160]}")

for name, (f, d) in boards.items():
    offline(name, f, d)
if len(sys.argv) > 3:
    with ThreadPoolExecutor(3) as pool:   # the server has two cores, and other things to do
        list(pool.map(lambda b: live(b[0], b[1][1], *sys.argv[2:4]), boards.items()))
print(*wrong, sep="\n")
print(f"{len(boards)} dashboards, {ran} queries, {empty} empty, {len(wrong)} wrong")
sys.exit(bool(wrong))
