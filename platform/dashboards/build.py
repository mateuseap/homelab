"""Draws the Grafana dashboards, so that they all look alike. Change this file, run it, and commit what it writes in out/.

    python3 platform/dashboards/build.py [FOLDER]      # a project created from Core gets its page by itself
    python3 platform/dashboards/check.py [FOLDER]      # tests/all.sh runs both
"""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The same meaning as in Core: green is well, amber is worth a look, red is wrong. These three never name a series.
GOOD, LIME, WARN, BAD = "#2fae74", "#93c45e", "#e69a12", "#e5484d"   # never a hex ending in 00: Grafana reads it as transparent
# What tells one series from another, always in this order. Checked for color blindness, on both themes.
BLUE, VIOLET, TEAL, GRAY, INK = "#4385f5", "#b266e8", "#0fa697", "#8a8d98", "text"
PROM, LOKI = {"type": "prometheus", "uid": "prometheus"}, {"type": "loki", "uid": "loki"}
APPS = {"capoaberto": "Capô Aberto", "capoaberto-staging": "Capô Aberto staging", "bemcasado": "Bem-casado", "bemcasado-staging": "Bem-casado staging", "chesskernel": "ChessKernel", "pixelhub": "PixelHub", "sotto": "Sotto", "9router": "9Router", "core": "Core", "halden": "Halden", "drop": "Drop", "licitacao-na-mao": "Licitação na Mão", "licitacao-na-mao-staging": "Licitação na Mão staging", "media": "Streaming server",
        "gabarito": "Gabarito", "mixtape": "Mixtape", "halora": "Halora", "landing": "Landing page", "originlabs-landing": "Origin Labs", "tcc": "TCC", "compilers-showcase": "Compilers", "bichos": "Bichos", "rabisco": "Rabisco", "testemunha": "Testemunha", "monitoring": "Monitoring", "argocd": "ArgoCD"}
APPS |= {f.parent.name: re.search(r"^title: *[\"']?(.+?)[\"']?$", f.read_text(), re.M)[1] for f in sorted(HERE.parent.parent.glob("apps/*/app.yaml"))}   # created from Core
NAMES = {**APPS, "ops": "Operations", "logging": "Logging", "sso": "Google sign-in", "kube-system": "Kubernetes", "cert-manager": "cert-manager"}
PAGES = [("homelab-overview", "Homelab"), ("server", "Server"), ("cluster", "Cluster"), ("traffic", "Traffic"), ("storage", "Storage"), ("delivery", "Delivery"), ("logs", "Logs")]
RANGE = "$__rate_interval"
HTTP = 'protocol="http"'

def steps(*pairs): return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in pairs]}
def q(expr, legend="", **more): return {"expr": expr, "legendFormat": legend or "__auto", **more}
def now(expr, legend=""): return q(expr, legend, instant=True, range=False)
def table(expr): return q(expr, instant=True, range=False, format="table")
def names(): return [{"type": "value", "options": {k: {"text": v} for k, v in NAMES.items()}}]
def by(matcher, on, **props): return {"matcher": {"id": matcher, "options": on}, "properties": [{"id": k.replace("__", "."), "value": v} for k, v in props.items()]}
def color(name, c, **props): return by("byName", name, color={"mode": "fixed", "fixedColor": c}, **props)

def nothing(text): return {"type": "special", "options": {"match": "null+nan", "result": {"text": text, "color": GRAY}}}

def panel(kind, title, box, targets, about="", unit="short", defaults=None, custom=None, options=None, overrides=(), source=PROM, transform=(), links=(), empty="Nothing here in this period", **more):
    x, y, w, h = box
    return {"type": kind, "title": title, "description": about, "datasource": source, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [{"refId": chr(65 + i), "datasource": source, **t} for i, t in enumerate(targets)],
            "fieldConfig": {"defaults": {"unit": unit, "noValue": empty, "color": {"mode": "fixed", "fixedColor": BLUE}, **(defaults or {}), "custom": custom or {}}, "overrides": list(overrides)},
            "options": options or {}, "transformations": list(transform), "links": list(links), **more}

def lines(title, box, targets, fill=8, stack=False, legend=True, **kw):
    custom = {"drawStyle": "line", "lineWidth": 0 if stack else 2, "lineInterpolation": "monotone", "fillOpacity": 70 if stack else fill, "gradientMode": "none" if stack else "opacity", "showPoints": "never", "spanNulls": 180000,
              "axisBorderShow": False, "axisLabel": "", "stacking": {"mode": "normal" if stack else "none", "group": "A"}, **kw.pop("custom", {})}
    return panel("timeseries", title, box, targets, custom=custom, options={"legend": {"showLegend": legend, "displayMode": "list", "placement": "bottom", "calcs": []}, "tooltip": {"mode": "multi", "sort": "desc"}, **kw.pop("options", {})}, **kw)
def bars(title, box, targets, **kw):
    return lines(title, box, targets, stack=True, custom={"drawStyle": "bars", "barAlignment": 0, "barWidthFactor": 0.7, "fillOpacity": 90, "lineWidth": 0}, **kw)
def stat(title, box, expr, spark=True, **kw):
    size = kw.pop("size", 28)
    empty = kw.setdefault("empty", "Nothing yet")
    expr = f"({expr}) or vector(NaN)"   # a panel without a series paints its words with the first colour of its limits
    kw["defaults"] = {"color": {"mode": "fixed", "fixedColor": INK}, "mappings": [nothing(empty)], **kw.get("defaults", {})}
    return panel("stat", title, box, [q(expr)], options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "graphMode": "area" if spark else "none", "colorMode": "value", "textMode": "value", "justifyMode": "auto", "text": {"valueSize": size}, "wideLayout": True}, **kw)
