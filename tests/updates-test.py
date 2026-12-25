"""Checks updates/ without the network. Usage: python3 tests/updates-test.py"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent.parent / "updates"))
import check  # noqa: E402
import images  # noqa: E402
import release  # noqa: E402

D = "@sha256:" + "a" * 64
swap = lambda image, text: check.pin_of(image).sub(r"\g<1>:NEW", text)
assert swap("docker.io/library/postgres", f"image: postgres:16.1-alpine{D}\nurl: postgres:5432") == "image: postgres:NEW\nurl: postgres:5432"
assert swap("docker.io/curlimages/curl", "- image: curlimages/curl:8.1.0") == "- image: curlimages/curl:NEW"
assert swap("docker.io/jellyfin/jellyfin", f"A=1\nJELLYFIN=docker.io/jellyfin/jellyfin:12.4{D}\n") == "A=1\nJELLYFIN=docker.io/jellyfin/jellyfin:NEW\n"
assert swap("ghcr.io/home-operations/radarr", "image: evil.io/home-operations/radarr:1") == "image: evil.io/home-operations/radarr:1"
assert check.chart_pin("loki").sub(r"\g<1>2", "chart: loki\n      targetRevision: 1.0.1\n") == "chart: loki\n      targetRevision: 2\n"
assert check.order("v1.10.2") > check.order("v1.9") and check.plain("5.3.1_v2.1.3-ls495") == "5.3.1" and check.plain("v3.5.2") == "3.5.2"

# Every app has one exact version in the repository, images with their digest
for key, (_, _, image, tag, _) in check.IMAGES.items():
    assert check.re.fullmatch(tag, check.pinned(check.pin_of(image), check.files("image"))), key
    assert all("@sha256:" in m[0] for f in check.files("image") for m in check.pin_of(image).finditer(f.read_text())), key
for _, _, _, chart, _ in check.CHARTS.values():
    assert check.pinned(check.chart_pin(chart), check.files("chart"))

# Only updates go out by themselves
line = "abc1234 Merge pull request #7 from mateuseap/"
assert release.merged(line + "update/radarr") == [("abc1234", "7", "radarr")] and release.merged("") == []
assert release.merged(line + "update/radarr\n" + line + "feature/x") is None and release.merged("abc1234 fix: typed on develop") is None

# A restart is forgiven, an address that stays down is not
class Clock:
    now = 0
    def __call__(self): return self.now
    def sleep(self, s): self.now += s
c = Clock()
assert release.broken(["a", "b"], c, c.sleep, lambda a: a == "a" or not 200 < c.now < 380) is None
c = Clock()
assert release.broken(["a", "b"], c, c.sleep, lambda a: a == "a" or c.now < 200) == "b" and c.now < 480
# What a manifest asks for, also through an argument, and never what only looks like an image
text = """
      - image: "quay.io/a/b:v1.2"
        image: redis:7@sha256:00
        imagePullPolicy: Always
        args: [x]
        - --prometheus-config-reloader=quay.io/p/r:v0.96.0
        - --prometheus-default-base-image=quay.io/p/p
"""
assert images.named(text) == ["quay.io/a/b:v1.2", "redis:7@sha256:00", "quay.io/p/r:v0.96.0"]
assert images.key("quay.io/a/b:v1@sha256:00") == "quay.io_a_b_v1_sha256_00" and images.short("docker.io/library/redis:7@sha256:00") == "redis:7"

# An update goes in only when it is not worse than what runs, repaired
seen = lambda critical, high, **more: {"after": [critical, high], "left": [{"id": f"CVE-{high}"}], "id": "nginx", "runs": True, "given": None, **more}
images.asked, real = lambda id, version=None: ["now"], images.asked
item = {"id": "nginx", "state": "ready"}
for now, then, state in (((0, 2), (0, 2), "ready"), ((1, 0), (0, 9), "ready"), ((0, 2), (0, 3), "held"), ((0, 9), (1, 0), "held")):
    assert images.gate(item, ["new"], {"now": seen(*now), "new": seen(*then)})["state"] == state, (now, then)
assert images.gate(item, ["new"], {"now": seen(0, 0)})["state"] == "reading" and images.gate({**item, "state": "hand"}, ["new"], {"now": seen(0, 0), "new": seen(1, 0)}) == {"id": "nginx", "state": "hand", "worse": True, "left": ["CVE-0"], "safety": {"now": [0, 0], "then": [1, 0]}}
images.asked = real

# The version with the fix: the smallest that fixes all, in the same major version when there is one
import safe  # noqa: E402
v = lambda has, fixed, **more: {"id": fixed, "level": "high", "name": "x", "has": has, "fixed": fixed, "kind": "gobinary", "path": "app", **more}
assert safe.upto([v("1.2.0", "1.2.5, 2.0.1"), v("1.2.0", "1.3.1")]) == "1.3.1" and safe.upto([v("1.2.0", "2.0.1")]) == "2.0.1" and safe.upto([v("1.2.0", "")]) is None and safe.upto([v("1.2.0", "1.84.0-dev.0, 1.83.2")]) == "1.83.2"
assert safe.upto([v("1.82.0", "1.83.1"), v("1.82.0", "1.82.2, 1.83.2, 1.85.0-dev.0.1")]) == "1.83.2"
assert safe.count([v("1", "2"), v("1", "2", path="other"), v("1", "3", level="critical")]) == [1, 1]
real, safe.sh = safe.sh, lambda *args, **more: "go1.27.5\n"
assert [safe.go_for(*a) for a in (("1.26", None), ("1.27", "glibc"), ("1.25", None), ("", None))] == ["golang:1.26-alpine", "golang:1.27-bookworm", "golang:alpine", "golang:alpine"], "a program keeps the Go of its project while that one is repaired"
# git-lfs does not say the name of its module, and every library looked like a part of it
real = safe.program, safe.go_for
for module, name, wanted in (("", "golang.org/x/net", True), ("github.com/a/b", "golang.org/x/net", True), ("github.com/a/b", "github.com/a/b/v3", False)):
    safe.program = lambda *_, m=module: {"repo": "a/b", "ref": "x", "tag": "v1.0.0", "dir": "", "package": ".", "module": m, "flags": "", "tags": "", "prep": "", "go": "1.27", "node": None, "make": None, "keep": None, "cgo": None}
    safe.go_for = lambda *_: "golang:alpine"
    stages, _ = safe.go_programs("x", [{"path": "bin/p", "name": name, "has": "v0.1.0", "fixed": "0.2.0"}], None)
    assert (f"-require={name}@v0.2.0" in "\n".join(stages)) == wanted, (module, name)
safe.program, safe.go_for = real
safe.sh = real
for path in ("", "/", "*", "usr"):
    try:
        safe.rm(path)
        sys.exit(f"it would delete {path!r}")
    except AssertionError:
        pass
print("updates: all checks passed")
