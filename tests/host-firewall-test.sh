#!/usr/bin/env bash
# Loads the rules from install-firewall.sh in a private network namespace and
# checks what stays reachable. Needs no root and changes nothing on this machine.
set -euo pipefail
SCRIPT="$(cd "$(dirname "$0")/.." && pwd)/bootstrap/install-firewall.sh"
if [[ ${1:-} != inside ]]; then bash -n "$SCRIPT"; exec unshare -Urnm "$0" inside; fi

mount -t tmpfs tmpfs /run
ip link set lo up
for spec in "eth0 203.0.113" "cni0 10.42.0"; do
  read -r dev net <<<"$spec"
  ip netns add "from-$dev"
  ip link add "$dev" type veth peer name peer netns "from-$dev"
  ip addr add "$net.1/24" dev "$dev"; ip link set "$dev" up
  ip -n "from-$dev" addr add "$net.9/24" dev peer; ip -n "from-$dev" link set peer up
done
ip -6 addr add fd00:1::1/64 dev eth0 nodad
ip -n from-eth0 -6 addr add fd00:1::9/64 dev peer nodad

PROBE='
import socket, sys
fam = socket.AF_INET6 if ":" in sys.argv[2] else socket.AF_INET
s = socket.socket(fam, socket.SOCK_STREAM if sys.argv[1] == "tcp" else socket.SOCK_DGRAM); s.settimeout(1)
s.connect((sys.argv[2], int(sys.argv[3])))
if sys.argv[1] == "udp": s.send(b"x"); s.recv(9)
'
python3 -c '
import select, socket
socks = {}
for p in (22, 9100): socks[socket.create_server(("::", p), family=socket.AF_INET6, dualstack_ipv6=True)] = "tcp"
u = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM); u.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0); u.bind(("::", 8472)); socks[u] = "udp"
while True:
    for s in select.select(list(socks), [], [])[0]:
        if socks[s] == "tcp": s.accept()[0].close()
        else: d, a = s.recvfrom(9); s.sendto(d, a)
' & trap 'kill $!' EXIT
sleep 1

expect() { # open|blocked from proto ip port
  local got=blocked run=(ip netns exec "from-$2"); [[ $2 != lo ]] || run=()
  "${run[@]}" python3 -c "$PROBE" "$3" "$4" "$5" 2>/dev/null && got=open
  [[ $got == "$1" ]] || { echo "FAIL: $2 to $4 $3/$5 is $got, expected $1" >&2; exit 1; }
}
for ip in 203.0.113.1 fd00:1::1; do
  expect open eth0 tcp "$ip" 9100   # control: reachable without the rules
  expect open eth0 udp "$ip" 8472
done
sed -n "/^    cat > \"\$RULES\"/,/^EOF/p" "$SCRIPT" | sed '1d;$d' | nft -f -
for ip in 203.0.113.1 fd00:1::1; do
  expect blocked eth0 tcp "$ip" 9100
  expect blocked eth0 udp "$ip" 8472
  expect open eth0 tcp "$ip" 22
done
expect open cni0 tcp 10.42.0.1 9100   # Prometheus scrape
expect open lo tcp 203.0.113.1 9100   # kubelet probe
echo "host firewall: ok"
