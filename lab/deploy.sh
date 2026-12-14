#!/usr/bin/env bash
# Deploy lab.nusacarbon.com: build the dashboard here, ship a minimal build context to the VPS, build the image
# there, and (re)start the container nusacarbon-lab on 127.0.0.1:$LAB_PORT only. The Caddy site block that
# publishes it is a one-time edit (see lab/README.md). Run from anywhere: bash lab/deploy.sh
#
#   LAB_SSH_HOST     ssh host of the VPS            (default mydebian)
#   LAB_REMOTE_DIR   build context on the VPS, in ~  (default nusacarbon-lab)
#   LAB_PORT         host port, bound to 127.0.0.1   (default 3185)
#   SKIP_DASHBOARD_BUILD=1   ship the existing dashboard/out
#
# Earth Engine (the map scan): on the VPS the NusaCarbon app's service account key (GOOGLE_SERVICE_ACCOUNT_KEY in
# ~/nusacarbon-web/env/production.env) is written once to ~/$LAB_REMOTE_DIR/secrets/ee.json (mode 600, owned by the
# container user 10001) and mounted read-only at /run/secrets/ee.json. The key is never printed or shipped from here.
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
for f in dashboard/out/index.html dashboard/out/lab/index.html dashboard/out/systems/index.html dashboard/out/research/index.html dashboard/out/map/index.html \
         dashboard/out/maplibre/maplibre-gl-worker.mjs lab/frozen_model/booster.txt lab/frozen_model/meta.json \
         estimation/__init__.py estimation/frozen_cells.py estimation/extract_gee.py; do
  test -f "$f" || { echo "$f is missing: build the dashboard first" >&2; exit 1; }
done

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/lab/frozen_model" "$STAGE/estimation" "$STAGE/data/estimation/results/ds" "$STAGE/dashboard"
tar -cf - --exclude=__pycache__ --exclude='*.pyc' --exclude=runs distributed | tar -xf - -C "$STAGE"
tar -cf - --exclude=__pycache__ --exclude='*.pyc' lab/controller | tar -xf - -C "$STAGE"
cp lab/__init__.py lab/requirements.txt lab/Dockerfile "$STAGE/lab/"
cp lab/frozen_model/booster.txt lab/frozen_model/meta.json "$STAGE/lab/frozen_model/"
cp estimation/__init__.py estimation/frozen_cells.py estimation/extract_gee.py "$STAGE/estimation/"
cp data/estimation/results/ds/trace_model.json "$STAGE/data/estimation/results/ds/"
cp -r dashboard/out "$STAGE/dashboard/out"
git rev-parse --short HEAD > "$STAGE/lab/REVISION" 2>/dev/null || echo unknown > "$STAGE/lab/REVISION"
echo "shipping $(du -sh "$STAGE" | cut -f1) to $HOST:~/$REMOTE (revision $(cat "$STAGE/lab/REVISION"))"

# the secrets folder (the Earth Engine key) moves over to the new context; nothing else of the old one is kept
tar -C "$STAGE" -czf - . | ssh "$HOST" "set -e; rm -rf ~/$REMOTE.new; mkdir -p ~/$REMOTE.new; tar -xzf - -C ~/$REMOTE.new; if [ -d ~/$REMOTE/secrets ]; then mv ~/$REMOTE/secrets ~/$REMOTE.new/secrets; fi; rm -rf ~/$REMOTE; mv ~/$REMOTE.new ~/$REMOTE"

ssh "$HOST" bash -s -- "$REMOTE" "$PORT" "$IMAGE" "$NAME" <<'REMOTE_SCRIPT'
set -euo pipefail
REMOTE="$1"; PORT="$2"; IMAGE="$3"; NAME="$4"
cd ~/"$REMOTE"
if ss -ltn "sport = :$PORT" | grep -q LISTEN && ! docker ps --format '{{.Names}} {{.Ports}}' | grep -q "^$NAME .*:$PORT->"; then
  echo "port $PORT is already used by something other than $NAME" >&2
  exit 1
fi
echo "host memory: $(free -m | awk '/^Mem:/ {print $7 " MB available of " $2 " MB"}')"
docker build -q -t "$IMAGE" -f lab/Dockerfile .

# Earth Engine key for the map scan: written once from the NusaCarbon app's env file, never echoed. The env value
# is a double-quoted dotenv string (\" and \n escapes); after unescaping, the private key holds real newlines,
# hence strict=False.
SECRETS=~/"$REMOTE"/secrets
mkdir -p "$SECRETS"
chmod 700 "$SECRETS"
if [ ! -s "$SECRETS/ee.json" ]; then
  python3 - "$SECRETS" <<'PY'
import json, os, re, sys
out_dir = sys.argv[1]
raw = None
with open(os.path.expanduser("~/nusacarbon-web/env/production.env"), encoding="utf-8") as f:
    for line in f:
        if line.startswith("GOOGLE_SERVICE_ACCOUNT_KEY="):
            raw = line.rstrip("\r\n").split("=", 1)[1]
if not raw:
    sys.exit("GOOGLE_SERVICE_ACCOUNT_KEY is not in ~/nusacarbon-web/env/production.env")
if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
    quote, raw = raw[0], raw[1:-1]
    if quote == '"':
        raw = re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r", "t": "\t"}.get(m.group(1), m.group(1)), raw)
info = json.loads(raw, strict=False)
for k in ("type", "client_email", "private_key", "project_id"):
    if not info.get(k):
        sys.exit(f"the key has no {k}")
tmp = os.path.join(out_dir, "ee.json.tmp")
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(info, f)
os.replace(tmp, os.path.join(out_dir, "ee.json"))
with open(os.path.join(out_dir, "ee.project"), "w") as f:
    f.write(info["project_id"])
print("Earth Engine key written to secrets/ee.json; its project_id is", info["project_id"])
PY
  # readable by the container user (uid 10001) only
  docker run --rm --user 0 --network none -v "$SECRETS":/s --entrypoint chown "$IMAGE" 10001:10001 /s/ee.json
fi
EE_ENV=(-e EE_KEY_FILE=/run/secrets/ee.json)
PROJECT="$(cat "$SECRETS/ee.project" 2>/dev/null || true)"
if [ -n "$PROJECT" ] && [ "$PROJECT" != "nusacarbon" ]; then EE_ENV+=(-e "EE_PROJECT=$PROJECT"); fi

docker rm -f "$NAME" >/dev/null 2>&1 || true
# 2 GB: four workers each load numpy, pandas, lightgbm and earthengine-api for the map scan
docker run -d --name "$NAME" --init --restart unless-stopped \
  --memory 2g --cpus 1.5 --pids-limit 256 \
  --read-only --tmpfs /tmp:rw,size=16m --mount type=volume,src=nusacarbon-lab-data,dst=/data \
  --mount "type=bind,src=$SECRETS/ee.json,dst=/run/secrets/ee.json,readonly" "${EE_ENV[@]}" \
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