def ranking(title, box, targets, to="", rows=False, **kw):
    # rows: Loki answers an instant query with one table, Prometheus with one series per bar
    # displayName: or the name disappears when only one bar is left
    kw["defaults"] = {"displayName": "${__series.name}", "links": [{"title": "Look into it", "url": to + "${__field.labels.namespace}" + ("&" if "?" in to else "?") + "${__url_time_range}"}] if to else [], **kw.get("defaults", {})}
    kw["overrides"] = [*kw.get("overrides", ()), *([by("byName", k, displayName=v) for k, v in NAMES.items()] if to else [])]
    return panel("bargauge", title, box, targets, options={"displayMode": "basic", "orientation": "horizontal", "valueMode": "text", "showUnfilled": True, "minVizHeight": 14, "maxVizHeight": 14, "minVizWidth": 8, "namePlacement": "left", "sizing": "manual", "legend": {"showLegend": False}, "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": rows}, "text": {"titleSize": 13, "valueSize": 13}}, **kw)
def states(title, box, targets, mapping, **kw):
    return panel("state-timeline", title, box, targets, custom={"lineWidth": 0, "fillOpacity": 65}, defaults={"mappings": mapping, "color": {"mode": "fixed", "fixedColor": GRAY}}, options={"mergeValues": True, "showValue": "never", "alignValue": "left", "rowHeight": 0.5, "legend": {"showLegend": False}, "tooltip": {"mode": "single"}}, **kw)
def grid(title, box, targets, keep, overrides=(), sort=None, **kw):
    """A table: `keep` is {field: header}, in order."""
    rename = {f: n for f, n in keep.items()}
    return panel("table", title, box, targets, custom={"align": "auto", "cellOptions": {"type": "auto"}, "filterable": False, "minWidth": 80}, options={"showHeader": True, "cellHeight": "sm", "footer": {"show": False}, "sortBy": [{"displayName": sort.lstrip("-"), "desc": sort[0] != "-"}] if sort else []},
                 transform=[*kw.pop("before", [{"id": "merge", "options": {}}]), {"id": "filterFieldsByName", "options": {"include": {"names": list(keep)}}}, {"id": "organize", "options": {"indexByName": {f: i for i, f in enumerate(keep)}, "renameByName": rename}}], overrides=[by("byRegexp", "/.*/", noValue="-", mappings=[nothing("-")]), *overrides], **kw)
def logs(title, box, expr, **kw):
    return panel("logs", title, box, [q(expr + " | json | drop __error__, __error_details__ | line_format `{{or .msg .message .event __line__}}`", maxLines=300)], source=LOKI, options={"showTime": True, "wrapLogMessage": True, "enableLogDetails": True, "sortOrder": "Descending", "dedupStrategy": "none", "prettifyLogMessage": False}, **kw)

RESULTS = [color("Answered", GOOD), color("Redirected", BLUE), color("Refused (4xx)", WARN), color("Failed (5xx)", BAD)]
def results(metric, where, per=60):
    f = lambda code: f'sum(rate({metric}{{{where}, code=~"{code}"}}[{RANGE}])) * {per} or 0 * sum(rate({metric}{{{where}}}[{RANGE}]))'
    return [q(f("2.."), "Answered"), q(f("3..|1.."), "Redirected"), q(f("4.."), "Refused (4xx)"), q(f("5.."), "Failed (5xx)")]
def speed(where):
    """Shares at the borders of Traefik's own buckets, so nothing is interpolated."""
    b = lambda le: f'sum(rate(traefik_service_request_duration_seconds_bucket{{{where}, le="{le}"}}[{RANGE}]))'
    all_ = f'sum(rate(traefik_service_request_duration_seconds_count{{{where}}}[{RANGE}]))'
    return [q(f'{b("0.1")} / {all_}', "Under 100 ms"), q(f'({b("0.3")} - {b("0.1")}) / {all_}', "Under 300 ms"), q(f'({b("1.2")} - {b("0.3")}) / {all_}', "Under 1.2 s"), q(f'1 - {b("1.2")} / {all_}', "Slower")]
SPEED = [color("Under 100 ms", GOOD), color("Under 300 ms", LIME), color("Under 1.2 s", WARN), color("Slower", BAD)]

def dashboard(uid, title, about, panels, variables=(), tags=("homelab",), since="now-24h", refresh="", rollouts='namespace!=""', annotations=()):
    # Rollouts are drawn on the page of an app. Elsewhere, on a busy day, they would hide the lines: one click shows them.
    link = lambda title, url: {"type": "link", "title": title, "url": url, "icon": "", "tooltip": "", "tags": [], "asDropdown": False, "includeVars": False, "keepTime": True, "targetBlank": False}
    for i, p in enumerate(panels, 1): p["id"] = i
    return {"uid": uid, "title": title, "description": about, "tags": list(tags), "schemaVersion": 42, "version": 1, "editable": False, "graphTooltip": 1, "timezone": "browser", "time": {"from": since, "to": "now"}, "refresh": refresh,
            "links": [link(t, f"/d/{u}") for u, t in PAGES] + [{"type": "dashboards", "title": "Apps", "tags": ["app"], "asDropdown": True, "icon": "external link", "includeVars": False, "keepTime": True, "targetBlank": False, "url": "", "tooltip": ""}],
            "annotations": {"list": [*([] if not rollouts else [{"name": "Rollouts", "datasource": PROM, "enable": "app" in tags, "iconColor": "rgba(138,141,152,0.55)", "expr": f'max by (namespace, replicaset) (kube_replicaset_created{{{rollouts}}} >= $__from / 1000) * 1000', "titleFormat": "New version", "textFormat": "{{namespace}}: {{replicaset}}", "useValueForTime": "on", "step": "300s"}]),
                                     {"name": "Out of memory", "hide": True, "datasource": PROM, "enable": True, "iconColor": BAD, "expr": "increase(node_vmstat_oom_kill[$__rate_interval]) > 0", "titleFormat": "The kernel killed a process", "textFormat": "Something ran out of memory. The Cluster dashboard says what.", "step": "60s"}, *annotations]},
            "templating": {"list": list(variables)}, "panels": panels}

