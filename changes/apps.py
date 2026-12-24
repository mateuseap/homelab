"""Creates, configures and removes an app made from a template. One file per app, turned into what runs by charts/app."""
import json

from domains import gate, google_step, owner, valid
from tree import No, chart_app, dump, load, write_app

STACKS = {"site": "Site", "app": "Full app", "api": "API"}
FIELDS = ("name", "title", "about", "stack", "database", "host", "access", "index", "size", "private", "landing")

def listed(tree):
    return [load(tree.read(p)) for p in tree.files("apps/*/app.yaml")]

def tell(tree):
    """The places that list the apps: the README, and the landing page, which reads a file."""
    apps = sorted(listed(tree), key=lambda a: a["name"])
    main = lambda a: next((h["host"] for h in a["hosts"] if not h.get("to")), None)
    text = tree.read("README.md")
    start, end = "<!-- made-by-core -->", "<!-- /made-by-core -->"
    if start in text:
        table = "".join(f"| **{a['title']}** | {a['about']}" + (f" ([{main(a)}](https://{main(a)}))" if main(a) else "") + " |\n" for a in apps)
        table = f"\n### Created from Core\n\n| App | Purpose |\n|-----|---------|\n{table}\n" if apps else "\n"
        tree.write("README.md", text[:text.index(start) + len(start)] + table + text[text.index(end):])
    shown = [{"name": a["name"], "title": a["title"], "about": a["about"], "url": f"https://{main(a)}", "repo": None if a.get("private") else a["image"].replace("ghcr.io/", "https://github.com/")} for a in apps if a.get("landing") and main(a) and a["running"]]
    tree.write("apps/landing/projects.yaml", "# The apps created from Core that asked to be on the landing page. Written by changes/apps.py.\n" + dump(
        {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "projects", "namespace": "landing"}, "data": {"projects.json": json.dumps(shown, ensure_ascii=False)}}))

def create(tree, r):
    name, host = r["name"], valid(r["host"])
    if tree.files(f"apps/{name}/*") or tree.files(f"argocd/app-{name}.yaml", f"argocd/platform-{name}.yaml") or f"\n  name: {name}\n" in (tree.read("platform/config/namespaces.yaml") or ""):
        raise No(f"There is already an app called {name}.")
    if taken := owner(tree, host):
        raise No(f"{host} already opens {taken}.")
    if r["stack"] not in STACKS:
        raise No("This kind of app does not exist.")
    if r["database"] and r["stack"] == "site":
        raise No("A site has no server of its own to talk to a database.")
    app = {"name": name, "title": r["title"], "about": r["about"], "stack": r["stack"], "image": f"ghcr.io/mateuseap/{name}", "private": r["private"], "running": True, "size": r["size"], "database": r["database"],
           "landing": r["landing"] and r["access"] == "public", "hosts": [{"host": host, "access": r["access"], "index": r["index"]}]}
    if r.get("sealed"):
        app["sealed"] = r["sealed"]
    if r.get("pull"):
        app["pull"] = r["pull"]
    write_app(tree, app)
    if r["access"] == "google":
        gate(tree, host, name, True)
    tell(tree)
    return {"title": f"create {name}", "notes": [], "steps": [google_step(host)] if r["access"] == "google" else [], "host": host, "up": [host]}

def known(tree, name):
    app = chart_app(tree, name)
    if not app:
        raise No("Only the apps created from Core can be changed here. The others have manifests of their own.")
    return app

def configure(tree, r):
    app = known(tree, r["name"])
    before = dict(app)
    app |= {k: r[k] for k in ("title", "about", "size", "running", "landing") if k in r}
    if app == before:
        raise No("It is already like this.")
    write_app(tree, app)
    tell(tree)
    stopped = before["running"] and not app["running"]
    main = [h["host"] for h in app["hosts"]]
    return {"title": f"turn {'off' if stopped else 'on'} {app['name']}" if before["running"] != app["running"] else f"change {app['name']}", "notes": ["It stops answering, and keeps its data. It can be turned on again."] if stopped else [], "steps": [], "host": main[0] if main else None, "up": [] if not app["running"] else main, "down": main if stopped else []}

def remove(tree, r):
    app = known(tree, r["name"])
    if app["running"]:
        raise No("Turn it off first, and leave it off until you are sure that nobody misses it.")
    for path in tree.files(f"apps/{app['name']}/*"):
        tree.write(path, None)
    for h in app["hosts"]:
        if h.get("access") == "google":
            gate(tree, h["host"], app["name"], False)
    tell(tree)
    return {"title": f"remove {app['name']}", "notes": ["The app, its settings and its data leave the server." + (" A last copy of the database is kept with the backups for 90 days." if app.get("database") else ""), "The repository on GitHub stays. Archive it there if you want."],
            "steps": [], "host": None, "up": [], "down": [h["host"] for h in app["hosts"]], "destroys": app["name"]}

KINDS = {"app-create": create, "app-settings": configure, "app-remove": remove}
