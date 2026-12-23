#!/usr/bin/env bash
# Blocks host ports that must never be reachable from outside the node:
#   9100/tcp  node-exporter, unauthenticated host metrics
#   8472/udp  flannel VXLAN, unauthenticated pod network encapsulation
# Idempotent and standalone: safe to re-run on a live node.
#
# Usage: sudo bash install-firewall.sh [install|check|uninstall]
set -euo pipefail

RULES=/etc/homelab/host-firewall.nft
UNIT=/etc/systemd/system/homelab-firewall.service

case ${1:-install} in
  install)
    install -d -m 755 /etc/homelab
    # Own base chain at priority -10: it runs before every iptables chain, so neither the
    # order of the Kubernetes rules nor a failed iptables restore at boot can undo it.
    cat > "$RULES" <<'EOF'
table inet homelab_host
delete table inet homelab_host
table inet homelab_host {
  chain input {
    type filter hook input priority -10; policy accept;
    # lo carries the kubelet probes, cni0 the Prometheus scrape
    iifname { "lo", "cni0" } accept
    tcp dport 9100 counter drop
    # Single node: nothing legitimate arrives. Allow the peer addresses here before adding a node.
    udp dport 8472 counter drop
  }
}
EOF
    cat > "$UNIT" <<EOF
[Unit]
Description=Homelab host firewall (node-exporter and flannel VXLAN)
DefaultDependencies=no
Wants=network-pre.target
Before=network-pre.target shutdown.target
After=local-fs.target
Conflicts=shutdown.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $RULES
ExecReload=/usr/sbin/nft -f $RULES
ExecStop=/usr/sbin/nft delete table inet homelab_host

[Install]
WantedBy=multi-user.target
EOF
    nft -c -f "$RULES"
    systemctl daemon-reload
    systemctl enable -q homelab-firewall.service
    systemctl restart homelab-firewall.service
    "$0" check
    ;;
  check)
    systemctl is-enabled -q homelab-firewall.service
    rules=$(nft list table inet homelab_host)
    grep -q 'tcp dport 9100 counter.*drop' <<<"$rules" && grep -q 'udp dport 8472 counter.*drop' <<<"$rules"
    echo "[firewall] 9100/tcp and 8472/udp blocked from outside the node"
    ;;
  uninstall)
    systemctl disable --now homelab-firewall.service
    rm -f "$RULES" "$UNIT"
    systemctl daemon-reload
    ;;
  *) echo "usage: $0 [install|check|uninstall]" >&2; exit 2 ;;
esac
