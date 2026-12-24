"""What a task accepts. Checked twice with this same file: here, to answer the page, and by the agent on the host, which trusts nobody."""
import re

class Bad(ValueError):
    """What was sent is not acceptable. The text is shown."""

def clean(fields, given):
    """The values of a task, each inside the limits the agent declared."""
    if not isinstance(given, dict) or set(given) - {f["id"] for f in fields}:
        raise Bad("There is a field this task does not have.")
    out = {}
    for f in fields:
        value, name = given.get(f["id"], f.get("default")), f.get("label", f["id"])
        if f["type"] == "number":
            if isinstance(value, bool) or not isinstance(value, int) or not f["min"] <= value <= f["max"]:
                raise Bad(f"{name} goes from {f['min']} to {f['max']}.")
        elif f["type"] == "switch":
            if not isinstance(value, bool):
                raise Bad(f"{name} is on or off.")
        elif f["type"] == "choice":
            if value not in [o["id"] for o in f["options"]]:
                raise Bad(f"{name} is not one of the options.")
        elif not isinstance(value, str) or not re.fullmatch(f["pattern"], value):
            raise Bad(f.get("hint") or f"{name} is not valid.")
        out[f["id"]] = value
    return out
