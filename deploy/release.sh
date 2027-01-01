#!/bin/bash
set -euo pipefail
cd /opt/invoiceflow
release=${1:?Missing release}
[[ $release =~ ^[0-9a-f]{40}$ ]]
exec 9>.deploy.lock
flock -n 9
test -s .env
mkdir -p "releases/$release"
tar -xf - -C "releases/$release" compose.yaml compose.production.yaml
activate() {
  local dir="releases/$1"
  RELEASE="$1" docker compose --project-directory "$PWD" --env-file .env \
    -f "$dir/compose.yaml" -f "$dir/compose.production.yaml" \
    up -d --no-build --wait --wait-timeout 120
}
previous=$(cat current 2>/dev/null || true)
if ! activate "$release"; then
  if [[ -n $previous && $previous != "$release" ]]; then
    activate "$previous"
  fi
  exit 1
fi
echo "$release" > current
