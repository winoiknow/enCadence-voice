"""Runs in the tools container: a pretend phone shows a picture of an app, and an assistant asks for something on autopilot."""
import asyncio
import base64
import json
import time

import httpx
from device_tools.__main__ import db_path
from device_tools.config import TOOLS, Settings
from device_tools.fake_phone import FakePhone, answer
from device_tools.store import Store
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

PICTURE = base64.b64encode(open("/tmp/screen.jpg", "rb").read()).decode()


def respond(tool, args):
    if tool == "control_screen" and args["action"] == "look":
        return {"ok": True, "app": "My account", "can_tap": [], "picture": PICTURE}
    return answer(tool, args)


async def main():
    store = Store(db_path())
    code = store.create_pairing("Test phone", list(TOOLS), Settings.pairing_lifetime)
    paired = await asyncio.to_thread(FakePhone.pair, "http://127.0.0.1:8771", code)
    key = store.add_assistant("Autopilot test", [d.id for d in store.devices()])[1]
    async with FakePhone("http://127.0.0.1:8771", paired["token"], respond) as phone, \
            httpx.AsyncClient(headers={"Authorization": f"Bearer {key}"}, timeout=90) as http, \
            streamable_http_client("http://127.0.0.1:8770/mcp", http_client=http) as (r, w, *_), ClientSession(r, w) as session:
        await session.initialize()
        names = {t.name for t in (await session.list_tools()).tools}
        print("ok  " if {"autopilot", "wait_for_autopilot"} <= names else "BAD ", "the assistant has autopilot")
        started, tool, args = time.monotonic(), "autopilot", {"app": "My account", "goal": "How many points does the user have?"}
        while True:
            result = json.loads((await session.call_tool(tool, {"session_code": phone.code, **args})).content[0].text)
            if result.get("done") is not False or not result["ok"]:
                break
            tool, args = "wait_for_autopilot", {}
        right = "4170" in str(result.get("answer")).replace(",", "")
        print("ok  " if right else "BAD ", f"it read the answer from the picture in {time.monotonic() - started:.0f} s:", result.get("answer") or result)


asyncio.run(main())
