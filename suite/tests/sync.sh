#!/usr/bin/env bash
# Puts this folder and the sources next to this repository on a test machine, and makes the test releases there: sync.sh user@machine
set -euo pipefail
cd "$(dirname "$0")/../../.."
ssh=${SSH:-ssh}
for repo in enCadence-voice speech2speech Device-Tools-Server; do git -C $repo ls-files -co --exclude-standard | sed "s|^|$repo/|"; done | tar -cf - -T - \
  | $ssh -o BatchMode=yes "$1" "rm -rf ~/code ~/releases && mkdir ~/code && tar -C ~/code -xf - && cd ~/code && grep -rlI \$'\r' . | xargs -r sed -i 's/\r\$//'
    chmod +x enCadence-voice/suite/encadence && bash enCadence-voice/suite/tests/make_releases.sh ~/releases ~/code/enCadence-voice ~/code/speech2speech ~/code/Device-Tools-Server
    cd enCadence-voice/suite; docker run --rm -v \$PWD:/m:ro -w /m koalaman/shellcheck:stable -S warning -e SC2015,SC2336,SC2046 encadence *.sh tests/*.sh"
