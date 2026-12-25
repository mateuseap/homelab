"""Which updates are merged without asking. Read by updates/check.py."""
import json

from tree import No

LEVELS = {"never": "ask me about every update", "fixes": "apply fixes alone, such as 1.4.2 to 1.4.3", "all": "apply every update that passes the tests"}

def updates(tree, r):
    if r["level"] not in LEVELS:
        raise No("This policy does not exist.")
    text = json.dumps({"automatic": r["level"]}) + "\n"
    if tree.read("updates/policy.json") == text:
        raise No("It is already like this.")
    tree.write("updates/policy.json", text)
    return {"title": LEVELS[r["level"]], "notes": ["Nothing that has more known vulnerabilities than what runs here goes in. A new version rests for three days, is tested against the settings here, and is undone if an address stops answering." if r["level"] != "never" else "New versions still appear as pull requests, and wait for you."]}

KINDS = {"update-policy": updates}
