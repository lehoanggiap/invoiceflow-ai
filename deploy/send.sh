#!/bin/bash
set -euo pipefail
[[ $SSH_HOST =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]+$ ]]
[[ $GITHUB_SHA =~ ^[0-9a-f]{40}$ ]]
: "${TUNNEL_SERVICE_TOKEN_ID:?}" "${TUNNEL_SERVICE_TOKEN_SECRET:?}"
keys=$(mktemp -d)
trap 'rm -rf "$keys"' EXIT
umask 077
printf '%s\n' "${SSH_PRIVATE_KEY:?}" > "$keys/id"
printf '%s %s\n' "$SSH_HOST" "${SSH_HOST_KEY:?}" > "$keys/known_hosts"
unset SSH_PRIVATE_KEY
proxy=cloudflare/cloudflared:2026.12.2@sha256:1984c699f48667554b8249e4f4953bf3d217ec20a9f6974a3770fb79712087e4
docker pull "$proxy"
remote() {
  ssh -T -i "$keys/id" -o BatchMode=yes -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$keys/known_hosts" \
    -o "ProxyCommand=docker run --rm -i -e TUNNEL_SERVICE_TOKEN_ID -e TUNNEL_SERVICE_TOKEN_SECRET $proxy access ssh --hostname %h" \
    "ubuntu@$SSH_HOST" "$@"
}
docker save "invoiceflow-app:$GITHUB_SHA" | gzip | remote 'docker load'
remote 'cat > /opt/invoiceflow/release.sh' < deploy/release.sh
tar -cf - compose.yaml compose.production.yaml | remote "bash /opt/invoiceflow/release.sh $GITHUB_SHA"
