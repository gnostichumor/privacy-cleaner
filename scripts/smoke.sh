#!/usr/bin/env bash
#
# End-to-end container smoke test (P2-4).
#
# Builds the image, boots it with a throwaway dry-run config + empty DB, and
# exercises the real HTTP surface: /health, /readyz, broker seeding, and the
# job queue (submit -> poll -> done). Dry-run means NO real outbound requests.
#
# Hermetic: uses `docker run` with mounts to a temp dir, so it never touches the
# repo's config.yaml / state.db. Usable locally (`make smoke`) and in CI.
#
# Exits non-zero on the first failed assertion; dumps container logs on failure.
set -euo pipefail

IMAGE="${SMOKE_IMAGE:-open-delete-app:latest}"
CONTAINER="open-delete-smoke-$$"
PORT="${SMOKE_PORT:-18080}"
BASE="http://127.0.0.1:${PORT}"
WORKDIR="$(mktemp -d)"

cleanup() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    echo "::: SMOKE FAILED (exit $status) — container logs follow :::"
    docker logs "$CONTAINER" 2>&1 | tail -50 || true
  fi
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  rm -rf "$WORKDIR"
}
trap cleanup EXIT

# --- Throwaway config: dry-run, localhost SMTP, no API key -------------------
cat > "$WORKDIR/config.yaml" <<'YAML'
profile:
  first_name: "Smoke"
  last_name: "Test"
  email: "smoke@example.test"
  phone: "555-0100"
  addresses:
    - street: "123 Test St"
      city: "Testville"
      state: "TS"
      zip: "00000"
email:
  smtp_host: "localhost"
  smtp_port: 587
  default_template: "TEMPLATE_GENERIC"
options:
  dry_run: true
  log_level: "INFO"
YAML
: > "$WORKDIR/state.db"   # empty file so the mount is a file, not a dir

if [ "${SKIP_BUILD:-0}" = "1" ]; then
  echo "==> Skipping build (SKIP_BUILD=1); using existing $IMAGE"
else
  echo "==> Building image $IMAGE"
  docker build -t "$IMAGE" .
fi

echo "==> Starting container $CONTAINER on $BASE"
docker run -d --name "$CONTAINER" \
  -p "127.0.0.1:${PORT}:8080" \
  -v "$WORKDIR/config.yaml:/app/config.yaml:ro" \
  -v "$WORKDIR/state.db:/app/state.db" \
  "$IMAGE" >/dev/null

echo "==> Waiting for readiness"
for i in $(seq 1 30); do
  if curl -fsS "$BASE/readyz" >/dev/null 2>&1; then break; fi
  sleep 2
  if [ "$i" -eq 30 ]; then echo "FAIL: /readyz never became ready"; exit 1; fi
done

# Capture-then-match (no `curl | grep -q`): under `set -o pipefail`, grep -q
# closes the pipe on first match and curl gets SIGPIPE (exit 141), which
# pipefail turns into a spurious failure on larger bodies. Match the captured
# string with bash globbing instead — no pipe, no flake.
echo "==> /health"
HEALTH="$(curl -fsS "$BASE/health")"
[[ "$HEALTH" == *'"status":"ok"'* ]] || { echo "FAIL: /health -> $HEALTH"; exit 1; }

echo "==> /readyz (deep: DB + scheduler)"
READYZ="$(curl -fsS "$BASE/readyz")"
[[ "$READYZ" == *'"status":"ready"'* ]] || { echo "FAIL: /readyz -> $READYZ"; exit 1; }

echo "==> Seeding brokers"
docker exec "$CONTAINER" python -m scripts.import_brokers

echo "==> Submitting an email broker (dry-run)"
BID="$(curl -fsS "$BASE/api/pipeline" \
  | python3 -c "import sys,json; print(next(r['broker_id'] for r in json.load(sys.stdin) if r['method']=='email'))")"
JOB="$(curl -fsS -X POST "$BASE/api/submit/$BID" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['status']=='queued'; print(d['job_id'])")"
echo "    broker_id=$BID job_id=$JOB"

echo "==> Polling job to terminal"
for i in $(seq 1 30); do
  ST="$(curl -fsS "$BASE/api/jobs/$JOB" \
    | python3 -c "import sys,json; print(json.load(sys.stdin)['status'])")"
  echo "    poll $i: $ST"
  if [ "$ST" = "done" ]; then break; fi
  if [ "$ST" = "failed" ]; then echo "FAIL: job ended failed"; exit 1; fi
  sleep 1
  if [ "$i" -eq 30 ]; then echo "FAIL: job never reached a terminal state"; exit 1; fi
done

echo "==> Dashboard serves HTML"
HTML="$(curl -fsS "$BASE/")"
[[ "$HTML" == *"<html"* || "$HTML" == *"<HTML"* ]] || { echo "FAIL: dashboard HTML"; exit 1; }

echo "==> SMOKE PASSED"
