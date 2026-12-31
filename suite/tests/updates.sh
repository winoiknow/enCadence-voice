#!/usr/bin/env bash
# Updates that work, can't be built, and break their data: updates.sh <folder of a suite 1.0.0>. Needs releases.py on port 8099.
set -uo pipefail
cd "$1" || exit; export ENCADENCE_RELEASES=http://127.0.0.1:8099 ENCADENCE_START_WITHIN=60
sqlite() { docker compose exec -T console python -c "import sqlite3; print(sqlite3.connect('/data/console.db').execute(\"$1\").fetchall())" 2>&1 | tail -1; }
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "BAD  $1: got $2, wanted $3"; fi; }
quiet() { grep -vE 'Creating|Starting|Waiting|Recreat|Stopping|Stopped|Created|Started|Healthy|Running|^ *$|\[\+\]'; }
running() { docker compose ps --format '{{.Service}} {{.Health}}' | sort | tr '\n' ' '; }
all="console healthy s2s healthy speaker healthy tools healthy "
settings=$(sha256sum .env); before=$(sqlite 'select count(*) from sqlite_master')
./encadence update --check | quiet; check "--check only looks" "$(cat VERSION)" 1.0.0

echo "── 1.0.3 can't be built"; ./encadence update --yes --to 1.0.3 2>&1 | quiet | tail -4
check "still 1.0.0" "$(cat VERSION) $(running)" "1.0.0 $all"

echo "── 1.0.2 breaks its data"; time ./encadence update --yes --to 1.0.2 2>&1 | quiet | tail -6
check "back on 1.0.0" "$(cat VERSION) $(running)" "1.0.0 $all"
check "the broken data is gone" "$(docker compose exec -T console ls /data | tr '\n' ' ')$(docker compose exec -T tools ls /data | grep -c broken)" "console.db console.db-shm console.db-wal 0"
check "same settings" "$(sha256sum .env)" "$settings"
check "same tables" "$(sqlite 'select count(*) from sqlite_master')" "$before"

echo "── 1.0.1 is good"; time ./encadence update --yes --to 1.0.1 2>&1 | quiet
check "now 1.0.1" "$(cat VERSION) $(running)" "1.0.1 $all"
check "same settings" "$(sha256sum .env)" "$settings"
ls -A . backups; docker images --format '{{.Repository}}:{{.Tag}}' | grep encadence/ | sort | tr '\n' ' '; echo
