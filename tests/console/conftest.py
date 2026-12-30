"""A real console on a real port, with stand-ins for the parts and for the sign-in provider."""

import asyncio
import contextlib
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

sys.path[:0] = [str(Path(__file__).parents[2]), str(Path(__file__).parent)]

from encadence.config import PartSettings, Settings  # noqa: E402
from encadence.parts import Parts  # noqa: E402
from encadence.store import Store  # noqa: E402
from encadence.web import build  # noqa: E402
from fake_provider import CLIENT, SECRET, Provider  # noqa: E402

PASSWORD = "correct horse battery"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@contextlib.asynccontextmanager
async def serve(app, port=0):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    server.capture_signals = contextlib.nullcontext
    task = asyncio.create_task(server.serve())
    while not server.started:
        assert not task.done()
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        await task


class FakePart:
    """Follows API.md as far as people go, and can be told to fail."""

    def __init__(self, name):
        self.key, self.calls, self.people, self.problem = name * 40, [], [], None

    def app(self):
        async def answer(request):
            if request.headers.get("authorization") != f"Bearer {self.key}":
                return JSONResponse({"error": {"code": "unauthorized", "message": "Wrong key"}}, 401)
            path = request.path_params["path"]
            if request.method != "GET":
                body = await request.body()
                self.calls.append((request.method, path, json.loads(body) if body else None))
            if self.problem and (request.method, path.split("/")[0]) in self.problem:
                status, code, message = self.problem[request.method, path.split("/")[0]]
                return JSONResponse({"error": {"code": code, "message": message}} if code else ["?"], status)
            return JSONResponse({"items": self.people} if path == "people" else
                                {"ok": True, "checks": [{"name": "Sessions", "ok": True, "detail": "0 of 8 in use"}]})
        return Starlette(routes=[Route("/manage/v1/{path:path}", answer, methods=["GET", "PUT", "DELETE"])])


class Visitor:
    """A browser: keeps cookies, and reaches the console as https://console.test through a pretend proxy."""

    def __init__(self, base):
        self.http = httpx.AsyncClient(base_url=base, headers={"host": "console.test", "x-forwarded-proto": "https", "x-forwarded-for": "10.0.0.9"})
        self.cookies = {}

    async def go(self, path, method="GET", body=None, **headers):
        if method != "GET":
            headers = {"x-encadence": "console", **headers}
        self.http.cookies.clear()
        r = await self.http.request(method, path, json=body, headers={"cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()), **headers})
        for c in r.headers.get_list("set-cookie"):
            name, _, value = c.split(";")[0].partition("=")
            self.cookies.pop(name, None)
            if value.strip('"'):
                self.cookies[name] = value
        return r

    async def sign_in(self):
        """Through the provider; returns the problem, if any."""
        r = await self.go("/sso/login")
        async with httpx.AsyncClient() as provider:
            to = (await provider.get(r.headers["location"])).headers["location"]
        parts = urlsplit(to)
        assert parts.netloc == "console.test"
        r = await self.go(f"{parts.path}?{parts.query}")
        return parse_qs(urlsplit(r.headers["location"]).query).get("problem", [None])[0]

    async def password(self, password=PASSWORD):
        return await self.go("/api/session", "POST", {"password": password})

    async def role(self):
        return (await self.go("/api/session")).json()["role"]


class Site:
    pass


@pytest.fixture
def site(tmp_path):
    @contextlib.asynccontextmanager
    async def start(known=(), **changes):
        s = Site()
        s.fakes = {name: FakePart(name[0]) for name in ("s2s", "tools", "speaker")}
        s.fakes["speaker"].key = "v" * 40
        s.fakes["tools"].people = list(known)
        s.provider, visitors = Provider(), []
        async with contextlib.AsyncExitStack() as stack:
            await stack.enter_async_context(s.provider.running())
            urls = {n: await stack.enter_async_context(serve(f.app())) for n, f in s.fakes.items()}
            settings = Settings(**{**dict(
                db_path=str(tmp_path / "console.db"), public_url="https://console.test", tell_every=0.05, part_timeout=2,
                parts=tuple(PartSettings(n, f"Part {n}", urls[n], f.key) for n, f in s.fakes.items()),
                oidc_issuer=s.provider.issuer, oidc_client_id=CLIENT, oidc_client_secret=SECRET,
                oidc_admin_group="admins", oidc_user_group="family", oidc_name="Authentik"), **changes})
            s.store = Store(settings.db_path, [p.id for p in settings.parts])
            s.store.set_admin_password(PASSWORD)
            app = build(settings, s.store, Parts(settings, s.store))
            from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
            s.url = await stack.enter_async_context(serve(ProxyHeadersMiddleware(app, "127.0.0.1")))

            def visitor():
                visitors.append(Visitor(s.url))
                return visitors[-1]
            s.visitor = visitor

            async def person(sub, *groups, name=None):
                s.provider.person = {"sub": sub, "name": name or sub, "email": f"{sub}@example.com", "groups": list(groups)}
                v = visitor()
                v.problem = await v.sign_in()
                return v
            s.person = person
            try:
                yield s
            finally:
                for v in visitors:
                    await v.http.aclose()
        s.store.close()
    return start


async def until(check, seconds=5):
    for _ in range(int(seconds / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("that never happened")
