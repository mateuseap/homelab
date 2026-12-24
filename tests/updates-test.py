"""Checks updates/ without the network. Usage: python3 tests/updates-test.py"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent.parent / "updates"))
import check  # noqa: E402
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
print("updates: all checks passed")
