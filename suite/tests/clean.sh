#!/usr/bin/env bash
# Removes what certificates.sh made, so it can run again from nothing: clean.sh <suite> [folder]
set -uo pipefail
cd "$1" || exit
work=${2:-$HOME/proxy-test}
docker rm -f encadence-test-ca encadence-test-proxy >/dev/null 2>&1
rm -rf certificates compose.override.yaml reverse-proxy-*
sed -i -E "s/^(CA_KEY_FILE|CA_URL|MTLS_PROXY_SECRET)=.*/\1=''/; s/^MTLS=.*/MTLS='off'/" .env
docker compose --progress quiet up -d --wait
docker run --rm -v "$HOME:/h" -v encadence_tools:/t -v encadence_s2s:/s alpine sh -c "rm -rf '/h/${work##*/}'; rm -f /t/ca-* /s/ca-*"
