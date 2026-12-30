"""Starts each part as its own program, with temporary data, and knows how to make one of each of its items."""

import contextlib
import itertools
import os
import re
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

CODE = Path(__file__).resolve().parents[2]
S2S, TOOLS = CODE / "speech2speech", CODE / "Device-Tools-Server"
START_WITHIN = 60

START_TOOLS = """
import asyncio, os
from dataclasses import replace
from device_tools import __main__, config, server
import logging; logging.basicConfig(level=logging.INFO)
asyncio.run(server.run(replace(config.from_env(), mcp_port=0, admin_port=0, phone_port=int(os.environ["PHONE_PORT"]))))
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Kind:
    """One kind of item, such as phones."""

    path: str
    make: object  # (running, name, owner) -> the answer to the request that made it
    change: dict  # something to change, apart from the name
    owned: bool = True
    unique: bool = True  # whether making a second one with the same name is refused
    times: tuple = ()


@dataclass
class Part:
    name: str
    python: str | None
    folder: Path
    command: list
    kinds: list
    env: dict = field(default_factory=dict)
    data: str = ""  # setting for the data file or folder
    file: str = ""


class Running:
    def __init__(self, part: Part, folder: Path, key: str, **env):
        self.part, self.folder, self.key = part, folder, key
        self.port, self.main_port, self.log = free_port(), free_port(), folder / "log.txt"
        self.secrets: set[str] = {key}
        self._numbers = itertools.count()
        fill = {"PORT": str(self.main_port), "DATA": str(folder / part.file)}
        # Nothing from the settings of whoever runs the test, except what programs need to start.
        keep = {k: v for k, v in os.environ.items() if k.upper() in (
            "PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "LANG")}
        self.env = {**keep, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "UNIFIED_SYSTEM_ACCESS": "True", "MANAGEMENT_API_KEY": key,
                    "MANAGEMENT_PORT": str(self.port), part.data: fill["DATA"], **{k: v.format(**fill) for k, v in part.env.items()}, **env}
        self.command = [part.python, *(c.replace("{PORT}", fill["PORT"]) for c in part.command)]
        self.api = httpx.Client(base_url=f"http://127.0.0.1:{self.port}/manage/v1/", timeout=20,
                                headers={"Authorization": f"Bearer {key}", "Acting-Person": "admin-1"})

    def start(self):
        with open(self.log, "ab") as log:
            self.process = subprocess.Popen(self.command, cwd=self.part.folder, env=self.env, stdout=log, stderr=log, stdin=subprocess.DEVNULL)

    def answers(self, url: str) -> bool:
        with contextlib.suppress(httpx.TransportError):
            return httpx.get(url, timeout=5).status_code < 500
        return False

    def wait_for(self, port: int):
        until = time.monotonic() + START_WITHIN
        while not self.answers(f"http://127.0.0.1:{port}/manage/v1/health"):
            assert self.process.poll() is None, f"{self.part.name} stopped:\n{self.output()[-3000:]}"
            assert time.monotonic() < until, f"{self.part.name} doesn't answer:\n{self.output()[-3000:]}"
            time.sleep(0.2)

    def stop(self):
        self.process.terminate()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def output(self) -> str:
        return self.log.read_text("utf-8", "replace")

    def name(self) -> str:
        return f"thing-{next(self._numbers)}"

    def post(self, path: str, body: dict) -> dict:
        r = self.api.post(path, json=body)
        assert r.status_code == 201, r.text
        return r.json()


@contextlib.contextmanager
def running(part: Part, folder: Path, key: str, **env):
    r = Running(part, folder, key, **env)
    r.start()
    try:
        r.wait_for(r.port if r.env["UNIFIED_SYSTEM_ACCESS"] == "True" else r.main_port)
        yield r
    finally:
        r.stop()
        r.api.close()


# How to make one of each


def connection(r, name, owner=None, **more):
    secret = f"secret-of-{name}-{'x' * 20}"
    r.secrets.add(secret)
    return r.post("connections", {"name": name, "owner": owner, "type": "openai-tts", "url": "http://127.0.0.1:9", "api_key": secret, **more})


def model(r, name, owner=None):
    parts = {role: connection(r, f"{r.name()}-{role}", owner, type=kind, **more)["id"] for role, kind, more in (
        ("llm", "openai-llm", {"model": "m"}), ("stt", "openai-stt", {}), ("tts", "openai-tts", {}))}
    return r.post("models", {"name": name, "owner": owner, "voice": "v", **parts})


def key(r, name, owner=None):
    made = r.post("keys", {"name": name, "owner": owner, "models": [model(r, r.name(), owner)["id"]]})
    r.secrets.add(made["key"])
    return made


def phone(r, name, owner=None):
    """Paired as a real phone would be."""
    code = r.post("pairings", {"name": name, "owner": owner, "tools": ["show_map"]})["code"]
    paired = httpx.post(f"http://127.0.0.1:{r.env['PHONE_PORT']}/pair", json={"code": code}).json()
    r.secrets |= {code, paired["token"]}
    return r.api.get("phones/" + paired["device_id"]).json()


def assistant(r, name, owner=None):
    made = r.post("assistants", {"name": name, "phones": []})
    r.secrets.add(made["key"])
    return made


def voice(r, name, owner=None):
    return r.post("voices", {"name": name, "owner": owner, "language": "en", "consent": {"given_by": "p1"}})


_s2s = os.environ.get("S2S_PYTHON")

PARTS = [
    Part("s2s", _s2s, S2S,
         ["-m", "speech_to_speech.s2s_pipeline", "--mode", "realtime", "--host", "127.0.0.1", "--port", "{PORT}",
          "--stt", "openai-remote", "--tts", "openai-remote", "--llm_backend", "responses-api"],
         [Kind("connections", connection, {"timeout_s": 5}), Kind("models", model, {"voice": "other"}),
          Kind("keys", key, {"owner": "p9"}, times=("last_used",))],
         {"PYTHONPATH": str(S2S / "src"), "S2S_SECRETS_KEY": "s" * 32, "OPENAI_API_KEY": "unused"}, "S2S_DATA_DIR"),
    Part("device-tools-server", os.environ.get("TOOLS_PYTHON"), TOOLS, ["-c", START_TOOLS],
         [Kind("phones", phone, {"tools": []}, unique=False, times=("last_seen",)),
          Kind("assistants", assistant, {"phones": []}, owned=False, times=("last_used",))],
         {"PHONE_PORT": "{PORT}"}, "DB_PATH", "tools.db"),
    Part("speaker-id", os.environ.get("SPEAKER_PYTHON") or _s2s, S2S / "speaker-id",
         ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "{PORT}"],
         [Kind("voices", voice, {"language": "pt"}, times=("created",))],
         {"EMBEDDING_MODEL": "stub", "DIARIZATION_MODEL": "stub"}, "STORE_PATH", "speakers.db"),
]

TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
