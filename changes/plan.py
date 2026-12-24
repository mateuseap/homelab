"""What a request would change. The agent asks to show it, and the workflow asks again to do it.

    python3 changes/plan.py <repository> < request.json
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import apps  # noqa: E402
import domains  # noqa: E402
import policy  # noqa: E402
from tree import No, Tree  # noqa: E402

KINDS = domains.KINDS | apps.KINDS | policy.KINDS
# A request never touches the code of the agent, the workflows, the chart, or the rules of the platform.
MAY = re.compile(r"(apps/[a-z0-9-]+/[\w.-]+\.yaml|platform/sso/hosts\.(json|yaml)|platform/sso/gate\.yaml|platform/(config|monitoring)/[\w-]+\.yaml|README\.md|docs/networking\.md|updates/(release\.py|policy\.json))")

NAME = re.compile(r"[a-z0-9][a-z0-9-]{1,28}[a-z0-9]")

def plan(root, request):
    """(the tree with the changes, what it means)"""
    if request.get("kind") not in KINDS:
        raise No("I do not know how to do this.")
    if not all(NAME.fullmatch(str(request.get(k, "none"))) for k in ("app", "name")):
        raise No("This is not the name of an app. It has 3 to 30 small letters, numbers and hyphens, and starts with a letter.")
    tree = Tree(root)
    try:
        said = KINDS[request["kind"]](tree, request)
    except (KeyError, TypeError) as e:
        raise No(f"The request is not complete: {e}") from None
    outside = [path for path, *_ in tree.changes() if not MAY.fullmatch(path)]
    if outside:
        raise No(f"This would change {', '.join(outside)}, and a request may not.")
    return tree, {"steps": [], "notes": [], "up": [], "down": [], **said, "files": [{"path": p, "how": "new" if b is None else "removed" if a is None else "changed"} for p, b, a in tree.changes()]}

if __name__ == "__main__":
    try:
        tree, said = plan(sys.argv[1], json.load(sys.stdin))
        print(json.dumps({**said, "diff": tree.diff()}, indent=1))
    except No as e:
        sys.exit(str(e))
