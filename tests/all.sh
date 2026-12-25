#!/usr/bin/env bash
# Everything that can be checked without the server: manifests, charts with our values, and the small services.
# The parts do not depend on each other, so they run together. Each one writes to a file, shown if it fails.
set -uo pipefail
cd "$(dirname "$0")/.."
out=$(mktemp -d); trap 'rm -rf "$out"' EXIT
manifests() { git ls-files '*kustomization.yaml' | xargs -P4 -I{} sh -c 'kustomize build "$(dirname "{}")" >/dev/null || { echo "{}"; exit 255; }'; }
projects() { for a in apps/*/app.yaml; do [ ! -f "$a" ] || { n=$(basename "$(dirname "$a")"); helm template "$n" charts/app -n "$n" -f "$a" >/dev/null || return 1; }; done; }
dashboards() { python3 -B platform/dashboards/build.py "$out/d" && diff -r "$out/d" platform/dashboards/out && python3 -B platform/dashboards/check.py; }
parts="manifests projects dashboards"
manifests &> "$out/manifests" & pids=$!
projects &> "$out/projects" & pids="$pids $!"
dashboards &> "$out/dashboards" & pids="$pids $!"
for t in charts updates-test access-test media-login-test ops-test changes-test; do
  parts="$parts $t"; python3 "tests/$t.py" &> "$out/$t" & pids="$pids $!"
done
set -- $parts; bad=0
for pid in $pids; do wait "$pid" || { echo "$1 failed:"; tail -8 "$out/$1"; bad=1; } >&2; shift; done
exit $bad
