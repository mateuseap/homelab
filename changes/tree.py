"""The repository as something to change on paper first: every edit is kept in memory until `save`."""
import difflib
import re
from pathlib import Path

import yaml

class No(Exception):
    """The request cannot be done. The text is what the person reads."""

class Tree:
    def __init__(self, root):
        self.root, self.new = Path(root), {}

    def read(self, path):
        if path in self.new:
            return self.new[path]
        file = self.root / path
        return file.read_text() if file.is_file() else None

    def write(self, path, text):
        """None removes the file."""
        self.new[path] = text

    def files(self, *globs):
        found = {str(p.relative_to(self.root)) for g in globs for p in self.root.glob(g) if p.is_file()}
        found |= {p for p in self.new if any(Path(p).match(g) for g in globs)}
        return sorted(p for p in found if self.read(p) is not None)

    def changes(self):
        """(path, before, after) of what is different."""
        out = []
        for path, after in sorted(self.new.items()):
            file = self.root / path
            before = file.read_text() if file.is_file() else None
            if before != after:
                out.append((path, before, after))
        return out

    def diff(self):
        return "".join("".join(difflib.unified_diff((before or "").splitlines(True), (after or "").splitlines(True), f"a/{path}" if before is not None else "/dev/null", f"b/{path}" if after is not None else "/dev/null", n=2))
                       for path, before, after in self.changes())

    def save(self):
        for path, _, after in self.changes():
            file = self.root / path
            if after is None:
                file.unlink()
            else:
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(after)

def split(text):
    """The documents of a YAML file as they are written, comments included."""
    return [d for d in re.split(r"(?m)^---[ \t]*\n", text or "") if d.strip()]

def join(docs):
    return "---\n".join(d if d.endswith("\n") else d + "\n" for d in docs)

def load(doc):
    try:
        return yaml.safe_load(doc) or {}
    except yaml.YAMLError as e:
        raise No(f"A manifest cannot be read: {e}") from None

class Dumper(yaml.SafeDumper):
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)

def dump(*docs):
    return "---\n".join(yaml.dump(d, Dumper=Dumper, sort_keys=False, width=200, allow_unicode=True) for d in docs)

def chart_app(tree, app):
    """The definition of an app that Core created, or None for the ones with manifests of their own."""
    text = tree.read(f"apps/{app}/app.yaml")
    return load(text) if text else None

def write_app(tree, app):
    tree.write(f"apps/{app['name']}/app.yaml", "# Created from Core. charts/app turns it into what runs, and checks every field.\n" + dump(app))
