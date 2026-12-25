# Dashboards

Grafana answers "what happened, and why". [Core](https://core.lab.mateuseap.com) answers "is it well now, and what can I do about it". Nothing is shown in both.

## The set

| Folder | Dashboard | The question it answers |
|--------|-----------|-------------------------|
| Homelab | **Homelab** | Is everything well, and which app is not? Four numbers, two charts, and every app in one table |
| Homelab | **Server** | Is the machine the limit, and which part of it? Six charts on one screen, one of them the time that work lost waiting |
| Homelab | **Cluster** | Which workload misbehaves, and why did it restart? |
| Homelab | **Traffic** | Who is visited, how fast, what fails, and which certificate ends first? |
| Homelab | **Storage** | When does the disk fill, and is the data safe? |
| Homelab | **Delivery** | What was changed, and does the cluster match Git? |
| Homelab | **Logs** | What did it say at that moment? |
| Apps | **One page per app** | Does it answer, how fast, what does it cost, and what went wrong? Some have a section of their own |
| Apps | **Capô Aberto: sales** | Is it selling, and where do people stop? |

Each page fits about one screen of a laptop, and one column on a phone. The row of links on top goes from one to the other and keeps the period. Clicking an app in a table opens its page.

## Colours

The same as in Core. Green is well, amber is worth a look, red is wrong, and these three never name a series. Blue, violet and teal tell series apart, in that order: what does the work, what shows it, what keeps the data. Gray is a helper, or nothing to show.

## Where the numbers come from

| Source | What it gives |
|--------|---------------|
| Traefik | Requests, failures and speed of every app, without touching any app |
| kubelet and kube-state-metrics | CPU, memory, limits, restarts, versions |
| node-exporter | The machine, and the updates of the streaming server |
| cert-manager, ArgoCD | Certificates, and what is away from Git |
| The apps with a `/metrics` | Their own sections: Capô Aberto, ChessKernel, PixelHub, and the projects created from Core |
| Loki | The logs of every app, for three days |

Traefik calls a service `<namespace>-<service>-<port>`, and a rule in `platform/monitoring/values.yaml` turns that into the namespace. A namespace with a hyphen has to be in that rule, and `tests/charts.py` complains when it is not.

## Changing one

Everything comes from [`platform/dashboards/build.py`](../../platform/dashboards/build.py). Nothing is edited in the browser, where they are read only.

```bash
python3 platform/dashboards/build.py    # writes platform/dashboards/out, which is committed
python3 platform/dashboards/check.py    # no overlaps, no dead links, at most 12 panels and two screens
```

A new app is one entry in `APPS`. A section of its own is one function in `OWN`. A project created from Core enters by itself, and leaves when the project is removed.

To run every query against the real server before a pull request, through a tunnel:

```bash
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 19090:9090 &
kubectl -n logging port-forward svc/loki 13100:3100 &
python3 platform/dashboards/check.py platform/dashboards/out http://127.0.0.1:19090 http://127.0.0.1:13100
```

It fails when a query is wrong, and lists the panels that came back empty.

## Alerts

Ten rules in `platform/monitoring/values.yaml` (`additionalPrometheusRulesMap`) replace the 224 of the chart, most of which cannot happen on one server. There is no Alertmanager: Core shows what fires on its first page, with the name split into words (`AppFailing` reads "App failing"), so a name is a sentence. The label `page` says which dashboard explains it. Core already says by itself when an app is down, when the disk is nearly full and when a backup is late, so no rule repeats those.

If the whole server stops, nothing here can tell. That needs a check from outside.
