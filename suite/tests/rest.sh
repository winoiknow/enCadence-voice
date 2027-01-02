#!/usr/bin/env bash
# Removing, bringing back, other answers, deleting: rest.sh <folder of a suite>. It ends with nothing installed.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd); cd "$1" || exit
export ENCADENCE_RELEASES=http://127.0.0.1:8099 CURL_HOME=$HOME/proxy-test
quiet() { sed 's/\x1b\[[0-9;?]*[A-Za-z]//g' | grep -vE 'Creating|Starting|Waiting|Recreat|Stopping|Stopped|Created|Started|Healthy|Running|Remov|^[[:space:]]*$|\[\+\]'; }
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "BAD  $1: got $2, wanted $3"; fi; }
sign_in() { curl -s -o /dev/null -w '%{http_code}' -H 'X-Encadence: console' -H 'Content-Type: application/json' -d "{\"password\": \"$1\"}" https://console.suite.test/api/session; }
check "signing in through the proxy" "$(sign_in a-long-test-password)" 200
check "a wrong password" "$(sign_in a-long-test-passwort)" 403
docker rm -f encadence-test-proxy encadence-test-ca >/dev/null 2>&1; rm -f compose.override.yaml
keys=$(grep _KEY= .env | grep -v CA_KEY | sha256sum); ./encadence certificates off >/dev/null 2>&1
echo y | ./encadence uninstall 2>&1 | quiet
check "nothing left running" "$(docker ps -aq --filter label=com.docker.compose.project=encadence | wc -l) $(docker images -q 'encadence/*' | wc -l)" "0 0"
check "the data stays" "$(docker volume ls -q | grep -c ^encadence_)" 4
echo "── setup --yes"; time ./encadence setup --yes 2>&1 | quiet | sed -n '/Saved/,/The parts/p'
check "the assistant from before is there" "$(docker compose exec -T tools python -m device_tools assistants | grep -c Before)" 1
check "same keys" "$(grep _KEY= .env | grep -v CA_KEY | sha256sum)" "$keys"
echo "── other answers"; python3 "$here/person.py" 100 "$here/second.txt" ./encadence setup 2>&1 | quiet | sed -n '/Reverse proxy/,/Saved/p;/^Next/,$p'
docker compose config --format json | python3 -c '
import json, sys
c = json.load(sys.stdin)["services"]
for n, part in c.items():
    print(n, *(p.get("host_ip", "EVERYWHERE") + ":" + p["published"] for p in part["ports"]))
print(*(c[n]["environment"][k] or "-" for n, k in (("console", "TRUSTED_PROXIES"), ("console", "LOCAL_ADMIN_LOGON"), ("tools", "ALLOWED_HOSTS"), ("speaker", "PUBLIC_BASE_URL"))))'
check "the secret arrives unchanged" "$(docker compose exec -T console printenv OIDC_CLIENT_SECRET)" 'a-client-$ecret"with\signs'
./encadence status
echo "── deleting"; echo "yes" | ./encadence uninstall --purge | tail -1; echo "delete everything" | ./encadence uninstall --purge 2>&1 | quiet
check "nothing left" "$(docker volume ls -q | grep -c ^encadence_) $(docker network ls | grep -c ' encadence ') $(ls -A | tr '\n' ' ')" "0 0 .lock VERSION backups build.log compose.gpu.yaml compose.phone-helper.yaml compose.yaml defaults encadence failed-update.log install_encadence_suite.sh proxy step-ca "
