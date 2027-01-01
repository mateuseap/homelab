"""python3 tests/changes-test.py: what a request from Core changes, on a copy of this repository. Needs helm."""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "changes"))
from plan import plan  # noqa: E402
from tree import No, load, split  # noqa: E402

from still import copy  # noqa: E402  the folder of this file is on the path

box_of_all = tempfile.TemporaryDirectory()  # everything below lives here, and leaves with it
tempfile.tempdir = box_of_all.name
SEALED = "Ag" + "A" * 200

def do(root, kind, **values):
    tree, said = plan(root, {"kind": kind, **values})
    tree.save()
    return said

def refuses(root, words, kind, **values):
    try:
        plan(root, {"kind": kind, **values})
    except No as e:
        assert words in str(e), f"{kind}: {e}"
    else:
        raise AssertionError(f"{kind} {values} was accepted")

def ingress(root, app, host):
    return [d for p in (root / "apps" / app).glob("*.yaml") for d in map(load, split(p.read_text())) if d.get("kind") == "Ingress" and any(r.get("host") == host for r in d["spec"]["rules"])]

def ways(found):
    return [i["metadata"].get("annotations", {}).get("traefik.ingress.kubernetes.io/router.middlewares", "") for i in found]

def render(root, app):
    """What the chart makes of an app, or the reason why it refuses."""
    res = subprocess.run(["helm", "template", app, str(root / "charts/app"), "-n", app, "-f", str(root / f"apps/{app}/app.yaml")], capture_output=True, text=True)
    return [load(d) for d in split(res.stdout)] if res.returncode == 0 else res.stderr

def clean(root):
    """Every manifest is still YAML, and no address is declared for two apps."""
    seen = {}
    for p in root.glob("apps/*/*.yaml"):
        for d in map(load, split(p.read_text())):
            if d.get("kind") == "Ingress":
                for r in d["spec"]["rules"]:
                    assert seen.setdefault(r["host"], p.parent.name) == p.parent.name, r["host"]

clean(ROOT)

# Addresses of the apps that already existed.
root = copy()
said = do(root, "domain-rename", app="gabarito", host="gabarito.lab.mateuseap.com", to="provas.lab.mateuseap.com", redirect=True)
assert said["up"] == ["provas.lab.mateuseap.com"] and not said["down"]
assert ingress(root, "gabarito", "provas.lab.mateuseap.com") and "moved" in ways(ingress(root, "gabarito", "gabarito.lab.mateuseap.com"))[0]
refuses(root, "already opens gabarito", "domain-add", app="bichos", host="provas.lab.mateuseap.com", access="public", index=True)
said = do(root, "domain-remove", app="gabarito", host="gabarito.lab.mateuseap.com")
assert not ingress(root, "gabarito", "gabarito.lab.mateuseap.com") and said["down"] == ["gabarito.lab.mateuseap.com"] and not said["private"]
clean(root)

said = do(root, "domain-add", app="capoaberto", host="www.example.com", access="public", index=False)
assert all("capoaberto-no-index@kubernetescrd" in w for w in ways(ingress(root, "capoaberto", "www.example.com"))) and not said["steps"]
do(root, "domain-settings", app="capoaberto", host="www.example.com", access="public", index=True)
assert all("no-index" not in w for w in ways(ingress(root, "capoaberto", "www.example.com")))
refuses(root, "already like this", "domain-settings", app="capoaberto", host="www.example.com", access="public", index=True)
said = do(root, "domain-remove", app="capoaberto", host="www.example.com")
assert "registrar" in said["steps"][0]["text"]
clean(root)

# Behind Google: the gate learns the address, and says what to register there.
said = do(root, "domain-settings", app="bichos", host="bichos.lab.mateuseap.com", access="google", index=False)
assert ways(ingress(root, "bichos", "bichos.lab.mateuseap.com"))[0].startswith("sso-google@kubernetescrd")
assert json.loads((root / "platform/sso/hosts.json").read_text())["bichos.lab.mateuseap.com"] == "bichos"
assert "Host(`bichos.lab.mateuseap.com`)" in (root / "platform/sso/hosts.yaml").read_text() and said["steps"][0]["copy"].endswith("/oauth2/callback")
do(root, "domain-settings", app="bichos", host="bichos.lab.mateuseap.com", access="public", index=True)
assert json.loads((root / "platform/sso/hosts.json").read_text()) == {} and "sso-google" not in ways(ingress(root, "bichos", "bichos.lab.mateuseap.com"))[0]

