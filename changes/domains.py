"""Adds, moves, removes and configures the address of an app.

Two different questions, never mixed: who may open it (anyone, or only who I let in with Google), and whether
search engines are asked to stay out. The second one hides nothing.
"""
import json
import re

from tree import No, chart_app, dump, join, load, split, write_app

LAB = "lab.mateuseap.com"
HOST = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}")
WAYS = "traefik.ingress.kubernetes.io/router.middlewares"
GATE = "sso-google@kubernetescrd"
# Their sign-in is registered at Google, or in themselves, under the address they have.
FIXED = {"core": "Core itself lives here.", "drop": "Its sign-in and the access list know it by this address, and it has to stay open to who receives.", "licitacao-na-mao": "Its sign-in, its access and the calendars of who uses it know it by this address.", "halden": "The passkeys of the devices are tied to this address.", "9router": "Claude Code and the summaries call it by this address.", "media": "The streaming apps have routes of their own, tied to their sign-in.",
         "argocd": "Its sign-in is registered at Google with this address.", "monitoring": "Grafana's sign-in is registered at Google with this address."}
MENTIONS = ("apps/**/*.yaml", "platform/**/*.yaml", "updates/release.py", "README.md", "docs/networking.md", "projects/*.json")

def valid(host):
    host = str(host).strip().lower().rstrip(".")
    if not HOST.fullmatch(host):
        raise No("This is not a valid address. It looks like app.example.com, without https:// or paths.")
    if host.endswith("." + LAB) and host.count(".") != LAB.count(".") + 1:
        raise No(f"Only one name goes before .{LAB}.")
    if host == LAB or host == "mateuseap.com":
        raise No("This address belongs to something else.")
    return host

def slug(host):
    return re.sub(r"[^a-z0-9]+", "-", host.removesuffix("." + LAB)).strip("-")[:50]

def whole(host):
    """The host and nothing longer: `a.example.com` does not match inside `b.a.example.com`."""
    return re.compile(rf"(?<![\w.-]){re.escape(host)}(?![\w-]|\.\w)")

def ingresses(tree, app):
    """[(file, position in it, text, parsed)] of the app's Ingresses."""
    return [(path, n, doc, parsed) for path in tree.files(f"apps/{app}/*.yaml") for n, doc in enumerate(split(tree.read(path))) if (parsed := load(doc)).get("kind") == "Ingress"]

def hosts(ingress):
    return [r["host"] for r in ingress["spec"].get("rules", []) if r.get("host")]

def ways(ingress):
    return [w for w in ingress["metadata"].get("annotations", {}).get(WAYS, "").split(",") if w]

def moves_away(tree, app, ingress):
    """Whether this address only sends the visitor to another one."""
    names = {w.split("@")[0] for w in ways(ingress)}
    for path in tree.files(f"apps/{app}/*.yaml"):
        for doc in split(tree.read(path)):
            m = load(doc)
            if m.get("kind") == "Middleware" and f"{m['metadata'].get('namespace', app)}-{m['metadata']['name']}" in names and "redirectRegex" in m["spec"]:
                return True
    return False

def owner(tree, host):
    for path in tree.files("apps/*/app.yaml"):
        if any(h["host"] == host for h in load(tree.read(path))["hosts"]):
            return path.split("/")[1]
    for path in tree.files("apps/*/*.yaml", "platform/config/*.yaml"):
        for doc in split(tree.read(path)):
            if "kind: Ingress" in doc and whole(host).search(doc):
                parsed = load(doc)
                named = hosts(parsed) if parsed["kind"] == "Ingress" else re.findall(r"Host\(`([^`]+)`\)", doc)
                if host in named:
                    return path.split("/")[1] if path.startswith("apps/") else parsed["metadata"]["namespace"]
    return None

def editable(tree, app):
    if app in FIXED:
        raise No(FIXED[app])
    if chart_app(tree, app):
        return
    if not tree.files(f"argocd/app-{app}.yaml"):
        raise No("This app is not in the repository.")
    if tree.files(f"apps/{app}/kustomization.yaml"):
        raise No("This app has routes of its own. Change it by hand.")

def namespace(tree, app):
    return load(tree.read(f"argocd/app-{app}.yaml"))["spec"]["destination"]["namespace"]

def put(tree, app, docs):
    """Appends to the file that this module writes for each app."""
    path = f"apps/{app}/domains.yaml"
    kept = split(tree.read(path) or "# Addresses added from Core. See changes/domains.py.\n")
    tree.write(path, join(([kept[0]] if kept and "kind:" not in kept[0] else []) + [d for d in kept if "kind:" in d] + [dump(d) for d in docs]).replace("changes/domains.py.\n---\n", "changes/domains.py.\n", 1))