MEM = 'container_memory_working_set_bytes{container!="", pod!=""%s}'
CPU = 'container_cpu_usage_seconds_total{container!="", pod!=""%s}'
LIMIT = 'max by (namespace, pod, container) (kube_pod_container_resource_limits{resource="memory"%s})'   # max: a new kube-state-metrics repeats them for some minutes
CLOSE = steps((None, GOOD), (0.8, WARN), (0.9, BAD))
FAILS = steps((None, GOOD), (1, WARN), (5, BAD))   # percent
FAST = steps((None, WARN), (0.5, INK), (0.8, GOOD))   # a model or a film takes the time it takes: slow is never red

CORES = 'scalar(count(node_cpu_seconds_total{mode="idle"}))'
PARTS = [by("byRegexp", "/^(client|web|grafana|argocd-server)$/", color={"mode": "fixed", "fixedColor": VIOLET}), by("byRegexp", "/^(postgres|livekit|prometheus|argocd-repo-server)$/", color={"mode": "fixed", "fixedColor": TEAL}),
         by("byRegexp", "/redis|reloader|-sc-|exporter|state-metrics|kube-prometheus-stack|applicationset|dex|notifications/", color={"mode": "fixed", "fixedColor": GRAY}, custom__lineStyle={"fill": "dash", "dash": [4, 6]})]   # what does the work, what shows it, what keeps the data, and the helpers

def homelab():
    def tile(x, title, expr, unit, to, limits, **defaults):
        return stat(title, (x, 0, 6, 3), expr, spark=False, unit=unit, links=[{"title": f"Open {dict(PAGES)[to]}", "url": f"/d/{to}?${{__url_time_range}}"}], defaults={"color": {"mode": "thresholds"}, "thresholds": limits, "decimals": 0, **defaults})
    edge = 'traefik_entrypoint_requests_total{entrypoint="websecure"%s}'
    busy = '1 - avg(rate(node_cpu_seconds_total{mode="idle"}[%s]))' % RANGE
    used = 'max(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)'
    failed = f'100 * sum(rate({edge % (", code=~" + chr(34) + "5.." + chr(34))}[{RANGE}])) / sum(rate({edge % ""}[{RANGE}])) or 0 * sum(rate({edge % ""}[{RANGE}]))'
    ns = lambda expr: f'sum by (namespace) ({expr})'
    svc = 'traefik_service_requests_total{namespace!~"kube-system|sso"%s}'
    return dashboard("homelab-overview", "Homelab", "Is everything well, and which app is not?", [
        tile(0, "Requests per minute", f'sum(rate({edge % ""}[{RANGE}])) * 60', "none", "traffic", steps((None, INK))),
        tile(6, "Failed", failed, "percent", "traffic", FAILS, decimals=1),
        tile(12, "CPU", busy, "percentunit", "server", CLOSE),
        tile(18, "Memory", used, "percentunit", "server", CLOSE),
        bars("Requests per minute, by answer", (0, 3, 12, 6), results("traefik_entrypoint_requests_total", 'entrypoint="websecure"'), overrides=RESULTS, interval="10m"),
        lines("CPU and memory", (12, 3, 12, 6), [q(busy, "CPU"), q(used, "Memory")], unit="percentunit", defaults={"min": 0, "max": 1}, overrides=[color("CPU", BLUE), color("Memory", VIOLET)]),
        grid("Apps", (0, 9, 24, 23), [q(f'{ns(f"rate({svc % str()}[{RANGE}])")} * 60'),
                table(f'100 * {ns("increase(" + svc % (", code=~" + chr(34) + "5.." + chr(34)) + "[$__range])")} / {ns("increase(" + svc % "" + "[$__range])")} or 0 * {ns("increase(" + svc % "" + "[$__range])")}'),
                table(f'{ns("increase(traefik_service_request_duration_seconds_bucket{" + HTTP + ", le=" + chr(34) + "0.3" + chr(34) + "}[$__range])")} / ({ns("increase(traefik_service_request_duration_seconds_count{" + HTTP + "}[$__range])")} > 0)'),
                table('max by (namespace) (max by (namespace, pod, container) (%s) / on (namespace, pod, container) %s)' % (MEM % "", LIMIT % "")),
                table('sum by (namespace) (round(increase(kube_pod_container_status_restarts_total[$__range])))'),
                table('max by (namespace) (kube_replicaset_created and on (namespace, replicaset) kube_replicaset_spec_replicas > 0) * 1000')],
             {"namespace": "App", "Trend #A": "Requests per minute", "Value #B": "Failed", "Value #C": "Under 300 ms", "Value #D": "Memory, of its limit", "Value #E": "Restarts", "Value #F": "Last version"}, sort="Failed",
             before=[{"id": "timeSeriesTable", "options": {"A": {"stat": "mean", "timeField": "Time"}}}, {"id": "joinByField", "options": {"byField": "namespace", "mode": "outer"}}, {"id": "filterByValue", "options": {"type": "exclude", "match": "any", "filters": [{"fieldName": "Trend #A", "config": {"id": "isNull", "options": {}}}]}}],
             overrides=[by("byName", "App", mappings=names(), links=[{"title": "Open ${__value.text}", "url": "/d/app-${__value.raw}?${__url_time_range}"}], custom__width=150),
                        by("byName", "Requests per minute", unit="short", decimals=1, color={"mode": "fixed", "fixedColor": BLUE}, custom__cellOptions={"type": "sparkline", "drawStyle": "line", "lineWidth": 1, "fillOpacity": 10, "gradientMode": "opacity", "hideValue": False}, custom__minWidth=230),
                        by("byName", "Failed", unit="percent", decimals=1, color={"mode": "thresholds"}, thresholds=FAILS, custom__cellOptions={"type": "color-text"}, custom__width=90),
                        by("byName", "Under 300 ms", unit="percentunit", decimals=0, color={"mode": "thresholds"}, thresholds=FAST, custom__cellOptions={"type": "color-text"}, custom__width=110),
                        by("byName", "Memory, of its limit", unit="percentunit", min=0, max=1, color={"mode": "thresholds"}, thresholds=CLOSE, custom__cellOptions={"type": "gauge", "mode": "basic", "valueDisplayMode": "text"}, custom__width=230),
                        by("byName", "Restarts", decimals=0, color={"mode": "thresholds"}, thresholds=steps((None, GRAY), (1, WARN)), custom__cellOptions={"type": "color-text"}, custom__width=80),
                        by("byName", "Last version", unit="dateTimeFromNow", custom__width=120)], about="Click an app to see it alone."),
    ], refresh="1m")