for app in ("core", "9router", "media"):
    refuses(root, "", "domain-add", app=app, host="x.example.com", access="public", index=True)
for host in ("https://a.com", "a.com/x", "a b.com", "x.y.lab.mateuseap.com", "lab.mateuseap.com", "a", "`a`.com", "a.com`) || Host(`b.com"):
    refuses(root, "", "domain-add", app="bichos", host=host, access="public", index=True)
refuses(root, "not the name", "domain-add", app="../../etc", host="x.example.com", access="public", index=True)
refuses(root, "not complete", "domain-add", app="bichos", host="x.example.com")
refuses(root, "I do not know", "shell", command="id")

# An app from its creation to its removal.
new = dict(name="notes", title="Notes", about="A place for short notes.", stack="app", database=True, host="notes.lab.mateuseap.com", access="public", index=True, size="small", private=False, landing=True, sealed={"DATABASE_PASSWORD": SEALED})
said = do(root, "app-create", **new)
made = render(root, "notes")
def route(name): return next((d["spec"]["routes"][0] for d in made if d["kind"] == "IngressRoute" and d["metadata"]["name"] == name), None)
assert ("/metrics" in route("no-metrics")["match"] and route("no-metrics")["services"][0]["name"] == "noop@internal") if any(d["kind"] == "ServiceMonitor" for d in made) else not route("no-metrics")
for w in ways([d for d in made if d["kind"] == "Ingress"]):
    assert ("sso-google" in w) != ("notes-nobody" in w), w  # only the sign-in may say who is asking
assert isinstance(made, list), made
kinds = [d["kind"] for d in made]
assert {p["backend"]["service"]["name"] for d in made if d["kind"] == "Ingress" for r in d["spec"]["rules"] for p in r["http"]["paths"]} <= {d["metadata"]["name"] for d in made if d["kind"] == "Service"}
assert kinds.count("Deployment") == 1 and "StatefulSet" in kinds and "SealedSecret" in kinds and "ServiceMonitor" in kinds
assert "notes.lab.mateuseap.com" in (root / "README.md").read_text() and '"name": "notes"' in (root / "apps/landing/projects.yaml").read_text()
refuses(root, "already an app", "app-create", **new)
refuses(root, "already an app", "app-create", **{**new, "name": "bichos", "host": "other.example.com"})
refuses(root, "no server of its own", "app-create", **{**new, "name": "page", "host": "page.example.com", "stack": "site"})
do(root, "domain-rename", app="notes", host="notes.lab.mateuseap.com", to="notes.example.com", redirect=True)
do(root, "domain-settings", app="notes", host="notes.example.com", access="google", index=False)
made = render(root, "notes")
assert isinstance(made, list), made
assert sorted(h for d in made if d["kind"] == "Ingress" for r in d["spec"]["rules"] for h in [r["host"]]) == ["notes.example.com", "notes.lab.mateuseap.com"]
refuses(root, "Turn it off first", "app-remove", name="notes")
said = do(root, "app-settings", name="notes", running=False)
assert said["down"] and next(d for d in render(root, "notes") if d["kind"] == "Deployment")["spec"]["replicas"] == 0
said = do(root, "app-remove", name="notes")
assert said["destroys"] == "notes" and not (root / "apps/notes/app.yaml").exists() and json.loads((root / "platform/sso/hosts.json").read_text()) == {}
assert "notes" not in (root / "README.md").read_text().split("<!-- made-by-core -->")[1].split("<!--")[0]
clean(root)

