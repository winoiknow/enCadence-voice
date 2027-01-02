#!/usr/bin/env bash
# The optional autopilot: autopilot.sh <empty folder>. Needs releases.py on port 8099 and no suite. It works without an NVIDIA card:
# first it shows that the suite manages when the model can't start, then the real model runs on the processor. 5 minutes, plus an 8 GB download.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd); cd "$1" || exit
export ENCADENCE_RELEASES=http://127.0.0.1:8099 ENCADENCE_VERSION=1.0.0
quiet() { sed 's/\x1b\[[0-9;?]*[A-Za-z]//g' | grep -vE 'Creating|Starting|Waiting|Recreat|Stopping|Stopped|Created|Started|Healthy|Running|Remov|Pull|Download|Extract|Verifying|^[[:space:]]*$|\[\+\]'; }
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "BAD  $1: got $2, wanted $3"; fi; }
parts() { docker compose ps --format '{{.Service}} {{.Health}}' | grep -v phone-helper | sort | tr '\n' ' '; }
doctor() { ./encadence doctor 2>&1 | quiet | grep -E '[✓!✗] autopilot' || true; }
all="console healthy s2s healthy speaker healthy tools healthy "
# Setup asks about the card only if Docker knows NVIDIA's.
pretend=$(mktemp -d); trap 'rm -rf "$pretend"' EXIT
printf '#!/bin/sh\n%s "$@"\nr=$?\n[ "$1" != info ] || echo nvidia\nexit $r\n' "$(command -v docker)" > "$pretend/docker"; chmod +x "$pretend/docker"
with_card() { PATH=$pretend:$PATH "$@"; }

echo "── a card that containers can't use"
curl -fsSLO $ENCADENCE_RELEASES/download/v1.0.0/install_encadence_suite.sh
with_card python3 "$here/person.py" 900 "$here/autopilot.txt" bash install_encadence_suite.sh 2>&1 | quiet | sed -n '/^Graphics card/,/^Building/p;/^Starting/,/^Next/p;$p'
[ -f .env ] || { echo "BAD  setup failed"; exit 1; }
check "the rest runs" "$(parts)" "$all"
check "the admin password works" "$(docker compose exec -T console python - <<'P'
import urllib.request as u
print(u.urlopen(u.Request("http://localhost:8780/api/session", b'{"password": "a-long-test-password"}', {"X-Encadence": "console", "Content-Type": "application/json"})).status)
P
)" 200

echo "── on the processor"
sed -i '/gpus: all/d' compose.phone-helper.yaml
SECONDS=0; ./encadence start 2>&1 | quiet; echo "started after $SECONDS s; $(doctor)"
until [ "$(docker inspect -f '{{.State.Health.Status}}' encadence-phone-helper-1)" = healthy ] || [ $SECONDS -gt 1200 ]; do sleep 3; done
echo "ready after $SECONDS s; $(doctor)"
[ -s "$here/screen.jpg" ] || docker run --rm alpine:3 sh -c 'apk add -q imagemagick imagemagick-jpeg font-dejavu >&2 && magick -size 360x640 xc:white -font DejaVu-Sans -fill black \
  -pointsize 26 -annotate +20+60 "My account" -pointsize 20 -annotate +20+150 "Name: Mary Poole" -annotate +20+210 "Member since: 2019" -annotate +20+270 "Points: 4170" jpg:-' > "$here/screen.jpg"
docker compose exec -T tools sh -c 'cat > /tmp/screen.jpg' < "$here/screen.jpg"
docker compose exec -T tools python - < "$here/autopilot.py"

echo "── an update, with a card that containers can't use"
./encadence update --yes --to 1.0.1 2>&1 | quiet | tail -4
check "updated" "$(cat VERSION) $(parts)" "1.0.1 $all"

echo "── turned off"
# What setup asks the second time
sed '/password\|Again\|not shown/d; s/^for voice recognition?/new admin password? => n\n&/' "$here/autopilot.txt" > "$pretend/on.txt"
sed 's/^Add it? => y/Add it? => n/' "$pretend/on.txt" > "$pretend/off.txt"
turn() { with_card python3 "$here/person.py" 200 "$pretend/$1.txt" ./encadence setup 2>&1 | quiet | grep -E '^Autopilot is off|^exit'; }
made() { docker volume inspect -f '{{.CreatedAt}}' encadence_phone-helper; }
model=$(made); turn off
check "only the rest runs" "$(docker ps -a --format '{{.Names}}' | grep -c phone-helper) $(parts)" "0 $all"
check "the assistant has no autopilot" "$(docker compose exec -T tools printenv GUI_MODEL_URL | wc -l)" 0
check "its model stays" "$(made)" "$model"
echo "── turned on again"
sed -i '/gpus: all/d' compose.phone-helper.yaml
SECONDS=0; turn on
until [ "$(docker inspect -f '{{.State.Health.Status}}' encadence-phone-helper-1)" = healthy ] || [ $SECONDS -gt 1200 ]; do sleep 1; done
echo "setup and model ready after $SECONDS s; $(doctor)"
check "with the same model" "$(made) $(docker logs encadence-phone-helper-1 2>&1 | grep -ciE 'downloading|download.*%')" "$model 0"
turn off
echo "delete everything" | ./encadence uninstall --purge 2>&1 | quiet | tail -1
check "nothing left" "$(docker volume ls -q | grep '^encadence_' | tr '\n' ' ')$(docker ps -aq --filter label=com.docker.compose.project=encadence | wc -l)" 0