def server():
    wait = lambda what, name: q(f'max(rate(node_pressure_{what}_waiting_seconds_total[{RANGE}]))', name)
    mode = lambda m: f'sum(rate(node_cpu_seconds_total{{mode=~"{m}"}}[{RANGE}])) / count(count by (cpu) (node_cpu_seconds_total))'
    pair = [by("byRegexp", "/Written|Sent/", color={"mode": "fixed", "fixedColor": VIOLET})]
    public = 'device!~"lo|veth.*|cni.*|flannel.*|docker.*|br-.*|ms-.*|kube.*"'
    return dashboard("server", "Server", "Is the machine the limit, and which part of it?", [
        lines("CPU", (0, 0, 8, 8), [q(mode("user|nice"), "Programs"), q(mode("system|irq|softirq"), "Kernel"), q(mode("iowait"), "Waiting for disk"), q(mode("steal"), "Taken by the host")], stack=True, unit="percentunit", defaults={"min": 0, "max": 1},
              overrides=[color("Programs", BLUE), color("Kernel", VIOLET), color("Waiting for disk", WARN), color("Taken by the host", BAD)], about="Taken by the host is time this VPS asked for and its neighbours got."),
        lines("Memory", (8, 0, 8, 8), [q('sum(%s)' % (MEM % ""), "Apps in the cluster"), q('max(node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes) - sum(%s)' % (MEM % ""), "Streaming server and system"), q("max(node_memory_MemAvailable_bytes)", "Available")], stack=True, unit="bytes", defaults={"min": 0},
              overrides=[color("Apps in the cluster", BLUE), color("Streaming server and system", VIOLET), color("Available", GRAY, custom__fillOpacity=10)]),
        lines("Time lost waiting", (16, 0, 8, 8), [wait("cpu", "For CPU"), wait("memory", "For memory"), wait("io", "For disk")], unit="percentunit", defaults={"min": 0, "thresholds": steps((None, GOOD), (0.5, BAD))}, custom={"axisSoftMax": 0.6, "thresholdsStyle": {"mode": "dashed"}},
              overrides=[color("For CPU", BLUE), color("For memory", VIOLET), color("For disk", TEAL)], about="Share of time in which a program was ready to work and something was missing. Above the red line, people feel it."),
        lines("Disk", (0, 8, 8, 8), [q(f'sum(rate(node_disk_read_bytes_total{{device!~"loop.*|dm-.*"}}[{RANGE}]))', "Read"), q(f'sum(rate(node_disk_written_bytes_total{{device!~"loop.*|dm-.*"}}[{RANGE}]))', "Written")], unit="Bps", overrides=pair, defaults={"min": 0}),
        lines("Network", (8, 8, 8, 8), [q(f'sum(rate(node_network_receive_bytes_total{{{public}}}[{RANGE}]))', "Received"), q(f'sum(rate(node_network_transmit_bytes_total{{{public}}}[{RANGE}]))', "Sent")], unit="Bps", overrides=pair, defaults={"min": 0}, about="Only the public interface: the internal ones count the same bytes again."),
        lines("Swap", (16, 8, 8, 8), [q("max(node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes)", "In swap")], unit="bytes", legend=False, defaults={"min": 0, "color": {"mode": "fixed", "fixedColor": VIOLET}}, about="Full swap is harmless while the time lost waiting for memory stays flat."),
    ], refresh="1m")

def cluster():
    one = lambda kind, ready, want: f'label_replace(max by (namespace, {kind}) ({ready} >= bool {want}), "workload", "$1", "{kind}", "(.+)")'
    all_ = "min by (namespace, workload) (%s)" % " or ".join([one("deployment", "kube_deployment_status_replicas_available", "kube_deployment_spec_replicas"), one("statefulset", "kube_statefulset_status_replicas_ready", "kube_statefulset_replicas"), one("daemonset", "kube_daemonset_status_number_ready", "kube_daemonset_status_desired_number_scheduled")])
    top = lambda expr: f'topk(8, sum by (namespace) ({expr}))'
    return dashboard("cluster", "Cluster", "Which workload misbehaves, and why did it restart?", [
        states("Not ready for more than two minutes", (0, 0, 24, 6), [q(f"{all_} and on (namespace, workload) topk(8, sum_over_time((1 - {all_})[$__range:1m] @ end()) > 2)", "{{namespace}} / {{workload}}")],
               [{"type": "value", "options": {"0": {"text": "Not ready", "color": BAD}, "1": {"text": "Ready", "color": GOOD}}}], empty="Every workload stayed ready", about="The eight worst of the period. An empty panel is good news."),
        grid("Restarts", (0, 6, 12, 7), [table('sum by (namespace, pod, container) (round(increase(kube_pod_container_status_restarts_total[$__range]))) > 0'), table('max by (namespace, pod, container, reason) (kube_pod_container_status_last_terminated_reason)')],
             {"namespace": "App", "container": "Container", "Value #A": "Times", "reason": "Reason"}, sort="Times", empty="Nothing restarted",
             before=[{"id": "merge", "options": {}}, {"id": "filterByValue", "options": {"type": "exclude", "match": "any", "filters": [{"fieldName": "Value #A", "config": {"id": "isNull", "options": {}}}]}}],
             overrides=[by("byName", "App", mappings=names(), links=[{"title": "Read its logs", "url": "/d/logs?var-namespace=${__value.raw}&${__url_time_range}"}]), by("byName", "Reason", mappings=[{"type": "value", "options": {"OOMKilled": {"text": "Out of memory", "color": BAD}, "Error": {"text": "It failed", "color": WARN}, "Unknown": {"text": "The server restarted", "color": GRAY}, "Completed": {"text": "It ended", "color": GRAY}}}], custom__cellOptions={"type": "color-text"}, custom__width=130), by("byName", "Times", custom__width=80)]),
        ranking("Closest to their memory limit", (12, 6, 12, 7), [now('topk(8, max by (namespace, container) (max by (namespace, pod, container) (%s) / on (namespace, pod, container) %s))' % (MEM % "", LIMIT % ""), "{{namespace}} / {{container}}")], unit="percentunit", defaults={"min": 0, "max": 1, "color": {"mode": "thresholds"}, "thresholds": CLOSE, "decimals": 0}, about="At 100% the kernel kills the container."),
        ranking("Memory by app", (0, 13, 12, 7), [now(top(MEM % ""), "{{namespace}}")], to="/d/logs?var-namespace=", unit="bytes", defaults={"min": 0, "decimals": 0}, overrides=[by("byRegexp", "/.*/", color={"mode": "fixed", "fixedColor": BLUE})]),
        ranking("CPU by app, average of the period", (12, 13, 12, 7), [now("100 * " + top(f'rate({CPU % ""}[$__range])') + f" / {CORES}", "{{namespace}}")], to="/d/logs?var-namespace=", unit="suffix:%", defaults={"min": 0, "decimals": 1}, overrides=[by("byRegexp", "/.*/", color={"mode": "fixed", "fixedColor": VIOLET})], about="Share of the whole server."),
    ])

