"""Conversations through an installed suite, with stand-ins for the speech, voice and AI services.

Runs in the s2s image, on the suite's network (load.sh starts it): load.py <speech.wav> <callers,callers,…>
It makes a model and a key through the management API, talks, and removes them again. Each stand-in answers after about as
long as a good real one, so what's measured on top of BASE is the suite's own time.
"""
import asyncio
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

sys.path.insert(0, "/app/scripts")
import realtime_loadgen as gen  # noqa: E402

STT, LLM, TTS, ROUNDS = 0.25, 0.4, 0.2, 3
BASE = STT + LLM + TTS


class Services(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    calls = dict.fromkeys(("stt", "llm", "tts"), 0)

    def log_message(self, *_):
        pass

    def reply(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        service = "stt" if "transcriptions" in self.path else "tts" if "speech" in self.path else "llm"
        self.calls[service] += 1
        if service == "stt":
            time.sleep(STT)
            self.reply(b'{"text": "What is the weather like today?", "language": "en"}')
        elif service == "tts":
            time.sleep(TTS)
            self.reply(b"\1\0" * 24000, "audio/pcm")
        elif not json.loads(body).get("stream"):
            text = {"type": "output_text", "text": "Ready.", "annotations": []}
            message = {"id": "o", "type": "message", "role": "assistant", "status": "completed", "content": [text]}
            self.reply(json.dumps({"id": "r", "object": "response", "created_at": 0, "model": "m", "output": [message]}).encode())
        else:
            time.sleep(LLM)
            event = {"type": "response.output_text.delta", "item_id": "i", "output_index": 0, "content_index": 0, "sequence_number": 0,
                     "logprobs": [], "delta": "It is sunny and warm today. "}
            self.reply(f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")


async def talk(key, speech, callers):
    sockets = [await gen.connect("s2s", 8765, key) for _ in range(callers)]
    turns = []
    try:
        for _ in range(ROUNDS):
            turns += await asyncio.gather(*(gen.run_turn(ws, speech, tail_silence_ms=3000, timeout=30) for ws in sockets))
    finally:
        await asyncio.gather(*(ws.close() for ws in sockets))
    return gen.summarize(turns), [t.error for t in turns if t.error]


def main():
    server = ThreadingHTTPServer(("0.0.0.0", 9000), Services)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f"http://{socket.gethostbyname(socket.gethostname())}:9000"
    speech = gen.load_wav_16k_mono(sys.argv[1])
    api = httpx.Client(base_url="http://s2s:8766/manage/v1/", timeout=30,
                       headers={"Authorization": f"Bearer {os.environ['KEY']}", "Acting-Person": "load-test"})
    made = []

    def make(kind, **what):
        r = api.post(kind, json=what)
        assert r.status_code == 201, r.text
        made.append(f"{kind}/{r.json()['id']}")
        return r.json()

    failed = False
    try:
        parts = {role: make("connections", name=f"load-{role}", type=f"openai-{role}", url=here + ("/v1" if role == "llm" else ""),
                            **({"model": "m"} if role == "llm" else {}))["id"] for role in ("stt", "llm", "tts")}
        model = make("models", name="load-test", voice="v", speakers="all", **parts)["id"]
        key = make("keys", name="load-test", models=[model])["key"]
        print(f"The stand-ins take {BASE:.2f} s of each answer.")
        for callers in map(int, sys.argv[2].split(",")):
            found, errors = asyncio.run(talk(key, speech, callers))
            failed |= found.success_rate < 1
            print(f"{callers:3} at once: {found.ok} of {found.n} answered, first sound after {found.p50:.2f} s (slowest {found.max:.2f} s) {errors[:2] or ''}", flush=True)
        print("calls:", Services.calls)
    finally:
        for item in reversed(made):
            r = api.delete(item)
            if r.status_code >= 300:
                print("not removed:", item, r.text)
    raise SystemExit(failed)


main()
