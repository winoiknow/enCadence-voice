"""A device's certificate through the real reverse proxy, for conversations. Runs in the s2s image on the suite's network:
certificates.py <webca.pem>, with the management key in KEY. The model isn't used, so nothing has to answer."""
import asyncio
import base64
import json
import os
import ssl
import sys
import tempfile
from urllib.parse import quote

import httpx
import websockets
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

VOICE = "voice.suite.test"
api = httpx.Client(base_url="http://s2s:8766/manage/v1/", timeout=30, headers={"Authorization": f"Bearer {os.environ['KEY']}", "Acting-Person": "test"})
made, wrong = [], []


def make(kind, **what):
    r = api.post(kind, json=what)
    assert r.status_code == 201, r.text
    made.append(f"{kind}/{r.json()['id']}")
    return r.json()


def tls(identity=None):
    context = ssl.create_default_context(cafile=sys.argv[1])
    if identity:
        with tempfile.NamedTemporaryFile("w", suffix=".pem") as f:
            f.write(identity)
            f.flush()
            context.load_cert_chain(f.name)
    return context


def request():
    key = ec.generate_private_key(ec.SECP256R1())
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, SHA256()).public_bytes(Encoding.PEM).decode()
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode(), csr


async def connect(key, identity=None, **headers):
    """What the server says first: the event types, or the reason it hung up."""
    try:
        async with websockets.connect(f"wss://{VOICE}/v1/realtime", ssl=tls(identity), additional_headers={"Authorization": f"Bearer {key}", **headers}) as ws:
            events = []
            while "session.created" not in events:
                events.append(json.loads(await asyncio.wait_for(ws.recv(), 20))["type"])
            return events
    except websockets.ConnectionClosed as e:
        return e.rcvd.reason if e.rcvd else "closed"


def expect(what, got, wanted):
    print("ok  " if got == wanted else "BAD ", what, "" if got == wanted else f"\n     got {got}, wanted {wanted}")
    if got != wanted:
        wrong.append(what)


async def main():
    parts = {role: make("connections", name=f"certs-{role}", type=f"openai-{role}", url="http://127.0.0.1:9", **({"model": "m"} if role == "llm" else {}))["id"]
             for role in ("stt", "llm", "tts")}
    model = make("models", name="certs", voice="v", certificates="optional", **parts)
    key = make("keys", name="certs", models=[model["id"]])["key"]
    other = make("keys", name="certs-other", models=[model["id"]])["key"]
    expect("the key alone gets in at first", await connect(key), ["session.created"])
    async with httpx.AsyncClient(verify=tls(), base_url=f"https://{VOICE}", timeout=30) as http:
        identities = []
        for k in (key, other):
            private, csr = request()
            r = await http.post("/v1/certificate", json={"csr": csr}, headers={"Authorization": f"Bearer {k}"})
            assert r.status_code == 200, r.text
            identities.append(r.json()["certificate"] + private)
    mine, theirs = identities
    protected = ["s2s.security", "session.created"]
    expect("its certificate is recognized", await connect(key, mine), protected)
    expect("then the key alone is refused", await connect(key), "certificate_required")
    expect("another device's certificate is refused", await connect(key, theirs), "certificate_mismatch")
    pem = mine[:mine.index("-----END CERTIFICATE-----") + 26]
    bare = base64.b64encode(x509.load_pem_x509_certificate(pem.encode()).public_bytes(Encoding.DER)).decode()
    for says, where in (("SUCCESS", "X-Client-Cert"), ("TRAEFIK", "X-Forwarded-Tls-Client-Cert")):
        for value in (quote(pem), bare):
            forged = {"X-Client-Verify": says, where: value}
            expect(f"a made-up {where} is refused", await connect(key, **forged), "certificate_required")
            expect("also with a guessed secret", await connect(key, **forged, **{"X-Client-Proxy": "x" * 64}), "certificate_required")
    expect("the real one still works", await connect(key, mine), protected)


try:
    asyncio.run(main())
finally:
    for item in reversed(made):
        api.delete(item)
raise SystemExit(bool(wrong))