def traffic():
    w = 'entrypoint="websecure"'
    s = lambda m, more="": f'traefik_service_{m}{{namespace!~"kube-system|sso"{more}}}'
    return dashboard("traffic", "Traffic", "Who is visited, how fast, and what fails?", [
        bars("Requests per minute", (0, 0, 24, 7), results("traefik_entrypoint_requests_total", w), unit="short", overrides=RESULTS, interval="5m", about="Everything that reaches port 443, including what the sign-in refuses."),
        ranking("Requests failed, by app", (0, 7, 8, 6), [now(f'topk(6, sum by (namespace) (round(increase({s("requests_total", ", code=~" + chr(34) + "5.." + chr(34))}[$__range]))) > 0)', "{{namespace}}")], to="/d/app-", unit="short", defaults={"min": 0, "decimals": 0, "color": {"mode": "thresholds"}, "thresholds": steps((None, GOOD), (1, BAD))}, empty="Nothing failed"),
        ranking("Slower than 1.2 s, by app", (8, 7, 8, 6), [now(f'topk(6, 1 - sum by (namespace) (increase({s("request_duration_seconds_bucket", ", " + HTTP + ", le=" + chr(34) + "1.2" + chr(34))}[$__range])) / sum by (namespace) (increase({s("request_duration_seconds_count", ", " + HTTP)}[$__range])) > 0.005)', "{{namespace}}")], to="/d/app-", unit="percentunit", defaults={"min": 0, "max": 1, "decimals": 0, "color": {"mode": "fixed", "fixedColor": WARN}}, about="Plain requests only. A WebSocket or a streamed answer lasts as long as it is open, which is not slowness."),
        ranking("Data sent, by app", (16, 7, 8, 6), [now(f'topk(6, sum by (namespace) (increase({s("responses_bytes_total")}[$__range])))', "{{namespace}}")], to="/d/app-", unit="decbytes", defaults={"min": 0}),
        lines("Open connections", (0, 13, 8, 7), [q(f'sum(traefik_open_connections{{{w}}})', "Open")], legend=False, defaults={"min": 0}),
        grid("Certificates", (8, 13, 16, 7), [table('min by (namespace, name) (certmanager_certificate_not_after_timestamp_seconds - time())'), table('min by (namespace, name) (certmanager_certificate_ready_status{condition="True"})')],
             {"name": "Certificate", "namespace": "App", "Value #B": "State", "Value #A": "Expires in"}, sort="-Expires in",
             overrides=[by("byName", "App", mappings=names()), by("byName", "State", mappings=[{"type": "value", "options": {"0": {"text": "Not ready", "color": BAD}, "1": {"text": "Ready", "color": GOOD}}}], custom__cellOptions={"type": "color-text"}, custom__width=100),
                        by("byName", "Expires in", unit="s", decimals=0, min=0, max=90 * 86400, color={"mode": "thresholds"}, thresholds=steps((None, BAD), (14 * 86400, WARN), (25 * 86400, GOOD)), custom__cellOptions={"type": "gauge", "mode": "basic", "valueDisplayMode": "text"})], about="Renewed by themselves 30 days before the end. Under 25 days, the renewal is failing."),
    ])

def storage():
    disk = 'mountpoint=~"/|/srv/media", fstype!~"tmpfs|overlay"'
    name = [{"type": "value", "options": {"/": {"text": "System disk"}, "/srv/media": {"text": "Films and series"}}}]
    full = lambda m: f'max(node_filesystem_avail_bytes{{mountpoint="{m}"}}) / clamp_min(-max(deriv(node_filesystem_avail_bytes{{mountpoint="{m}"}}[2d])), 1) < 365 * 86400'
    grey = {"color": {"mode": "thresholds"}, "thresholds": steps((None, BAD), (7 * 86400, WARN), (30 * 86400, GOOD)), "decimals": 0}
    return dashboard("storage", "Storage", "When does the disk fill, and is the data safe?", [
        lines("Free space", (0, 0, 18, 9), [q(f'max by (mountpoint) (node_filesystem_avail_bytes{{{disk}}})', "{{mountpoint}}")], unit="bytes", defaults={"min": 0}, overrides=[by("byName", "/", displayName="System disk"), by("byName", "/srv/media", displayName="Films and series", color={"mode": "fixed", "fixedColor": VIOLET})], fill=4),
        stat("System disk full in", (18, 0, 6, 4), full("/"), spark=False, unit="s", defaults=grey, empty="Not filling", about="At the pace of the last two days."),
        stat("Films and series full in", (18, 4, 6, 5), full("/srv/media"), spark=False, unit="s", defaults=grey, empty="Not filling"),
        states("Nightly database backup", (0, 9, 24, 4), [q('(time() - max(kube_cronjob_status_last_successful_time{cronjob="postgres-backup"})) < bool 26 * 3600', "PostgreSQL to R2")], [{"type": "value", "options": {"0": {"text": "Older than 26 hours", "color": BAD}, "1": {"text": "Fresh", "color": GOOD}}}], about="Red once the last good copy is older than 26 hours."),
    ], since="now-5d", rollouts="")