def middleware(ns, name, spec):
    return {"apiVersion": "traefik.io/v1alpha1", "kind": "Middleware", "metadata": {"name": name, "namespace": ns}, "spec": spec}

def has(tree, app, name):
    return any(load(d).get("kind") == "Middleware" and load(d)["metadata"]["name"] == name for p in tree.files(f"apps/{app}/*.yaml") for d in split(tree.read(p)))

def service(tree, app):
    """What an address of this app opens when it has none to copy: its only Service, or the one people see."""
    found = {}
    for path in tree.files(f"apps/{app}/*.yaml"):
        for d in map(load, split(tree.read(path))):
            if d.get("kind") == "Service" and d["spec"].get("clusterIP") != "None":
                found[d["metadata"]["name"]] = d["spec"]["ports"][0]["port"]
    for name in ("web", "client", app, "server", "api"):
        if name in found:
            return name, found[name]
    if len(found) == 1:
        return next(iter(found.items()))
    raise No("I could not tell which service of this app people should see.")

def wanted_ways(tree, app, ns, base, access, index, extra):
    """The middlewares of an address: who may enter comes first, then what the app needs. `extra` receives what has to be created."""
    out = [GATE] if access == "google" else []
    if not index:
        if not has(tree, app, "no-index") and not any(e["metadata"]["name"] == "no-index" for e in extra):
            extra.append(middleware(ns, "no-index", {"headers": {"customResponseHeaders": {"X-Robots-Tag": "noindex, nofollow"}}}))
        out.append(f"{ns}-no-index@kubernetescrd")
    return out + [w for w in base if w != GATE and not w.endswith("no-index@kubernetescrd")]

def new_ingress(name, ns, host, paths, through):
    return {"apiVersion": "networking.k8s.io/v1", "kind": "Ingress",
            "metadata": {"name": name, "namespace": ns, "annotations": {"cert-manager.io/cluster-issuer": "letsencrypt-prod", **({WAYS: ",".join(through)} if through else {})}},
            "spec": {"ingressClassName": "traefik", "rules": [{"host": host, "http": {"paths": paths}}], "tls": [{"hosts": [host], "secretName": f"{slug(host)}-tls"}]}}

def gate(tree, host, app, on):
    """Tells the Google gate about a host: its way back from Google, and which app it is in the list of who may open what."""
    path = "platform/sso/hosts.json"
    listed = json.loads(tree.read(path) or "{}")
    listed.pop(host, None)
    if on:
        listed[host] = app
    tree.write(path, json.dumps(dict(sorted(listed.items())), indent=2) + "\n")
    rules = " || ".join(f"Host(`{h}`)" for h in sorted(listed)) or "Host(`nothing.invalid`)"
    tree.write("platform/sso/hosts.yaml", "# The way back from Google of the addresses in hosts.json. Written by changes/domains.py.\n" + dump(
        {"apiVersion": "traefik.io/v1alpha1", "kind": "IngressRoute", "metadata": {"name": "more-hosts"}, "spec": {"entryPoints": ["websecure"], "tls": {}, "routes": [
            {"kind": "Rule", "match": f"({rules}) && PathPrefix(`/oauth2/`)", "priority": 1000, "services": [{"name": "oauth2-proxy", "port": 4180}]}]}}))

def google_step(host):
    return {"for": "google", "text": "Add this address to the authorised redirect URIs of the Google client, or the sign-in will be refused", "copy": f"https://{host}/oauth2/callback", "url": "https://console.cloud.google.com/auth/clients"}

def names_itself(tree, app, host):
    """Where the app's own settings mention one of its addresses."""
    return [path for path in tree.files(f"apps/{app}/*.yaml") for d in map(load, split(tree.read(path))) if d.get("kind") in ("Deployment", "StatefulSet", "ConfigMap") and whole(host).search(str(d))]

