#!/usr/bin/env bash
# Runs ON THE SERVER; cd.yml streams it over SSH:  bash -s -- <image> <app_dir>
# Pull -> refresh knowledge base -> start -> smoke test -> keep, or roll back to the last good image.
set -euo pipefail

IMAGE="${1:?usage: deploy_remote.sh <image> <app_dir>}"
DIR="${2:?usage: deploy_remote.sh <image> <app_dir>}"
cd "$DIR"
PREVIOUS="$(cat .last_good_image 2>/dev/null || true)"

smoke() {
  local body=""
  for _ in $(seq 1 30); do
    body="$(curl -fsS http://127.0.0.1:8000/api/health 2>/dev/null || true)"
    if grep -q '"clickhouse":"ok' <<<"$body" && grep -q '"ollama":"ok"' <<<"$body"; then
      echo "healthy: $body"
      return 0
    fi
    sleep 2
  done
  echo "unhealthy: ${body:-no response}"
  return 1
}

echo "Deploying $IMAGE (previous good: ${PREVIOUS:-none})"
export APP_IMAGE="$IMAGE"
docker compose pull app
docker compose up -d clickhouse
docker compose run --rm app python ingest.py   # a failure here stops the deploy; the old app keeps running
docker compose up -d app

if smoke; then
  echo "$IMAGE" > .last_good_image
  echo "Deploy OK"
  exit 0
fi

echo "Smoke test FAILED. Last app logs:"
docker compose logs --tail=50 app || true
if [ -n "$PREVIOUS" ]; then
  echo "Rolling back to $PREVIOUS"
  export APP_IMAGE="$PREVIOUS"
  docker compose up -d app
  if smoke; then echo "Rolled back OK"; else echo "ROLLBACK ALSO UNHEALTHY: investigate now"; fi
fi
exit 1
