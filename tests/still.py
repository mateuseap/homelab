"""A copy of this repository in which what Core may change is as it was on 2026-12-24, so that no request can break the tests."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def copy():
    at = Path(tempfile.mkdtemp())
    for name in subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines():
        if (ROOT / name).is_file() and not name.endswith((".png", ".jpg", ".webp")):
            (at / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, at / name)
    for made in at.glob("apps/*/app.yaml"):
        shutil.rmtree(made.parent)
    for added in at.glob("apps/*/domains.yaml"):
        added.unlink()
    readme = at / "README.md"
    readme.write_text(re.sub(r"(<!-- made-by-core -->\n).*?(<!-- /made-by-core -->)", r"\1\2", readme.read_text(), flags=re.S))
    shutil.copytree(ROOT / "tests/fixture", at, dirs_exist_ok=True)
    return at
