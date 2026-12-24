#!/usr/bin/env bash
# Installs the agent on the server, or repairs it. Run as root. Safe to run again.
# Its code follows main from here on, so this is needed only once.
set -euo pipefail
repo=https://github.com/mateuseap/homelab
if [ ! -d /opt/homelab/.git ]; then
  git clone -q --depth=50 --filter=blob:none --sparse --branch main "$repo" /opt/homelab
fi
git -C /opt/homelab sparse-checkout set agent apps argocd platform projects templates tests updates changes
install -d -m 700 /etc/homelab-agent /var/lib/homelab-agent
# The same token that the ops pod has. Nothing is printed.
k3s kubectl -n ops get secret ops-agent -o jsonpath='{.data.token}' | base64 -d | install -m 600 /dev/stdin /etc/homelab-agent/token
[ -s /etc/homelab-agent/token ]
install -m 644 /opt/homelab/agent/homelab-agent.service /etc/systemd/system/homelab-agent.service
systemctl daemon-reload
systemctl enable -q --now homelab-agent
systemctl restart homelab-agent
sleep 3
systemctl is-active homelab-agent
