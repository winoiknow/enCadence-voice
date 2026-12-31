#!/usr/bin/env bash
# Device certificates from a real step-ca, through three real reverse proxies: certificates.sh <folder of a suite with *.suite.test names>
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd); suite=$1 work=${2:-$HOME/proxy-test}
export CURL_HOME=$work ENCADENCE_RELEASES=http://127.0.0.1:8099
quiet() { grep -vE 'Creating|Starting|Waiting|Recreat|Stopping|Stopped|Created|Started|Healthy|Running|^ *$|\[\+\]'; }
cd "$suite" || exit
# The suite has to trust the test certificate of the proxy, as it would a real one.
bash "$here/proxies.sh" "$suite" "$work" nginx || exit 1
chmod 755 "$work"; chmod 644 "$work/webca.pem"
printf 'services:\n  tools:\n    environment: {SSL_CERT_FILE: /webca.pem}\n    volumes: ["%s/webca.pem:/webca.pem:ro"]\n' "$work" > compose.override.yaml
echo "── without certificates"
for kind in nginx caddy traefik; do bash "$here/proxies.sh" "$suite" "$work" $kind && ./encadence doctor 2>&1 | sed -n "/outside/,/rest/p" | quiet | sed "s/^/$kind /"; done
echo "── setting up"
bash "$here/ca.sh" start "$work/ca"; cp "$work/ca.chain.pem" "$work/ca.chain.pem.new" 2>/dev/null
echo "resolve = ca.suite.test:9000:127.0.0.1" >> "$work/.curlrc"
printf 'Is that done? => n\n' > "$work/a1"; python3 "$here/person.py" 60 "$work/a1" ./encadence certificates | tail -22
bash "$here/ca.sh" add "$work/ca" "$suite"
# First the mistakes people make: the wrong address, and the intermediate instead of the root.
docker exec encadence-test-ca cat certs/intermediate_ca.crt > "$work/intermediate.pem"
printf '%s\n' 'Is that done? => y' "CA's address => ca.suite.test:9000" "CA's address => https://ca.suite.test:9000/" "root certificate => $work/nothing.pem" \
  "root certificate => $work/intermediate.pem" "root certificate => $work/ca.root.pem" > "$work/a2"
python3 "$here/person.py" 90 "$work/a2" ./encadence certificates 2>&1 | sed -n '/2. Here/,$p' | quiet
export KEY; KEY=$(sed -nE "s/^S2S_MANAGEMENT_KEY='(.*)'$/\1/p" .env)
for kind in nginx caddy traefik; do
  echo "── $kind"
  bash "$here/proxies.sh" "$suite" "$work" $kind || continue
  ./encadence certificates test
  docker run --rm --network encadence -e KEY -v "$here:/tests:ro" -v "$work/webca.pem:/webca.pem:ro" --entrypoint python "$(docker compose config --images s2s | grep speech)" /tests/certificates.py /webca.pem
done