def add(tree, r):
    app, host = r["app"], valid(r["host"])
    editable(tree, app)
    if taken := owner(tree, host):
        raise No(f"{host} already opens {taken}.")
    if r["access"] not in ("public", "google") or not isinstance(r["index"], bool):
        raise No("Who may open it is not valid.")
    gated = {"title": f"open {app} at {host}", "notes": [], "steps": [google_step(host)] if r["access"] == "google" else [], "host": host, "up": [host]}
    if mine := chart_app(tree, app):
        mine["hosts"].append({"host": host, "access": r["access"], "index": r["index"]})
        write_app(tree, mine)
        gate(tree, host, app, r["access"] == "google")
        return gated
    ns, extra, notes = namespace(tree, app), [], []
    mine = [i for i in ingresses(tree, app) if not moves_away(tree, app, i[3])]
    first = hosts(mine[0][3])[0] if mine else None
    if first:
        copies = [p for *_, p in mine if first in hosts(p)]
        docs = [new_ingress(slug(host) + ("" if n == 0 else f"-{n + 1}"), ns, host, next(x for x in p["spec"]["rules"] if x["host"] == first)["http"]["paths"], wanted_ways(tree, app, ns, ways(p), r["access"], r["index"], extra)) for n, p in enumerate(copies)]
        if where := names_itself(tree, app, first):
            notes.append(f"The app has {first} in its own settings ({', '.join(sorted(set(where)))}), so it may refuse visitors who come through another address. Test the sign-in after.")
    else:
        name, port = service(tree, app)
        docs = [new_ingress(slug(host), ns, host, [{"path": "/", "pathType": "Prefix", "backend": {"service": {"name": name, "port": {"number": port}}}}], wanted_ways(tree, app, ns, [], r["access"], r["index"], extra))]
    put(tree, app, extra + docs)
    if r["access"] == "google":
        gate(tree, host, app, True)
    return {**gated, "notes": notes}

def drop(tree, app, host):
    """Takes the documents of a host out."""
    gone = []
    if mine := chart_app(tree, app):
        gone = [h for h in mine["hosts"] if h["host"] == host]
        mine["hosts"] = [h for h in mine["hosts"] if h["host"] != host and h.get("to") != host]
        write_app(tree, mine)
    for path in tree.files(f"apps/{app}/*.yaml"):
        docs, kept = split(tree.read(path)), []
        for doc in docs:
            p = load(doc)
            if p.get("kind") == "Ingress" and host in hosts(p):
                if len(set(hosts(p))) > 1:
                    raise No(f"{path} declares several addresses together. Change it by hand.")
                gone.append(p)
            else:
                kept.append(doc)
        if len(kept) != len(docs):
            tree.write(path, join(kept) if any(load(d) for d in kept) else None)
    if not gone:
        raise No(f"{host} does not belong to {app}.")
    gate_listed = tree.read("platform/sso/hosts.json") or "{}"
    if f'"{host}"' in gate_listed:
        gate(tree, host, app, False)

def remove(tree, r):
    app, host = r["app"], valid(r["host"])
    editable(tree, app)
    drop(tree, app, host)
    left = sorted({h for *_, p in ingresses(tree, app) for h in hosts(p)} | {h["host"] for h in (chart_app(tree, app) or {"hosts": []})["hosts"]})
    notes = [f"{app} keeps running and still opens at {', '.join(left)}." if left else f"{app} keeps running, but only the other apps of the server can reach it."]
    if whole(host).search(tree.read("updates/release.py") or ""):
        tree.write("updates/release.py", re.sub(rf'\s*"{re.escape(host)}/[^"]*": \d+,', "", tree.read("updates/release.py")))
    where = [p for p in tree.files(*MENTIONS) if whole(host).search(tree.read(p))]
    if where:
        notes.append(f"Still mentioned in {', '.join(where)}.")
    return {"title": f"close {host}", "notes": notes, "steps": [] if host.endswith("." + LAB) else [{"for": "dns", "text": f"You can now delete the DNS record of {host} at the registrar"}], "host": host, "down": [host], "private": not left}