# The chart is the last word on every field.
for wrong in ({"name": "core"}, {"about": "x"}, {"title": "a\nb: c"}, {"size": "huge"}, {"stack": "app", "database": True, "sealed": {}}):
    other = copy()
    do(other, "app-create", **{**new, "name": "page", "host": "page.example.com", **{k: v for k, v in wrong.items() if k not in ("name",)}}) if "name" not in wrong else refuses(other, "already", "app-create", **{**new, **wrong})
    assert "name" in wrong or isinstance(render(other, "page"), str), wrong

said = do(root, "update-policy", level="fixes")
assert json.loads((root / "updates/policy.json").read_text()) == {"automatic": "fixes"} and said["title"]
refuses(root, "does not exist", "update-policy", level="yolo")
print("ok")

# From the issue to the release, with a real git and a pretended GitHub.
GH = '''#!/usr/bin/env python3
import json, os, subprocess, sys
a, box = sys.argv[1:], os.environ["BOX"]
git = lambda *x: subprocess.run(["git", "-C", box + "/merger", *x], check=True, capture_output=True, text=True).stdout
open(box + "/gh.log", "a").write(json.dumps(a) + "\\n")
if a[:2] == ["pr", "create"]:
    v = dict(zip(a[2::2], a[3::2]))
    n = len(os.listdir(box + "/prs")) + 1
    json.dump(v, open(f"{box}/prs/{n}", "w"))
    print(f"https://github.com/mateuseap/homelab/pull/{n}")
elif a[:2] == ["pr", "merge"]:
    n = a[2].rsplit("/", 1)[1]
    v = json.load(open(f"{box}/prs/{n}"))
    git("fetch", "-q", "origin")
    git("checkout", "-qB", v["--base"], "origin/" + v["--base"])
    git("merge", "-q", "--no-ff", "-m", f"Merge pull request #{n} from mateuseap/{v['--head']}", "origin/" + v["--head"])
    git("push", "-q", "origin", v["--base"])
elif a[:2] == ["pr", "view"]:
    print("abc123")
elif a[0] == "api":
    print("sha")
'''
import base64  # noqa: E402
import os  # noqa: E402

