#!/usr/bin/env bash
# Puts a real reverse proxy in front of an installed suite, with the settings "./encadence proxy" writes: proxies.sh <suite> <folder> nginx|caddy|traefik
# The folder gets a test certificate for *.suite.test and a .curlrc that finds the names here, for CURL_HOME.
set -euo pipefail
suite=$1 folder=$2 kind=$3
mkdir -p "$folder"; cd "$folder"
if [ ! -f web.pem ]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 -subj "/CN=Test web CA" -addext keyUsage=critical,keyCertSign,cRLSign -keyout webca.key -out webca.pem 2>/dev/null
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -subj "/CN=suite.test" -keyout web.key -out web.csr 2>/dev/null
  openssl x509 -req -in web.csr -CA webca.pem -CAkey webca.key -days 30 -extfile <(echo "subjectAltName=DNS:*.suite.test") -out web.pem 2>/dev/null
  chmod 644 web.key
  for n in console voice phones; do echo "resolve = $n.suite.test:443:127.0.0.1"; done > .curlrc
  echo "cacert = $folder/webca.pem" >> .curlrc
fi
[ -f ca.chain.pem ] || cp webca.pem ca.chain.pem
docker rm -f encadence-test-proxy >/dev/null 2>&1 || true
"$suite/encadence" proxy "$kind" >/dev/null
run() { docker run -d --name encadence-test-proxy --network encadence -p 127.0.0.1:443:443 \
  --network-alias console.suite.test --network-alias voice.suite.test --network-alias phones.suite.test "$@" >/dev/null; }
case $kind in
  nginx) cp "$suite/reverse-proxy-nginx.conf" nginx.conf; chmod 644 nginx.conf ca.chain.pem
    run -v "$folder/nginx.conf:/etc/nginx/conf.d/default.conf:ro" -v "$folder/web.pem:/etc/nginx/certificates/fullchain.pem:ro" \
      -v "$folder/web.key:/etc/nginx/certificates/privkey.pem:ro" -v "$folder/ca.chain.pem:/etc/nginx/certificates/encadence-ca.pem:ro" nginx:stable-alpine;;
  caddy) # The test names have no public certificate, so Caddy gets ours. The rest is as it's written.
    { printf '{\n\tauto_https off\n}\n'; sed -E 's|^([a-z]+\.suite\.test) \{$|https://\1 {\n\ttls /web.pem /web.key|' "$suite/reverse-proxy-Caddyfile" | python3 -c '
import re, sys
print(re.sub(r"\ttls /web.pem /web.key\n\ttls \{", "\ttls /web.pem /web.key {", sys.stdin.read()))'; } > Caddyfile; chmod 644 Caddyfile ca.chain.pem
    run -v "$folder/Caddyfile:/etc/caddy/Caddyfile:ro" -v "$folder/web.pem:/web.pem:ro" -v "$folder/web.key:/web.key:ro" \
      -v "$folder/ca.chain.pem:/etc/caddy/encadence-ca.pem:ro" caddy:2;;
  traefik) cp "$suite/reverse-proxy-traefik.yaml" traefik.yaml; chmod 644 traefik.yaml ca.chain.pem
    printf 'tls:\n  certificates:\n    - {certFile: /web.pem, keyFile: /web.key}\n' > traefik-web.yaml; chmod 644 traefik-web.yaml
    run -v "$folder/traefik.yaml:/dynamic/encadence.yaml:ro" -v "$folder/traefik-web.yaml:/dynamic/web.yaml:ro" -v "$folder/web.pem:/web.pem:ro" -v "$folder/web.key:/web.key:ro" \
      -v "$folder/ca.chain.pem:/etc/traefik/encadence-ca.pem:ro" traefik:v3 --providers.file.directory=/dynamic --entryPoints.websecure.address=:443;;
esac
export CURL_HOME=$folder
for _ in $(seq 40); do curl -fs -o /dev/null https://phones.suite.test/health && exit 0; sleep 0.5; done
docker logs --tail 20 encadence-test-proxy; exit 1
