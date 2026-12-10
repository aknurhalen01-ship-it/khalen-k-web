#!/usr/bin/env bash
# Host-side bridge so the amnezia-xray container can use Cloudflare WARP (warp-svc in proxy mode, SOCKS5 on
# 127.0.0.1:40000). xray's outbound «warp» points at 172.29.172.1:40000 (the amn0 gateway); this DNATs it to
# 127.0.0.1:40000. Idempotent: every rule is checked first, so running it again never duplicates anything.
# The rules match the subnet / gateway address, not the amn0 interface, so re-creating the docker network keeps them.
# Installed as /opt/amnezia/amnezia-xray/warp-bridge.sh, run by warp-bridge.service (deploy/systemd/).
set -euo pipefail
SUBNET=172.29.172.0/24
GW=172.29.172.1
PORT=40000

sysctl -qw net.ipv4.conf.all.route_localnet=1
iptables -t nat -C PREROUTING -s "$SUBNET" -d "$GW" -p tcp --dport "$PORT" -j DNAT --to-destination "127.0.0.1:$PORT" 2>/dev/null \
  || iptables -t nat -A PREROUTING -s "$SUBNET" -d "$GW" -p tcp --dport "$PORT" -j DNAT --to-destination "127.0.0.1:$PORT"
iptables -C INPUT -s "$SUBNET" -d 127.0.0.1 -p tcp --dport "$PORT" -j ACCEPT 2>/dev/null \
  || iptables -I INPUT -s "$SUBNET" -d 127.0.0.1 -p tcp --dport "$PORT" -j ACCEPT

echo "warp-bridge: rules ok (route_localnet=$(sysctl -n net.ipv4.conf.all.route_localnet)," \
     "warp: $(warp-cli --accept-tos status 2>/dev/null | grep -m1 -o 'Connected\|Disconnected\|Connecting' || echo unknown))"