box = Path(tempfile.mkdtemp())
(box / "prs").mkdir()
(box / "bin").mkdir()
(box / "bin/gh").write_text(GH)
(box / "bin/gh").chmod(0o755)
os.environ |= {"BOX": str(box), "PATH": f"{box}/bin:{os.environ['PATH']}", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": "/dev/null"}
work = copy()
(work / "tests/all.sh").write_text("exit 0\n")
git = lambda *a, at=work: subprocess.run(["git", *a], cwd=at, check=True, capture_output=True, text=True).stdout
git("init", "-qb", "main")
git("add", "-A")
git("commit", "-qm", "start")
git("clone", "-q", "--bare", str(work), str(box / "origin"), at=box)
git("remote", "add", "origin", str(box / "origin"))
git("push", "-q", "origin", "main", "main:develop")
git("clone", "-q", str(box / "origin"), str(box / "merger"), at=box)
for name in ("plan", "tree", "domains", "apps", "policy", "check", "release"):
    sys.modules.pop(name, None)
sys.path[:] = [str(work / "changes")] + [p for p in sys.path if not p.startswith(str(ROOT / "changes"))]
import run as runner  # noqa: E402

assert runner.ROOT == work
runner.release.answers = lambda a: True
last = lambda: json.loads(base64.b64decode([json.loads(line) for line in (box / "gh.log").read_text().splitlines() if '"PUT"' in line][-1][9].split("=", 1)[1]))
on_main = lambda: git("show", "main:apps/bichos/domains.yaml", at=box / "origin")
asked = {"id": "abcd1234", "kind": "domain-add", "app": "bichos", "host": "zoo.example.com", "access": "public", "index": True}
assert runner.read("Text\r\n```json\r\n" + json.dumps(asked) + "\r\n```\r\n") == asked and runner.read("nothing") is None and runner.read(None) is None
said = runner.perform(asked, 9, watch=lambda up, others: ({}, None))
assert said["state"] == "done" and len(said["pulls"]) == 2 and "zoo.example.com" in on_main() and last()["state"] == "done", said
assert runner.perform(asked, 10)["state"] == "refused"
said = runner.perform({**asked, "id": "abcd1235", "host": "park.example.com"}, 11, watch=lambda up, others: ({"park.example.com": "it answers 404"}, None))
assert said["state"] == "undone" and "park.example.com" not in on_main() and "zoo.example.com" in on_main(), said
git("fetch", "-q", "origin")
git("checkout", "-qf", "--detach", "origin/develop")
(work / "tests/all.sh").write_text("echo broken >&2; exit 1\n")
git("add", "-A")
git("commit", "-qm", "typed by a person")
git("push", "-q", "origin", "HEAD:develop")
assert "other work" in runner.perform({**asked, "id": "abcd1236", "host": "sea.example.com"}, 12)["summary"]
git("push", "-qf", "origin", "HEAD:main", "HEAD:develop")
said = runner.perform({**asked, "id": "abcd1237", "host": "sea.example.com"}, 13)
assert said["state"] == "refused" and "broken" in said["summary"] and "sea" not in on_main(), said

check_run = runner.run
class Clock:
    now = 0
    def __call__(self): return self.now
    def sleep(self, s): self.now += s
def seen(new, old, up=("n",)):
    c = Clock()
    return runner.watch(list(up), ["o"], c, c.sleep, lambda a: None if new(c.now) else "why", lambda a: old(c.now)), c.now
assert seen(lambda t: t > 60, lambda t: True) == (({}, None), 200)
assert seen(lambda t: True, lambda t: True, ())[1] >= 240  # nothing new to wait for: ArgoCD still needs its time
assert seen(lambda t: False, lambda t: True)[0] == ({"n": "why"}, None)
assert seen(lambda t: True, lambda t: t < 100)[0][1] == "o"

# Somebody else is releasing at the same moment
from types import SimpleNamespace as Said
def github(*answers):
    said, asked = list(answers), []
    def run(*args, ok=True):
        asked.append(args[2])
        code, out = said.pop(0)
        if ok and code:
            raise RuntimeError(out)
        return Said(returncode=code, stdout=out, stderr=out)
    runner.run, runner.time = run, Said(sleep=lambda s: None)
    return asked
asked = github((1, "a pull request already exists: https://x/pull/7"), (0, "https://x/pull/7\n"), (1, "Base branch was modified"), (0, ""))
assert runner.pull("develop", "t", "b", "main") == "https://x/pull/7" and asked == ["create", "list", "merge", "merge"], asked
for answers in ([(1, "no permission")], [(0, "https://x/pull/8"), *[(1, "not mergeable")] * 3]):
    github(*answers)
    try:
        runner.pull("develop", "t", "b", "main")
        sys.exit("it must stop here")
    except RuntimeError:
        pass
# Repairs: the key only presses the button, one repository that cannot start does not stop the others, and no key says how to make it.
import fixes  # noqa: E402
fixes.os.environ.pop("REBUILD_TOKEN", None)
want = {"id": "abcd1239", "kind": "fix", "build": ["mixtape"], "versions": {}}
git("checkout", "-qf", "--detach", "origin/develop")
runner.run, runner.time = check_run, __import__("time")
said = runner.perform(want, 14)
assert said["state"] == "refused" and "no key" in said["summary"], said
fixes.os.environ["REBUILD_TOKEN"] = "k"
c, calls = Clock(), []
def api(*args, env=None):
    calls.append((args[2:], env["GH_TOKEN"]))
    if "tcc" in " ".join(args):
        raise RuntimeError("404")
    if "POST" in args:
        return Said(stdout="")
    app = "mixtape" if "mixtape" in args[2] else "core"
    done = c.now > (60 if app == "mixtape" else 30)
    return Said(stdout=json.dumps({"workflow_runs": [{"id": 1 if c.now == 0 else 2, "status": "completed" if done else "in_progress", "conclusion": "success" if app == "mixtape" else "failure"}]}))
heard = []
assert fixes.build(["core", "mixtape", "tcc"], api, lambda b: heard.append(dict(b)), c, c.sleep) == {"tcc": False, "core": False, "mixtape": True} and len(heard) == 2
assert {token for _, token in calls} == {"k"} and all("actions/workflows/fix.yml" in " ".join(a) for a, _ in calls)
assert [fixes.repository(a) for a in ("bemcasado", "halora", "mixtape")] == ["originlabsbr/bemcasado", "originlabsbr/halora", "mateuseap/mixtape"]
real, fixes.build = fixes.build, lambda apps, run, tell: {a: a == "mixtape" for a in apps}
said = runner.perform({**want, "id": "abcd1240", "build": ["core", "mixtape"]}, 15)
assert said["state"] == "done" and said["summary"] == "Repaired: mixtape" and said["built"] == {"core": False, "mixtape": True} and not said["pulls"], said
assert runner.perform({**want, "id": "abcd1241", "build": ["core"]}, 16)["state"] == "refused"

# The ones that run a fixed image: repaired, moved to the new one, staging before production, and nothing else goes along.
SHA, NEW, W = "a" * 40, "b" * 40, "ghcr.io/originlabsbr/"
trees, main, person = {SHA: (10, "t1")}, [10, SHA, "t1"], [10, SHA, "t1"]  # the runs that published each commit, the newest one of main, and the newest that a person released
def actions(*args, ok=True, env=None):
    if args[:2] != ("gh", "api") or "originlabsbr" not in args[-1]:
        return check_run(*args, ok=ok)
    assert env["GH_TOKEN"] == "org", "each owner has a key of its own"
    which = re.search(r"head_sha=(\w+)", args[-1])
    id, sha, tree = (*(trees.get(which[1], (0,))[:1]), which[1], trees.get(which[1], (0, ""))[1]) if which else person if "event=push" in args[-1] else main
    return Said(stdout=json.dumps({"workflow_runs": [{"id": id, "head_sha": sha, "head_commit": {"tree_id": tree}}] if id else []}))
def pin(**tags):
    git("fetch", "-q", "origin")
    git("checkout", "-qf", "--detach", "origin/develop")
    (work / "tests/all.sh").write_text("exit 0\n")  # it was broken on purpose
    for app, tag in tags.items():
        fixes.move(work, app.replace("_", "-"), tag)
    if git("status", "--porcelain"):
        git("commit", "-qam", "chore: pin")
        git("push", "-qf", "origin", "HEAD:main", "HEAD:develop")
well = lambda up, others: ({}, None)
def pinned():
    git("fetch", "-q", "origin")
    git("checkout", "-qf", "--detach", "origin/main")
    return fixes.pins(work)
def repaired(apps, run, tell):
    main[0] += 1
    main[1:] = [NEW, "t2"]
    trees[NEW] = (main[0], "t2")
    return dict.fromkeys(apps, True)
fixes.os.environ["REBUILD_TOKEN_ORIGINLABS"], runner.run, fixes.build = "org", actions, repaired
pin(halora=SHA, capoaberto=SHA, capoaberto_staging=SHA)
said = runner.perform({**want, "id": "abcd1250", "build": ["halora"], "promote": []}, 20, watch=well)
assert said["state"] == "done" and pinned()["halora"] == f"{NEW}-11" and pinned()["capoaberto"] == SHA and "deploy the repaired halora" in said["summary"] and len(said["pulls"]) == 2, said
said = runner.perform({**want, "id": "abcd1249", "build": ["halora"]}, 20, watch=lambda up, others: ({}, "designsystem.lab.mateuseap.com/"))
assert said["state"] == "undone" and pinned()["halora"] == f"{NEW}-11", said
said = runner.perform({**want, "id": "abcd1248", "build": ["halora"]}, 20, watch=well)
assert said["state"] == "done" and pinned()["halora"] == f"{NEW}-13", "after an undo it can be asked for again"
main[:] = [11, SHA, "t1"]
said = runner.perform({**want, "id": "abcd1251", "build": ["capoaberto-staging"]}, 21, watch=well)
now = pinned()
assert said["state"] == "done" and now["capoaberto-staging"] == f"{NEW}-12" and now["capoaberto"] == SHA, said
assert (work / "apps/capoaberto-staging/api.yaml").read_text().count(f"{W}capoaberto-api:{NEW}-12") == 2, "the one that migrates goes with the one that answers"
said = runner.perform({**want, "id": "abcd1252", "build": [], "promote": ["capoaberto"]}, 22, watch=lambda up, others: ({}, "capoaberto.com.br/"))
assert said["state"] == "undone" and pinned()["capoaberto"] == SHA and pinned()["capoaberto-staging"] == f"{NEW}-12", said
said = runner.perform({**want, "id": "abcd1253", "build": [], "promote": ["capoaberto"]}, 23, watch=well)
assert said["state"] == "done" and pinned()["capoaberto"] == f"{NEW}-12", said
def stays(words, id, **asked):
    before, said = pinned(), runner.perform({**want, "id": id, "build": [], **asked}, 24, watch=well)
    assert said["state"] == "refused" and words in said["summary"] and pinned() == before, said
stays("no repaired version", "abcd1254", promote=["capoaberto"])  # it has it already
stays("does not come after", "abcd1255", promote=["halora"])
stays("only receives", "abcd1256", build=["capoaberto"])
trees["c" * 40] = (99, "t3")
person[:] = [99, "c" * 40, "t3"]
pin(capoaberto="c" * 40)
stays("something newer", "abcd1257", promote=["capoaberto"])
stays("capoaberto-staging does not run what is in the main branch", "abcd1258", build=["capoaberto-staging"])
pin(capoaberto=f"{NEW}-12", capoaberto_staging="c" * 40)
stays("capoaberto does not run what is in the main branch", "abcd1247", build=["capoaberto-staging"])
person[:] = [10, SHA, "t1"]
pin(capoaberto=f"{NEW}-12", capoaberto_staging=f"{NEW}-15")
assert fixes.promoted("capoaberto", fixes.pins(work), actions) == (f"{NEW}-15", None), "the same code, with an image built again"
fixes.build = lambda apps, run, tell: dict.fromkeys(apps, True)
stays("None of the repairs worked", "abcd1259", build=["capoaberto-staging"])  # it says yes, and published nothing
def expired(*args, ok=True, env=None):
    raise RuntimeError("gh: Bad credentials (HTTP 401)")
try:
    fixes.published("halora", expired, "branch=main")
    sys.exit("an old key has to say so")
except fixes.NoKey:
    pass
runner.run, fixes.build = check_run, real

# An update that brings more known vulnerabilities than what runs is refused, also when it was asked for.
import images  # noqa: E402
images.asked = lambda id, version=None: [f"nginx:{version or '1.0.0'}"]
images.last_book = lambda: {"nginx:1.0.0": {"id": "nginx", "runs": True, "given": "ghcr.io/mateuseap/safe:nginx@sha256:aa", "after": [0, 1], "left": []}, "nginx:2.0.0": {"id": "nginx", "given": None, "after": [1, 0], "left": [{"id": "CVE-1"}]}, "nginx:2.0.1": {"id": "nginx", "given": None, "after": [0, 1], "left": []}}
runner.check.last_report, changed = lambda: {"nginx": {"name": "nginx"}}, []
newest = lambda version: setattr(runner.check, "look", lambda key, before, hurry: ({"id": key, "name": "nginx", "newest": version, "state": "ready", "asks": [f"nginx:{version}"]}, lambda: changed.append(version)))
newest("2.0.0")
for request, words in (({}, "Nothing was chosen"), ({"versions": {"../x": "1"}}, "not updated from here"), ({"versions": {"nginx": "2.0.0"}}, "more known vulnerabilities")):
    try:
        runner.update(request)
    except Exception as e:  # its own No, from the copy
        assert type(e).__name__ == "No" and words in str(e), e
    else:
        sys.exit(f"{request} was accepted")
newest("2.0.1")
assert runner.update({"versions": {"nginx": "2.0.1"}})["title"] == "update nginx 2.0.1" and changed == ["2.0.1"]
print("ok, with GitHub")