def delivery():
    return dashboard("delivery", "Delivery", "What was changed, and does the cluster match Git?", [
        states("Away from Git", (0, 0, 24, 6), [q('max by (name) (argocd_app_info{sync_status="Synced", health_status="Healthy"} or 0 * argocd_app_info) and on (name) (count_over_time((max by (name) (argocd_app_info{sync_status!="Synced"} or argocd_app_info{health_status!="Healthy"}))[$__range:1m] @ end()) > 0)', "{{name}}")],
               [{"type": "value", "options": {"0": {"text": "Out of sync or unhealthy", "color": WARN}, "1": {"text": "Matches", "color": GOOD}}}], empty="Every application matched Git", about="Only the applications that were out of sync or unhealthy at some moment."),
        grid("New versions", (0, 6, 14, 14), [table('max by (namespace, owner_name) (last_over_time(kube_replicaset_created[$__range]) * on (namespace, replicaset) group_left (owner_name) max by (namespace, replicaset, owner_name) (last_over_time(kube_replicaset_owner{owner_kind="Deployment"}[$__range]))) * 1000 >= $__from')],
             {"Value": "When", "namespace": "App", "owner_name": "Workload"}, sort="When", before=[], empty="Nothing was rolled out",
             overrides=[by("byName", "App", mappings=names(), links=[{"title": "Read its logs", "url": "/d/logs?var-namespace=${__value.raw}&${__url_time_range}"}]), by("byName", "When", unit="dateTimeFromNow", custom__width=130)]),
        grid("Streaming server updates", (14, 6, 10, 14), [table('max by (id, version, ok) (homelab_app_updated) * 1000 >= $__from')],
             {"Value": "When", "id": "App", "version": "Version", "ok": "Result"}, sort="When", before=[], empty="Nothing was updated", about="Written by the update script. These run in Docker, outside Git.",
             overrides=[by("byName", "When", unit="dateTimeFromNow", custom__width=130), by("byName", "Result", mappings=[{"type": "value", "options": {"0": {"text": "Went back", "color": BAD}, "1": {"text": "Updated", "color": GOOD}}}], custom__cellOptions={"type": "color-text"}, custom__width=100)]),
    ], since="now-5d", rollouts="")

def logbook():
    pick = {"name": "namespace", "label": "App", "type": "query", "datasource": LOKI, "query": {"label": "namespace", "stream": "", "type": 1, "refId": "v"}, "refresh": 2, "sort": 1, "includeAll": True, "multi": True, "allValue": ".+", "current": {"text": "All", "value": "$__all"}}
    level = {"name": "level", "label": "Level", "type": "custom", "query": "Everything : .*,Warnings and errors : warn.*|err.*|fatal|critical", "current": {"text": "Everything", "value": ".*"}, "options": [{"text": "Everything", "value": ".*", "selected": True}, {"text": "Warnings and errors", "value": "warn.*|err.*|fatal|critical", "selected": False}]}
    find = {"name": "find", "label": "Containing", "type": "textbox", "query": "", "current": {"text": "", "value": ""}}
    base = '{namespace=~"$namespace"} |~ "(?i)$find" | detected_level=~"$level"'
    return dashboard("logs", "Logs", "What did it say at that moment?", [
        bars("Lines", (0, 0, 24, 4), [q(f'sum by (detected_level) (count_over_time({base} [$__auto]))', "{{detected_level}}")], source=LOKI, maxDataPoints=120, overrides=[by("byRegexp", "/err.*|fatal|critical/", color={"mode": "fixed", "fixedColor": BAD}), by("byRegexp", "/warn.*/", color={"mode": "fixed", "fixedColor": WARN})]),
        ranking("Who writes the most", (18, 4, 6, 17), [q(f'sort_desc(topk(12, sum by (namespace, container) (count_over_time({base} [$__range]))))', queryType="instant")], source=LOKI, rows=True, unit="short", defaults={"displayName": "${__data.fields.namespace} / ${__data.fields.container}", "min": 0}),
        logs("What they say", (0, 4, 18, 17), base),
    ], variables=[pick, level, find], since="now-1h", rollouts="")

