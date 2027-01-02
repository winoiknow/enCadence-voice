#!/usr/bin/env bash
# Makes the files of a release: release.sh <folder>. The versions are the ones in compose.yaml.
set -euo pipefail
cd "$(dirname "$0")"
out=${1:?which folder?}
version=$(sed -nE 's/^ *image: encadence\/console:(.+)$/\1/p' compose.yaml)
file=encadence-suite-$version.tar.gz
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
mkdir -p "$out"
cp -r compose.yaml compose.gpu.yaml compose.phone-helper.yaml encadence defaults proxy step-ca "$work/"
echo "$version" > "$work/VERSION"
find "$work" -type f -exec sed -i 's/\r$//' {} +
tar -C "$work" --sort=name --owner=0 --group=0 --numeric-owner --mode='u=rwX,go=' -czf "$out/$file" $(cd "$work" && ls -A)
(cd "$out" && sha256sum "$file" > "$file.sha256")
sed 's/\r$//' install_encadence_suite.sh > "$out/install_encadence_suite.sh"
echo "$out/$file"
