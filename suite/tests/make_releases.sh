#!/usr/bin/env bash
# Makes releases to test with: make_releases.sh <folder> <console> <s2s> <tools>. Each part is a commit on GitHub or a folder.
# 1.0.0 is the suite, 1.0.1 a good update, 1.0.2 one whose database can't start, 1.0.3 one that can't be built.
set -euo pipefail
cd "$(dirname "$0")/.."
out=$1
source_of() {  # source_of repository commit-or-folder [subfolder]
  case $2 in /*) echo "$2${3:+/$3}";; *) echo "https://github.com/winoiknow/$1.git#$2${3:+:$3}";; esac
}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
for version in 1.0.0 1.0.1 1.0.2 1.0.3; do
  rm -rf "$work/suite"; cp -R . "$work/suite"
  sed -i -E "s|(encadence/console:).*|\1$version|; s|https://.*speech2speech.git#v[0-9.]+:speaker-id|$(source_of encadence-speech2speech "$3" speaker-id)|;
    s|https://.*speech2speech.git#v[0-9.]+|$(source_of encadence-speech2speech "$3")|; s|https://.*enCadence-voice.git#v[0-9.]+|$(source_of enCadence-voice "$2")|;
    s|https://.*device-tools.git#v[0-9.]+|$(source_of encadence-device-tools "$4")|" "$work/suite/compose.yaml"
  case $version in
    1.0.2) # The console and tools change their data before they fail, as a broken migration would.
      sed -i "s|^    tmpfs: /tmp\$|&\n    entrypoint: [python, -c, \"open('/data/broken', 'w').write('x'); raise SystemExit('broken on purpose')\"]|" "$work/suite/compose.yaml";;
    1.0.3) sed -i "/encadence\/console:/{n; s|build: .*|build: /nowhere|}" "$work/suite/compose.yaml";;
  esac
  bash "$work/suite/release.sh" "$out/v$version" >/dev/null
done