def app(ns):
    own = OWN.get(ns, lambda n, y: [])(ns, 9)
    y = max([p["gridPos"]["y"] + p["gridPos"]["h"] for p in own], default=9)
    where = f'namespace="{ns}"'
    all_ = f"sum(increase(traefik_service_requests_total{{{where}}}[$__range]))"
    plain = f"traefik_service_request_duration_seconds_%s{{{where}, {HTTP}%s}}[$__range]"
    state = lambda limits, **more: {"color": {"mode": "thresholds"}, "thresholds": limits, "decimals": 0, **more}
    return dashboard(f"app-{ns}", APPS[ns], f"Does {APPS[ns]} answer, how fast, and what does it cost?", [
        stat("Requests", (0, 0, 6, 3), f"round({all_})", spark=False, unit="locale", defaults={"decimals": 0}, empty="No visits"),
        stat("Failed", (6, 0, 6, 3), f'100 * (sum(increase(traefik_service_requests_total{{{where}, code=~"5.."}}[$__range])) or 0 * {all_}) / ({all_} > 0)', spark=False, unit="percent", defaults=state(FAILS, decimals=1), empty="No visits"),
        stat("Answered under 300 ms", (12, 0, 6, 3), f"""sum(increase({plain % ("bucket", ', le="0.3"')})) / (sum(increase({plain % ("count", "")})) > 0)""", spark=False, unit="percentunit", defaults=state(FAST), empty="No visits"),
        stat("Memory, of its limit", (18, 0, 6, 3), 'max(max by (namespace, pod, container) (%s) / on (namespace, pod, container) %s)' % (MEM % (", " + where), LIMIT % (", " + where)), spark=False, unit="percentunit", defaults=state(CLOSE), empty="No limit", about="The container that is closest to its limit. At 100% the kernel ends it."),
        bars("Requests per minute", (0, 3, 12, 6), results("traefik_service_requests_total", where), overrides=RESULTS, interval="10m"),
        lines("How fast it answers", (12, 3, 12, 6), speed(f"{where}, {HTTP}"), stack=True, unit="percentunit", defaults={"min": 0, "max": 1}, overrides=SPEED, interval="10m", about="Share of the answers in each band."),
        *own,
        lines("Memory", (0, y, 12, 6), [q(f'sum by (container) ({MEM % (", " + where)})', "{{container}}")], unit="bytes", defaults={"min": 0}, overrides=PARTS),
        lines("CPU", (12, y, 12, 6), [q(f'sum by (container) (rate({CPU % (", " + where)}[{RANGE}])) / {CORES}', "{{container}}")], unit="percentunit", defaults={"min": 0}, overrides=PARTS, about="Share of the whole server."),
        logs("Warnings and errors", (0, y + 6, 24, 7), f'{{namespace="{ns}"}} | detected_level=~"warn.*|err.*|fatal|critical"', empty="No warnings, no errors", links=[{"title": "Read everything it wrote", "url": f"/d/logs?var-namespace={ns}&${{__url_time_range}}"}]),
    ], tags=("app",), rollouts=where)

def chesskernel(n, y):
    s = 'chesskernel_stockfish_duration_seconds'
    return [lines("Games and players", (0, y, 12, 6), [q("max(chesskernel_socket_connections)", "Connected"), q("max(chesskernel_games_active)", "Games in progress")], defaults={"min": 0, "decimals": 0}, overrides=[color("Connected", BLUE), color("Games in progress", VIOLET)]),
            lines("Engine answers in under 3 s", (12, y, 12, 6), [q(f'sum by (op) (rate({s}_bucket{{le="3"}}[30m])) / sum by (op) (rate({s}_count[30m]))', "{{op}}")], unit="percentunit", defaults={"min": 0, "max": 1}, overrides=[color("bestmove", BLUE), color("analyze", VIOLET)], about="Stockfish shares the two cores with everything else.")]
def pixelhub(n, y):
    per = lambda m: f'sum(round(increase({m}[1h])))'
    return [lines("People", (0, y, 12, 6), [q("max(pixelhub_players_connected)", "In the world"), q("sum(livekit_participant_total)", "In voice")], defaults={"min": 0, "decimals": 0}, overrides=[color("In the world", BLUE), color("In voice", VIOLET)]),
            bars("What they do, per hour", (12, y, 12, 6), [q(per("pixelhub_chat_messages_total"), "Messages"), q(per("pixelhub_players_joined_total"), "Arrivals"), q(per("pixelhub_voice_tokens_issued_total"), "Joined voice")], interval="1h", overrides=[color("Messages", BLUE), color("Arrivals", TEAL), color("Joined voice", VIOLET)])]
def media(n, y):
    return [states("Do the apps answer?", (0, y, 24, 7), [q('max by (id) (core_service_up)', "{{id}}")], [{"type": "value", "options": {"0": {"text": "No answer", "color": BAD}, "1": {"text": "Answers", "color": GOOD}}}], about="Core asks them every minute. Kubernetes does not see Docker.")]
def capoaberto(n, y):
    w = f'namespace="{n}"'; h, p = "capoaberto_http_request", "capoaberto_provider_request"
    good = steps((None, GOOD), (0.02, WARN), (0.05, BAD))
    pct = lambda name: by("byName", name, unit="percentunit", decimals=1, color={"mode": "thresholds"}, thresholds=good, custom__cellOptions={"type": "color-text"})
    return [grid("Routes", (0, y, 12, 9), [table(f'sum by (route) (round(increase({h}s_total{{{w}, route!~"/health|/ready|/metrics"}}[$__range])))'), table(f'sum by (route) (increase({h}s_total{{{w}, status_class="5xx", route!~"/health|/ready|/metrics"}}[$__range])) / sum by (route) (increase({h}s_total{{{w}, route!~"/health|/ready|/metrics"}}[$__range]))'), table(f'histogram_quantile(0.95, sum by (route, le) (increase({h}_duration_seconds_bucket{{{w}, route!~"/health|/ready|/metrics"}}[$__range])))')],
                 {"route": "Route", "Value #A": "Requests", "Value #B": "Failed", "Value #C": "95% under"}, sort="95% under", overrides=[pct("Failed"), by("byName", "95% under", unit="s", decimals=1), by("byName", "Requests", unit="locale", decimals=0, custom__width=90), by("byName", "95% under", custom__width=105), by("byName", "Failed", custom__width=80)]),
            grid("Supplier, by module", (12, y, 12, 9), [table(f'sum by (field) (round(increase({p}s_total{{{w}}}[$__range])))'), table(f'sum by (field) (increase({p}s_total{{{w}, result=~"failure|timeout"}}[$__range])) / (sum by (field) (increase({p}s_total{{{w}}}[$__range])) > 0)'), table(f'histogram_quantile(0.95, sum by (field, le) (increase({p}_duration_seconds_bucket{{{w}}}[$__range])))'), table(f'sum by (field) (increase(capoaberto_provider_cost_cents_total{{{w}}}[$__range])) / 100')],
                 {"field": "Module", "Value #A": "Calls", "Value #B": "Failed", "Value #C": "95% under", "Value #D": "Cost"}, sort="Failed", overrides=[pct("Failed"), by("byName", "95% under", unit="s", decimals=1), by("byName", "Cost", unit="currencyBRL", decimals=2), by("byName", "Calls", unit="locale", decimals=0, custom__width=80), by("byName", "95% under", custom__width=105), by("byName", "Failed", custom__width=80)])]
