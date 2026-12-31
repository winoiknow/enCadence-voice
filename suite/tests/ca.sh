#!/usr/bin/env bash
# A step-ca server to test with, as people would set it up from the guide: ca.sh start <folder>, then ca.sh add <folder> <suite>
set -euo pipefail
folder=$2
case $1 in
  start)
    mkdir -p "$folder"; chmod 777 "$folder"
    docker run -d --name encadence-test-ca --network encadence --network-alias ca.suite.test -p 127.0.0.1:9000:9000 -v "$folder:/home/step" \
      -e DOCKER_STEPCA_INIT_NAME=Test -e DOCKER_STEPCA_INIT_DNS_NAMES=ca.suite.test,localhost smallstep/step-ca:latest >/dev/null
    until docker exec encadence-test-ca step ca health >/dev/null 2>&1; do sleep 0.5; done
    docker exec encadence-test-ca cat certs/root_ca.crt > "$folder.root.pem"
    docker exec encadence-test-ca cat certs/root_ca.crt certs/intermediate_ca.crt > "$folder.chain.pem";;
  add)
    docker exec encadence-test-ca mkdir -p config/templates/certs/x509
    for t in phone voice-device; do docker exec -i encadence-test-ca sh -c "cat > config/templates/certs/x509/$t.tpl" < "$3/step-ca/$t.tpl"; done
    docker exec encadence-test-ca cat config/ca.json | python3 -c '
import json, sys
ca = json.load(sys.stdin)
ca["authority"]["provisioners"] += [json.load(open(f)) for f in sys.argv[1:]]
ca["crl"] = {"enabled": True, "generateOnRevoke": True}
json.dump(ca, sys.stdout)' "$3/certificates/tools-provisioner.json" "$3/certificates/s2s-provisioner.json" > "$folder.json"
    docker exec -i encadence-test-ca sh -c 'cat > config/ca.json' < "$folder.json"
    docker restart encadence-test-ca >/dev/null
    until docker exec encadence-test-ca step ca health >/dev/null 2>&1; do sleep 0.5; done;;
esac
