#!/usr/bin/env bash
# Installs the enCadence suite in the current folder:
#   mkdir encadence-voice && cd encadence-voice
#   curl -fsSLO https://github.com/winoiknow/enCadence-voice/releases/latest/download/install_encadence_suite.sh
#   bash install_encadence_suite.sh
set -euo pipefail
umask 077

RELEASES=${ENCADENCE_RELEASES:-https://github.com/winoiknow/enCadence-voice/releases}
fail() { printf '%s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = Linux ] || fail "This needs Linux."
[ "$(id -u)" != 0 ] || [ -n "${ENCADENCE_AS_ROOT:-}" ] || fail "Run this as your normal user, not with sudo. That user has to be in the docker group."
for tool in curl tar sha256sum docker; do command -v "$tool" >/dev/null || fail "$tool is missing. What you need first: https://github.com/winoiknow/enCadence-voice/wiki/Before-you-start"; done
[ ! -e encadence ] || fail "The suite is already in this folder. To change it: ./encadence setup. To update it: ./encadence update"
others=$(find . -mindepth 1 -maxdepth 1 ! -name install_encadence_suite.sh | head -3)
[ -z "$others" ] || fail "This folder isn't empty. Make a new one, for example: mkdir encadence-voice && cd encadence-voice"

version=${ENCADENCE_VERSION:-}
if [ -z "$version" ]; then
  latest=$(curl -fsS -m 15 -o /dev/null -w '%{redirect_url}' "$RELEASES/latest") || fail "Can't reach $RELEASES"
  [[ $latest =~ /v([0-9]+\.[0-9]+\.[0-9]+)$ ]] || fail "Can't find the latest version at $RELEASES"
  version=${BASH_REMATCH[1]}
fi
file=encadence-suite-$version.tar.gz
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
echo "Getting enCadence suite $version …"
curl -fsSL -m 120 -o "$work/$file" "$RELEASES/download/v$version/$file" && curl -fsSL -m 30 -o "$work/$file.sha256" "$RELEASES/download/v$version/$file.sha256" || fail "The download failed."
(cd "$work" && sha256sum -c --status "$file.sha256") || fail "The download isn't complete. Try again."
tar -xzf "$work/$file"
rm -rf "$work"; trap - EXIT
[ -t 0 ] || [ $# -gt 0 ] || exec ./encadence setup "$@" < /dev/tty
exec ./encadence setup "$@"
