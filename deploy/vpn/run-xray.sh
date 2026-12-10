#!/usr/bin/env bash
# Recreate the amnezia-xray container exactly like production (as AmneziaVPN set it up on 2026-12-01).
# Keys, clients and server.json live in the docker volume `amnezia-xray-data` and SURVIVE this script.
# Usage on the server (root):  bash run-xray.sh [--rebuild]
#   copy first:  scp deploy/vpn/{Dockerfile,start.sh,run-xray.sh,warp-bridge.sh} root@<SERVER_IP>:/opt/amnezia/amnezia-xray/
set -euo pipefail
NAME=amnezia-xray
PORT=54321
DIR=/opt/amnezia/amnezia-xray
cd "$DIR"

if [ "${1:-}" = "--rebuild" ] || ! docker image inspect "$NAME" >/dev/null 2>&1; then
  docker build --no-cache --pull -t "$NAME" .
fi

docker network inspect amnezia-dns-net >/dev/null 2>&1 || \
  docker network create --driver bridge --subnet=172.29.172.0/24 \
    --opt com.docker.network.bridge.name=amn0 amnezia-dns-net

docker rm -f "$NAME" 2>/dev/null || true
docker run -d --log-driver none --restart always --privileged --cap-add=NET_ADMIN \
  -p "$PORT:$PORT/tcp" -p "$PORT:$PORT/udp" \
  -v amnezia-xray-data:/opt/amnezia/xray \
  --name "$NAME" "$NAME"
docker network connect amnezia-dns-net "$NAME"           # gets 172.29.172.2, reaches WARP at 172.29.172.1:40000

# start.sh is NOT in the image (the image only has a «tail -f» stub): Amnezia copies it in, so do we
docker cp start.sh "$NAME":/opt/amnezia/start.sh
docker exec "$NAME" chmod a+x /opt/amnezia/start.sh
docker restart "$NAME"

sleep 3
docker ps --filter "name=$NAME" --format '{{.Names}} {{.Status}} {{.Ports}}'
docker exec "$NAME" sh -c 'pgrep -x xray >/dev/null && echo "xray: running" || echo "xray: NOT running"'
echo "WARP bridge (only needed for the «warp» routing rule): bash $DIR/warp-bridge.sh"
