#!/usr/bin/env bash
# Conversations through an installed suite, without real AI services: load.sh <folder of the suite> <callers,callers,…>
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export KEY; KEY=$(sed -nE "s/^S2S_MANAGEMENT_KEY='(.*)'$/\1/p" "$1/.env")
image=$(cd "$1" && docker compose config --images s2s | grep speech2speech)
# The voice comes from a synthesizer, so no person's voice is in this repository.
[ -s "$here/speech.wav" ] || docker run --rm alpine:3 sh -c 'apk add -q espeak-ng sox >&2 &&
  espeak-ng -v en-us -s 150 -w /tmp/a.wav "What is the weather like today?" && sox /tmp/a.wav -r 16000 -c 1 -b 16 /tmp/b.wav && cat /tmp/b.wav' > "$here/speech.wav"
docker run --rm --network encadence -e KEY -v "$here:/tests:ro" --entrypoint python "$image" /tests/load.py /tests/speech.wav "$2" &
load=$!
while kill -0 $load 2>/dev/null; do docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' | grep encadence-; done \
  | awk '{sub("%","",$2); if ($2+0 > cpu[$1]) cpu[$1]=$2+0; mem[$1]=$3} END {for (n in cpu) printf "  %-22s up to %3.0f%% of one core, %s\n", n, cpu[n], mem[n]}'
wait $load
