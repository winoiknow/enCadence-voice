"""Talking to s2s, the Device Tools Server and speaker-id through their management APIs (API.md)."""

import asyncio
import contextlib
import logging

import httpx

from .config import PartSettings, Settings
from .store import BLOCKED, GONE, Store

log = logging.getLogger("encadence.parts")

SYSTEM = "system"  # Acting-Person for what the console does by itself


class PartProblem(Exception):
    """`message` can be shown to a person."""

    def __init__(self, message: str, code: str = "unreachable", status: int = 502, field: str | None = None, items=()):
        super().__init__(message)
        self.message, self.code, self.status, self.field, self.items = message, code, status, field, list(items)


class Part:
    def __init__(self, settings: PartSettings, timeout: float):
        self.id, self.name = settings.id, settings.name
        self._http = httpx.AsyncClient(base_url=settings.url + "/manage/v1/", timeout=timeout, follow_redirects=False,
                                       trust_env=False, headers={"Authorization": f"Bearer {settings.key}"})

    async def close(self):
        await self._http.aclose()

    async def ask(self, method: str, path: str, person: str, body: dict | None = None, timeout: float | None = None,
                  **more) -> dict:
        """`more` can be params, or files instead of a body."""
        extra = more if timeout is None else {**more, "timeout": timeout}
        try:
            r = await self._http.request(method, path, json=body, headers={"Acting-Person": person}, **extra)
        except httpx.HTTPError as e:
            log.info("%s: %s", self.id, type(e).__name__)
            raise PartProblem(f"{self.name} didn't answer.") from None
        try:
            data = r.json()
        except ValueError:
            data = None
        if r.is_success and isinstance(data, dict):
            return data
        error = data.get("error") if isinstance(data, dict) else None
        if r.status_code == 401:
            raise PartProblem(f"{self.name} refused the console's management key.", "wrong_key")
        if not isinstance(error, dict) or not isinstance(error.get("message"), str):
            raise PartProblem(f"{self.name} gave an answer the console doesn't understand ({r.status_code}).", "strange")
        raise PartProblem(error["message"], str(error.get("code")), r.status_code, error.get("field"), error.get("items") or ())


class Parts:
    def __init__(self, settings: Settings, store: Store):
        self.settings, self.store = settings, store
        self.all = {p.id: Part(p, settings.part_timeout) for p in settings.parts}
        self.import_problem: str | None = None
        self._telling = asyncio.Lock()

    async def close(self):
        for part in self.all.values():
            await part.close()

    @property
    def ready_for_people(self) -> bool:
        """Until the tools server's people are taken over, someone signing in would get a second ID and lose their phones."""
        return "tools" not in self.all or self.store.imported

    async def import_people(self):
        if self.ready_for_people:
            return
        try:
            people = (await self.all["tools"].ask("GET", "people", SYSTEM))["items"]
            if any("subject" not in p or "issuer" not in p or "in_admin_group" not in p for p in people):
                raise PartProblem("The Device Tools Server is too old to hand over its people. Update it first.")
        except PartProblem as e:
            if self.import_problem != e.message:
                log.warning("can't take over the people yet: %s", e.message)
            self.import_problem = e.message
            return
        self.store.import_people(people)
        self.import_problem = None
        log.info("took over %d people from the Device Tools Server", len(people))

    async def tell(self):
        """Pass on who was blocked, unblocked or deleted. What fails stays on the list."""
        async with self._telling:
            by_part: dict[str, list] = {}
            for item in self.store.untold():
                by_part.setdefault(item.part, []).append(item)
            await asyncio.gather(*(self._tell_one_part(self.all[part], items) for part, items in by_part.items()))

    async def _tell_one_part(self, part: Part, items):
        for item in items:
            path = f"people/{item.person}"
            try:
                if item.state == GONE:
                    # Blocked first, so nothing of theirs works even if deleting is refused.
                    await part.ask("PUT", path, SYSTEM, {"blocked": True})
                    await part.ask("DELETE", path, SYSTEM)
                else:
                    await part.ask("PUT", path, SYSTEM, {"blocked": item.state == BLOCKED})
            except PartProblem as e:
                self.store.not_told(item, e.message)
                log.warning("%s hasn't confirmed that %s is %s: %s", part.id, item.person, item.state, e.message)
                if e.code == "unreachable":
                    return  # don't wait for a timeout for each person
            else:
                self.store.told(item)
                log.info("%s confirmed that %s is %s", part.id, item.person, item.state)

    async def run(self):
        while True:
            try:
                await self.import_people()
                await self.tell()
            except Exception:
                log.exception("telling the parts failed; trying again")
            await asyncio.sleep(self.settings.tell_every)

    @contextlib.asynccontextmanager
    async def running(self):
        task = asyncio.create_task(self.run())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await self.close()

    async def status(self) -> list[dict]:
        async def one(part: Part) -> dict:
            try:
                s = await part.ask("GET", "status", SYSTEM)
                return {"id": part.id, "name": part.name, "ok": bool(s.get("ok")), "problem": None,
                        "checks": [{k: c.get(k) for k in ("name", "ok", "detail")} for c in s.get("checks", [])]}
            except PartProblem as e:
                return {"id": part.id, "name": part.name, "ok": False, "problem": e.message, "checks": []}
        return list(await asyncio.gather(*(one(p) for p in self.all.values())))
