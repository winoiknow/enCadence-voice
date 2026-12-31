#!/usr/bin/env bash
# Everything, from an empty folder to deleting it: all.sh. About 10 minutes, plus the first build. Run sync.sh first.
# Each line should start with "ok" or a check mark. It needs *.suite.test, port 443, 8099 and 9000 on this machine, and no suite.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd); suite=$HOME/suite-test
export ENCADENCE_RELEASES=http://127.0.0.1:8099 ENCADENCE_VERSION=1.0.0
plain() { sed 's/\x1b\[[0-9;?]*[A-Za-z]//g' | grep -vE 'Creating|Starting|Waiting|Recreat|Stopping|Stopped|Created|Started|Healthy|Running|Remov|^[[:space:]]*$|\[\+\]'; }
step() { printf '\n═══ %s (%s s)\n' "$1" "$SECONDS"; }
python3 "$here/releases.py" ~/releases 8099 >/dev/null 2>&1 & trap 'kill $!' EXIT
rm -rf "$suite" "$HOME/proxy-test"; mkdir "$suite"; cd "$suite" || exit; sleep 1
step install; curl -fsSLO $ENCADENCE_RELEASES/latest/download/install_encadence_suite.sh
python3 "$here/person.py" 1800 "$here/first.txt" bash install_encadence_suite.sh 2>&1 | plain | sed -n '/^Building/,/^The rest/p; $p'
echo "── again in the same folder"; bash install_encadence_suite.sh
step updates; bash "$here/updates.sh" "$suite" 2>&1 | plain
step certificates; bash "$here/certificates.sh" "$suite" 2>&1 | plain | grep -E '^(ok|BAD|──| +[✓✗!]|nginx|caddy|traefik|exit)'
step backup; tools() { docker compose exec -T tools python -m device_tools "$@"; }
tools add-assistant Before >/dev/null; ./encadence backup | plain; tools add-assistant After >/dev/null
./encadence restore backups/encadence-1.0.1-*.tar --yes 2>&1 | plain; echo "only Before is left: $(tools assistants | awk '{print $2}' | paste -sd,)"; ls -d certificates
./encadence certificates test 2>&1 | plain | grep -E '[✓✗!]'
step load; bash "$here/load.sh" "$suite" 1,8 2>&1
step rest; bash "$here/rest.sh" "$suite" 2>&1
step "all done"