def monitoring(n, y):
    return [ranking("Series, by who is scraped", (0, y, 12, 8), [now("topk(8, sum by (job) (scrape_samples_post_metric_relabeling))", "{{job}}")], defaults={"min": 0}),
            lines("Series in memory", (12, y, 12, 8), [q("max(prometheus_tsdb_head_series)", "Series")], legend=False, defaults={"min": 0})]
def drop(n, y):
    w = f'namespace="{n}"'
    ended = [("spent", "Downloaded", GOOD), ("expired", "Expired", BLUE), ("revoked", "Revoked", VIOLET), ("abandoned", "Abandoned", GRAY)]
    return [lines("Shares and transfers now", (0, y, 8, 6), [q(f"sum(drop_shares{{{w}}})", "Shares"), q(f'sum(drop_streams{{{w}, way="in"}})', "Pieces coming in"), q(f'sum(drop_streams{{{w}, way="out"}})', "Pieces going out")], defaults={"min": 0, "decimals": 0}, overrides=[color("Shares", BLUE), color("Pieces coming in", VIOLET), color("Pieces going out", TEAL)]),
            bars("Sealed bytes per hour", (8, y, 8, 6), [q(f'sum(increase(drop_bytes_total{{{w}, way="in"}}[1h]))', "Received"), q(f'sum(increase(drop_bytes_total{{{w}, way="out"}}[1h]))', "Sent")], unit="bytes", interval="1h", overrides=[color("Received", BLUE), color("Sent", VIOLET)]),
            bars("How shares ended, and space used", (16, y, 8, 6), [*(q(f'sum(round(increase(drop_gone_total{{{w}, why="{why}"}}[1h])))', name) for why, name, _ in ended), q(f"max(drop_stored_bytes{{{w}}} / drop_budget_bytes{{{w}}})", "Space used")], interval="1h",
                 overrides=[*(color(name, c) for _, name, c in ended), color("Space used", WARN, unit="percentunit", min=0, max=1, custom__axisPlacement="right", custom__drawStyle="line", custom__lineWidth=2, custom__fillOpacity=0, custom__stacking={"mode": "none"})], about="Space used is what was promised to the shares that exist, of the budget of Drop.")]
OWN = {"drop": drop, "chesskernel": chesskernel, "pixelhub": pixelhub, "media": media, "capoaberto": capoaberto, "capoaberto-staging": capoaberto, "monitoring": monitoring}

def sales():
    w = 'namespace="capoaberto"'
    ev = lambda e: f'round(sum(increase(capoaberto_events_total{{{w}, event=~"{e}"}}[$__range])))'
    grew = lambda m, more="": f'max(max_over_time({m}{{{w}{more}}}[$__range])) - min(min_over_time(({m}{{{w}{more}}} > 0)[$__range:1m]))'
    money = dict(unit="prefix:R$ ", spark=False, defaults={"decimals": 0})
    funnel = [("Previews", "preview_granted|preview_anonymous_granted"), ("Checkouts", "checkout_started"), ("Payments", "payment_confirmed"), ("Reports delivered", "report_ready")]
    return dashboard("capoaberto-product", "Capô Aberto: sales", "Is it selling, and where do people stop?", [
        stat("Sold", (0, 0, 6, 3), f'({grew("capoaberto_gmv_cents_total")}) / 100', about="In this period, from the database.", **{**money, "defaults": {"decimals": 0, "color": {"mode": "fixed", "fixedColor": GOOD}}}),
        stat("Paid to the supplier", (6, 0, 6, 3), f'({grew("capoaberto_provider_cost_cents_recorded")}) / 100', **money),
        stat("New accounts", (12, 0, 6, 3), grew("capoaberto_users_total"), spark=False, defaults={"decimals": 0}),
        stat("Refunded", (18, 0, 6, 3), ev("report_refunded"), spark=False, defaults={"decimals": 0, "color": {"mode": "thresholds"}, "thresholds": steps((None, GOOD), (1, WARN))}),
        ranking("Where people stop", (0, 3, 12, 8), [now(ev(e), name) for name, e in funnel], unit="locale", defaults={"min": 0, "decimals": 0}),
        bars("Payments per hour", (12, 3, 12, 8), [q(f'sum(increase(capoaberto_events_total{{{w}, event="{e}"}}[1h]))', name) for name, e in (("Paid", "payment_confirmed"), ("Given up", "payment_cancelled"))], interval="1h", defaults={"decimals": 0}, overrides=[color("Paid", GOOD), color("Given up", GRAY)]),
    ], tags=("app",), since="now-5d", rollouts='namespace="capoaberto"')

def written(d):
    """One line per panel, so that a change shows as a change of that panel."""
    line = lambda v: json.dumps(v, ensure_ascii=False)
    return "{\n" + ",\n".join(f"{line(k)}: " + ("[\n" + ",\n".join(map(line, v)) + "\n]" if k == "panels" else line(v)) for k, v in d.items()) + "\n}\n"

if __name__ == "__main__":
    out, folders = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "out", {"Homelab": [], "Apps": []}
    for old in out.glob("*/*.json"):
        old.unlink()
    for d in [homelab(), server(), cluster(), traffic(), storage(), delivery(), logbook(), sales(), *map(app, APPS)]:
        folder = "Apps" if "app" in d["tags"] else "Homelab"
        (out / folder).mkdir(parents=True, exist_ok=True)
        (out / folder / f"{d['uid']}.json").write_text(written(d))
        folders[folder].append(f"{folder}/{d['uid']}.json")
    (out / "kustomization.yaml").write_text("# Written by build.py\nnamespace: monitoring\nconfigMapGenerator:\n" + "".join(
        f"  - name: dashboards-{folder.lower()}\n    options: {{ disableNameSuffixHash: true, labels: {{ grafana_dashboard: \"1\" }}, annotations: {{ grafana_folder: {folder} }} }}\n    files:\n" + "".join(f"      - {f}\n" for f in files) for folder, files in folders.items()))