def rename(tree, r):
    app, old, new = r["app"], valid(r["host"]), valid(r["to"])
    editable(tree, app)
    if taken := owner(tree, new):
        raise No(f"{new} already opens {taken}.")
    if mine := chart_app(tree, app):
        entry = next((h for h in mine["hosts"] if h["host"] == old), None)
        if not entry:
            raise No(f"{old} does not belong to {app}.")
        at = mine["hosts"].index(entry)
        mine["hosts"][at] = {**entry, "host": new}
        for h in mine["hosts"]:
            if h.get("to") == old:
                h["to"] = new
        if r["redirect"]:
            mine["hosts"].append({"host": old, "to": new})
        write_app(tree, mine)
        gated = entry.get("access") == "google"
        gate(tree, old, app, False)
        gate(tree, new, app, gated)
        return {"title": f"move {app} from {old} to {new}", "notes": [f"Whoever opens {old} is sent to {new}." if r["redirect"] else f"{old} stops answering at once: old links, bookmarks and QR codes break."],
                "steps": [google_step(new)] if gated else [], "host": new, "up": [new], "down": [] if r["redirect"] else [old]}
    before = [p for *_, p in ingresses(tree, app) if old in hosts(p)]
    if not before:
        raise No(f"{old} does not belong to {app}.")
    secret, gated = before[0]["spec"].get("tls", [{}])[0].get("secretName", f"{slug(old)}-tls"), any(GATE in ways(p) for p in before)
    changed = []
    for path in tree.files(*MENTIONS):
        text = tree.read(path)
        after = whole(old).sub(new, text)
        if after != text and path.startswith(f"apps/{app}/"):  # a new certificate, and the old one stays for the old address
            after = join([re.sub(rf"\b{re.escape(secret)}\b", f"{slug(new)}-tls", d) if new in d else d for d in split(after)]) if "kind: Ingress" in after else after
        if after != text:
            tree.write(path, after)
            changed.append(path)
    ns, notes = namespace(tree, app), []
    if gated:
        gate(tree, old, app, bool(r["redirect"]))
        gate(tree, new, app, True)
    if r["redirect"]:
        name = f"{slug(old)}-moved"
        way = middleware(ns, name, {"redirectRegex": {"regex": rf"^https?://{re.escape(old)}/(.*)", "replacement": f"https://{new}/${{1}}", "permanent": True}})
        moved = new_ingress(name, ns, old, before[0]["spec"]["rules"][0]["http"]["paths"][:1], [f"{ns}-{name}@kubernetescrd"])
        moved["spec"]["tls"][0]["secretName"] = secret
        put(tree, app, [way, moved])
        notes.append(f"Whoever opens {old} is sent to {new}.")
    else:
        notes.append(f"{old} stops answering at once: old links, bookmarks and QR codes break.")
    own = [p for p in changed if not p.startswith(f"apps/{app}/")]
    if own:
        notes.append(f"Also corrected in {', '.join(own)}.")
    notes.append("The code of the app is not touched. If it mentions its own address, change it there.")
    return {"title": f"move {app} from {old} to {new}", "notes": notes, "steps": [google_step(new)] if gated else [], "host": new, "up": [new], "down": [] if r["redirect"] else [old]}

def configure(tree, r):
    app, host = r["app"], valid(r["host"])
    editable(tree, app)
    if r["access"] not in ("public", "google") or not isinstance(r["index"], bool):
        raise No("Who may open it is not valid.")
    ns, extra, found, was = app if chart_app(tree, app) else namespace(tree, app), [], 0, set()
    if mine := chart_app(tree, app):
        for h in mine["hosts"]:
            if h["host"] == host and not h.get("to"):
                found, was = 1, {h.get("access", "public") == "google"}
                h |= {"access": r["access"], "index": r["index"]}
        write_app(tree, mine)
    for path in tree.files(f"apps/{app}/*.yaml"):
        docs, touched = split(tree.read(path)), False
        for n, doc in enumerate(docs):
            p = load(doc)
            if p.get("kind") == "Ingress" and host in hosts(p):
                found, now = found + 1, ways(p)
                was |= {GATE in now}
                want = wanted_ways(tree, app, ns, now, r["access"], r["index"], extra)
                if want != now:
                    docs[n], touched = annotate(doc, want), True
        if touched:
            tree.write(path, join(docs))
    if not found:
        raise No(f"{host} does not belong to {app}.")
    if extra:
        put(tree, app, extra)
    gated = r["access"] == "google"
    if was != {gated}:
        gate(tree, host, app, gated)
    if not tree.changes():
        raise No("It is already like this.")
    notes = [] if r["index"] else ["Search engines are asked to stay out. That is not protection: whoever has the address gets in, and the list of certificates of the world publishes every name."] if not gated else []
    return {"title": f"{'close' if gated else 'open'} {host} {'behind Google' if gated else 'to anyone'}" if was != {gated} else f"{'list' if r['index'] else 'hide'} {host} {'in' if r['index'] else 'from'} search engines",
            "notes": notes, "steps": [google_step(host)] if gated and was != {True} else [], "host": host, "up": [host]}

def annotate(doc, through):
    """Changes the middlewares of an Ingress and leaves the rest of the text alone."""
    line = f"    {WAYS}: {','.join(through)}\n"
    if re.search(rf"(?m)^    {re.escape(WAYS)}:.*\n", doc):
        return re.sub(rf"(?m)^    {re.escape(WAYS)}:.*\n", lambda _: line if through else "", doc)
    if re.search(r"(?m)^  annotations:\n", doc):
        return re.sub(r"(?m)^  annotations:\n", lambda m: m[0] + line, doc, count=1)
    return re.sub(r"(?m)^(  name: .*\n)", lambda m: m[0] + "  annotations:\n" + line, doc, count=1)

KINDS = {"domain-add": add, "domain-remove": remove, "domain-rename": rename, "domain-settings": configure}
