#!/usr/bin/env bash
# Everything that can be checked without the server: manifests, charts with our values, and the small services.
set -euo pipefail
cd "$(dirname "$0")/.."
git ls-files '*kustomization.yaml' | while read -r k; do kustomize build "$(dirname "$k")" >/dev/null || { echo "$k" >&2; exit 1; }; done
python3 tests/charts.py
for t in updates access media-login ops; do python3 "tests/$t-test.py" &> "/tmp/$t.log" || { tail -5 "/tmp/$t.log" >&2; exit 1; }; done
