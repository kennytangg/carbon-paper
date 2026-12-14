#!/usr/bin/env bash
# Deploy lab.nusacarbon.com: build the dashboard here, ship a minimal build context to the VPS, build the image
# there, and (re)start the container nusacarbon-lab on 127.0.0.1:$LAB_PORT only. The Caddy site block that
# publishes it is a one-time edit (see lab/README.md). Run from anywhere: bash lab/deploy.sh
#
#   LAB_SSH_HOST     ssh host of the VPS            (default mydebian)
#   LAB_REMOTE_DIR   build context on the VPS, in ~  (default nusacarbon-lab)
#   LAB_PORT         host port, bound to 127.0.0.1   (default 3185)
#   SKIP_DASHBOARD_BUILD=1   ship the existing dashboard/out
set -euo pipefail

HOST="${LAB_SSH_HOST:-mydebian}"
REMOTE="${LAB_REMOTE_DIR:-nusacarbon-lab}"
PORT="${LAB_PORT:-3185}"
IMAGE="nusacarbon-lab:latest"
NAME="nusacarbon-lab"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [ "${SKIP_DASHBOARD_BUILD:-0}" != "1" ]; then
  (cd dashboard && npm run build)
fi
for f in dashboard/out/index.html dashboard/out/lab/index.html dashboard/out/systems/index.html dashboard/out/research/index.html dashboard/out/map/index.html; do
  test -f "$f" || { echo "$f is missing: build the dashboard first" >&2; exit 1; }
done

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/lab" "$STAGE/data/estimation/results/ds" "$STAGE/dashboard"
tar -cf - --exclude=__pycache__ --exclude='*.pyc' --exclude=runs distributed | tar -xf - -C "$STAGE"
tar -cf - --exclude=__pycache__ --exclude='*.pyc' lab/controller | tar -xf - -C "$STAGE"
cp lab/__init__.py lab/requirements.txt lab/Dockerfile "$STAGE/lab/"
cp data/estimation/results/ds/trace_model.json "$STAGE/data/estimation/results/ds/"
cp -r dashboard/out "$STAGE/dashboard/out"
git rev-parse --short HEAD > "$STAGE/lab/REVISION" 2>/dev/null || echo unknown > "$STAGE/lab/REVISION"
echo "shipping $(du -sh "$STAGE" | cut -f1) to $HOST:~/$REMOTE (revision $(cat "$STAGE/lab/REVISION"))"

tar -C "$STAGE" -czf - . | ssh "$HOST" "set -e; rm -rf ~/$REMOTE.new; mkdir -p ~/$REMOTE.new; tar -xzf - -C ~/$REMOTE.new; rm -rf ~/$REMOTE; mv ~/$REMOTE.new ~/$REMOTE"

ssh "$HOST" bash -s -- "$REMOTE" "$PORT" "$IMAGE" "$NAME" <<'REMOTE_SCRIPT'
set -euo pipefail
REMOTE="$1"; PORT="$2"; IMAGE="$3"; NAME="$4"
cd ~/"$REMOTE"
if ss -ltn "sport = :$PORT" | grep -q LISTEN && ! docker ps --format '{{.Names}} {{.Ports}}' | grep -q "^$NAME .*:$PORT->"; then
  echo "port $PORT is already used by something other than $NAME" >&2
  exit 1
fi
docker build -q -t "$IMAGE" -f lab/Dockerfile .
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" --init --restart unless-stopped \
  --memory 1g --cpus 1.5 --pids-limit 256 \
  --read-only --tmpfs /tmp:rw,size=16m --mount type=volume,src=nusacarbon-lab-data,dst=/data \
  --cap-drop ALL --security-opt no-new-privileges \
  --log-opt max-size=5m --log-opt max-file=2 \
  -p "127.0.0.1:$PORT:8080" "$IMAGE" >/dev/null
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/lab-api/health" >/dev/null 2>&1; then
    curl -fsS "http://127.0.0.1:$PORT/lab-api/health"
    echo
    docker image prune -f >/dev/null 2>&1 || true
    exit 0
  fi
  sleep 1
done
echo "the container did not become healthy" >&2
docker logs --tail 60 "$NAME" >&2
exit 1
REMOTE_SCRIPT
