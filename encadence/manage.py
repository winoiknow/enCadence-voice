"""Devices, models, backend services, API keys, voices and assistants.

They live in the parts. What the console adds is who may see and change them: the parts do whatever it asks, so
every rule is checked here, before asking.

- Admins may do everything.
- Everyone manages what they own: their devices and their voice. Builders also own models, services and API keys.
- A model can be used by its owner, and by whom an admin allowed. The same goes for building with a service.
- What someone owns never uses more than its owner may.
"""

import asyncio
import logging
import re
import secrets
import time
from dataclasses import dataclass, field

import segno
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import Settings
from .parts import PartProblem, Parts
from .requests import Refused, Visitor, read_body, read_bytes
from .store import ADMIN, BLOCKED, BUILDER, EVERYONE, PHONE, PROGRAM, SPEAKER, Account, Store

ROLE_OF = {"openai-llm": "llm", "hermes": "llm", "openai-stt": "stt", "openai-tts": "tts", "minimax": "tts", "elevenlabs": "tts"}
SERVICES = ("llm", "stt", "tts")
TEST_WITHIN = 90
MAX_RECORDING = 20 * 1024 * 1024
CODE_LETTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # without 0, 1, I and O
CODE_LENGTH = 12
PAIRS_WITHIN = 660  # as long as the tools server's pairing codes work, and a little more
IN_PERSON = "in-person:"  # before the ID of the admin who was there when someone agreed

log = logging.getLogger("encadence.manage")

SERVICE_FIELDS = {"name", "url", "api_key", "model", "language", "path", "sample_rate", "group_id", "output_format",
                  "max_concurrent", "max_wait_s", "timeout_s", "revision"}
MODEL_FIELDS = {"name", *SERVICES, "voice", "speed", "speakers", "certificates", "stream_batch_sentences", "revision"}


@dataclass
class Setup:
    """A code that sets up one phone or room speaker. Only in memory: after a restart, make a new one."""
    id: str
    code: str
    name: str
    owner: str | None
    models: list[str]
    tools: list[str]
    expires: float
    key: str | None = None      # the s2s key it made
    phones_before: set[str] = field(default_factory=set)
    phone: str | None = None
    agents: dict[str, str] = field(default_factory=dict)  # which may use the phone, with their names
    agents_ready: bool = False
    kind: str = PHONE


def _names(ids, items: dict) -> str:
    names = [items[i]["name"] for i in ids if i in items]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _strings(value, field_name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Refused(400, "Send a list.", field_name)
    return list(dict.fromkeys(value))


def _only(data: dict, allowed: set[str]) -> dict:
    if extra := set(data) - allowed:
        raise Refused(400, f"{sorted(extra)[0]} can't be set here.", sorted(extra)[0])
    return data


class Manage:
    def __init__(self, settings: Settings, store: Store, parts: Parts):
        self.settings, self.store, self.parts = settings, store, parts
        self.changing = asyncio.Lock()
        self.setups: dict[str, Setup] = {}
        self.waiting: set[asyncio.Task] = set()  # for phones to pair

    # Asking the parts

    def has(self, part: str) -> bool:
        return part in self.parts.all

    async def ask(self, part: str, method: str, path: str, who: Visitor, body: dict | None = None, **more) -> dict:
        if not self.has(part):
            raise Refused(404, "This isn't connected to the console.")
        return await self.parts.all[part].ask(method, path, who.id, body, **more)

    async def items(self, part: str, kind: str, who: Visitor) -> dict[str, dict]:
        return {i["id"]: i for i in (await self.ask(part, "GET", kind, who))["items"]} if self.has(part) else {}

    async def lists(self, who: Visitor, *kinds: str) -> list[dict[str, dict]]:
        """Several lists of s2s at once."""
        return list(await asyncio.gather(*(self.items("s2s", k, who) for k in kinds)))

    # Rights

    def may(self, person: Account | None, thing: dict, access: dict[str, set[str]]) -> bool:
        """Whether this person may use a model, or build with a service. None is the household, which admins manage."""
        if person is None or person.role == ADMIN or thing["owner"] == person.id:
            return True
        return bool({person.id, EVERYONE} & access.get(thing["id"], set()))

    def sees(self, who: Visitor, thing: dict, access) -> bool:
        return who.admin or self.may(who.account, thing, access)

    def owner(self, value) -> Account | None:
        """Who will own something. Only an admin gets to choose, so whether they're asking is checked before."""
        if value is None:
            return None
        account = self.store.account(value) if isinstance(value, str) else None
        if account is None or not account.approved:
            raise Refused(400, "That person doesn't have access.", "owner")
        return account

    def mine(self, who: Visitor, thing: dict | None) -> dict:
        """What isn't theirs doesn't exist for them."""
        if thing is None or not (who.admin or thing["owner"] == who.id):
            raise Refused(404, "That doesn't exist, or was removed.")
        return thing

    def check_models(self, owner: Account | None, ids: list[str], models: dict, access):
        if not ids:
            raise Refused(400, "Choose at least one model.", "models")
        if unknown := [i for i in ids if i not in models or not self.may(owner, models[i], access)]:
            who = owner.name if owner else "They"
            known = _names(unknown, models)
            raise Refused(400, f"{who} may not use {known}. An admin can allow it under People." if known
                          else "One of those models doesn't exist.", "models")

    def check_services(self, owner: Account | None, model: dict, services: dict, access):
        for role in SERVICES:
            service = services.get(model.get(role))
            if service is None or ROLE_OF[service["type"]] != role:
                raise Refused(400, "Choose a service.", role)
            if not self.may(owner, service, access):
                raise Refused(400, f"{owner.name} may not build with {service['name']}. An admin can allow it under People.", role)

    async def still_allowed(self, who: Visitor, access: dict[str, set[str]], people: list[Account]):
        """Refuses a change that would leave someone with a device or model that uses more than they may."""
        keys, models, services = await self.lists(who, "keys", "models", "connections")
        problems = []
        for person in people:
            for k in keys.values():
                if k["owner"] == person.id:
                    problems += [f"{k['name']} uses {models[m]['name']}" for m in k["models"]
                                 if m in models and not self.may(person, models[m], access)]
            for m in models.values():
                if m["owner"] == person.id:
                    problems += [f"{m['name']} is built with {services[m[r]]['name']}" for r in SERVICES
                                 if m[r] in services and not self.may(person, services[m[r]], access)]
        if problems:
            raise Refused(409, f"{'. '.join(p[0].upper() + p[1:] for p in problems[:4])}. Change that first, or choose No access to stop everything at once.")

    async def new_access(self, account: Account, role: str, things) -> dict[str, set[str]] | None:
        """What to save when someone's role or rights change. None: nothing."""
        if not self.has("s2s") or role == BLOCKED:
            return None  # blocking stops everything, and must not depend on anything else
        access = self.store.access()
        if things is not None:
            wanted = _strings(things, "access")
            models, services = await self.lists(VISITOR, "models", "connections")
            if any(t not in models and t not in services for t in wanted):
                raise Refused(409, "One of those was deleted in the meantime. Reload the page.")
            for t in {*models, *services}:
                access.setdefault(t, set()).discard(account.id)
            for t in wanted:
                access.setdefault(t, set()).add(account.id)
        if things is not None or (account.role == ADMIN and role != ADMIN):
            after = Account(account.id, account.name, account.email, role, account.in_admin_group, account.last_sign_in)
            await self.still_allowed(VISITOR, access, [after])
        return access if things is not None else None

    async def give_access(self, who: Visitor, thing: str, value, everyone: bool) -> dict[str, set[str]]:
        """Returns all rights as they would be. `thing` is empty for something that is still to be made."""
        people = {EVERYONE} if everyone and value == "everyone" else set(_strings(value, "access"))
        if any(p != EVERYONE and self.store.account(p) is None for p in people) or (EVERYONE in people and not everyone):
            raise Refused(400, "One of those people doesn't exist.", "access")
        access = {**self.store.access(), thing: people}
        await self.still_allowed(who, access, [a for a in self.store.accounts() if a.approved])
        return access

    def save_new(self, rights: dict[str, set[str]] | None, thing: str):
        if rights is not None:
            rights[thing] = rights.pop("")
            self.store.set_access(rights)

    def person_name(self, person: str | None) -> str | None:
        account = person and self.store.account(person)
        return account.name if account else None

    # Devices: an s2s key, a phone in the tools server, or both

    async def joined(self, who: Visitor) -> list[dict]:
        keys, phones, sessions = await asyncio.gather(
            self.items("s2s", "keys", who), self.items("tools", "phones", who),
            self.ask("s2s", "GET", "sessions", who) if self.has("s2s") else asyncio.sleep(0, {"items": []}))
        self.find_new_phones(phones)
        known, talking, rows, used = self.store.devices(), {}, [], set()
        for s in sessions["items"]:
            talking.setdefault(s["key"], s)
        for k in keys.values():
            kind, phone_id = known.get(k["id"], (None, None))
            certificate = (k["certificate"] or {}).get("name")
            phone = phones.get(certificate) or phones.get(phone_id)
            if phone and (phone["id"] in used or (k["owner"] and phone["owner"] and k["owner"] != phone["owner"])):
                phone = None  # two people's: joined, one could change what belongs to the other
            if phone:
                used.add(phone["id"])
            rows.append({"id": k["id"], "name": k["name"], "owner": k["owner"] or (phone and phone["owner"]), "kind": PHONE if phone else kind or SPEAKER, "key": k, "phone": phone,
                         "session": talking.get(k["id"])})
        rows += [{"id": p["id"], "name": p["name"], "owner": p["owner"], "kind": PHONE, "key": None, "phone": p, "session": None}
                 for p in phones.values() if p["id"] not in used]
        return sorted(rows, key=lambda r: r["name"].casefold())

    def device_view(self, d: dict) -> dict:
        key, phone, s = d["key"], d["phone"], d["session"]
        return {
            "id": d["id"], "name": d["name"], "kind": d["kind"], "owner": d["owner"], "owner_name": self.person_name(d["owner"]),
            "phone_id": phone and phone["id"],
            "key": key and {"revision": key["revision"], "models": key["models"], "last_used": key["last_used"], "certificate": key["certificate"]},
            "phone": phone and {k: phone.get(k) for k in ("revision", "tools", "online", "last_seen", "model", "app_version", "certificate", "blocked")},
            "session": s and {k: s[k] for k in ("id", "model", "state", "connected_at", "turns")}}

    async def device(self, request: Request) -> dict:
        found = [d for d in await self.joined(request.state.who) if d["id"] == request.path_params["id"]]
        return self.mine(request.state.who, found[0] if found else None)

    async def devices(self, request: Request):
        who = request.state.who
        rows = await self.joined(who)
        about = await self.ask("tools", "GET", "about", who) if self.has("tools") else {"tools": []}
        self.forget_old_setups()
        return JSONResponse({
            "tools": about["tools"], "items": [self.device_view(d) for d in rows if d["kind"] != PROGRAM and (who.admin or d["owner"] == who.id)],
            "setups": [self.setup_view(s) for s in self.setups.values() if not s.key and (who.admin or s.owner == who.id)],
            "can_set_up": bool(self.settings.public_url and self.settings.realtime_url and self.has("s2s"))})

    async def change_device(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), {"name", "owner", "models", "tools", "kind", "key_revision", "phone_revision"})
        d = await self.device(request)
        if not who.admin and {"owner", "kind"} & set(data):
            raise Refused(403, "Only an admin can change that.")
        owner = self.owner(data["owner"]) if "owner" in data else self.owner(d["owner"]) if d["owner"] else None
        common = {k: data[k] for k in ("name", "owner") if k in data}
        if d["key"]:
            models, access = await self.items("s2s", "models", who), self.store.access()
            wanted = _strings(data["models"], "models") if "models" in data else d["key"]["models"]
            self.check_models(owner, wanted, models, access)
            if "kind" in data and data["kind"] not in (PHONE, SPEAKER, PROGRAM):
                raise Refused(400, "That isn't a kind of device.", "kind")
            await self.ask("s2s", "PATCH", f"keys/{d['key']['id']}", who, {"revision": data.get("key_revision"), "models": wanted, **common})
            if "kind" in data:
                self.store.set_device(d["key"]["id"], data["kind"], d["phone"] and d["phone"]["id"])
        if d["phone"]:
            change = {**common, **({"tools": _strings(data["tools"], "tools")} if "tools" in data else {})}
            try:
                await self.ask("tools", "PATCH", f"phones/{d['phone']['id']}", who, {"revision": data.get("phone_revision"), **change})
            except PartProblem as e:
                raise (PartProblem(f"Saved for conversations, but not for phone actions: {e.message}", e.code, e.status) if d["key"] else e) from None
        return JSONResponse({"ok": True})

    async def remove_device(self, request: Request):
        who, d = request.state.who, await self.device(request)
        for part, path in (("tools", d["phone"] and f"phones/{d['phone']['id']}"), ("s2s", d["key"] and f"keys/{d['key']['id']}")):
            if path:
                try:
                    await self.ask(part, "DELETE", path, who)
                except PartProblem as e:
                    if e.code != "not_found":
                        raise
        if d["key"]:
            self.store.forget_device(d["key"]["id"])
        return JSONResponse({"ok": True})

    async def reset_certificate(self, request: Request):
        who, d = request.state.who, await self.device(request)
        if d["phone"] and d["key"]:  # so that they still belong together without the certificate
            self.store.set_device(d["key"]["id"], PHONE, d["phone"]["id"])
        if d["key"]:
            await self.ask("s2s", "DELETE", f"keys/{d['key']['id']}/certificate", who)
        if d["phone"] and d["phone"].get("certificate"):
            await self.ask("tools", "DELETE", f"phones/{d['phone']['id']}/certificate", who)
        return JSONResponse({"ok": True})

    async def replace_key(self, request: Request):
        who, d = request.state.who, await self.device(request)
        if not d["key"]:
            raise Refused(409, "This phone isn't set up for conversations.")
        if d["kind"] == PROGRAM:
            self.builders_only(who)
        made = await self.ask("s2s", "POST", f"keys/{d['key']['id']}/replace", who)
        return JSONResponse(await self.key_answer(who, made), 201)

    async def key_answer(self, who: Visitor, made: dict) -> dict:
        models = await self.items("s2s", "models", who)
        first = models.get(made["models"][0], {}).get("name")
        return {"id": made["id"], "name": made["name"], "key": made["key"], "url": self.settings.realtime_url or None, "model": first}

    # Keys: for programs, and for room speakers that can't use a setup code

    @staticmethod
    def builders_only(who: Visitor):
        if who.role not in (BUILDER, ADMIN):
            raise Refused(403, "You don't have access to this.")

    async def keys(self, request: Request):
        who = request.state.who
        return JSONResponse({"items": [self.device_view(d) for d in await self.joined(who)
                                       if d["kind"] == PROGRAM and (who.admin or d["owner"] == who.id)]})

    async def add_key(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), {"name", "owner", "models", "kind"})
        kind = data.get("kind")
        if kind not in (PROGRAM, SPEAKER):
            raise Refused(400, "That isn't a kind of device.", "kind")
        if kind == PROGRAM:
            self.builders_only(who)
        owner = self.owner(data.get("owner")) if who.admin else who.account
        wanted = _strings(data.get("models"), "models")
        self.check_models(owner, wanted, await self.items("s2s", "models", who), self.store.access())
        made = await self.ask("s2s", "POST", "keys", who, {"name": data.get("name"), "owner": owner and owner.id, "models": wanted})
        self.store.set_device(made["id"], kind)
        return JSONResponse(await self.key_answer(who, made), 201)

    # Setup codes: one QR code for conversations and phone actions

    def forget_old_setups(self):
        now = time.monotonic()
        for s in [s for s in self.setups.values() if s.expires + (3600 if s.key else 0) < now]:
            del self.setups[s.id]

    def setup_view(self, s: Setup) -> dict:
        return {"id": s.id, "name": s.name, "owner": s.owner, "owner_name": self.person_name(s.owner), "used": s.key is not None, "kind": s.kind,
                "seconds_left": max(0, round(s.expires - time.monotonic()))}

    def the_setup(self, request: Request) -> Setup:
        self.forget_old_setups()
        s = self.setups.get(request.path_params["id"])
        if s is None or not (request.state.who.admin or s.owner == request.state.who.id):
            raise Refused(404, "This code has expired or was cancelled.")
        return s

    async def add_setup(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), {"name", "owner", "models", "tools", "agents", "kind"})
        kind = data.get("kind", PHONE)
        if kind not in (PHONE, SPEAKER):
            raise Refused(400, "That isn't a kind of device.", "kind")
        if kind == SPEAKER and {"tools", "agents"} & set(data):
            raise Refused(400, "That's only for phones.", "kind")
        if "agents" in data and not who.admin:
            raise Refused(403, "Only an admin can choose which agents may use a phone.", "agents")
        if not (self.settings.public_url and self.settings.realtime_url):
            raise Refused(409, "Set PUBLIC_URL and REALTIME_URL on the console first.")
        name = " ".join(data["name"].split()) if isinstance(data.get("name"), str) else ""
        if not name or len(name) > 40 or not name.isprintable():
            raise Refused(400, "Give it a name of up to 40 characters.", "name")
        owner = self.owner(data.get("owner")) if who.admin else who.account
        keys, models = await self.lists(who, "keys", "models")
        if any(k["name"] == name for k in keys.values()):
            raise Refused(409, f"There already is one named {name}.", "name")
        wanted = _strings(data.get("models"), "models")
        self.check_models(owner, wanted, models, self.store.access())
        agents, known = _strings(data.get("agents", []), "agents"), {}
        if agents:
            known = await self.items("tools", "assistants", who)
            if any(a not in known for a in agents):
                raise Refused(409, "One of those agents was removed in the meantime. Reload the page.", "agents")
        self.forget_old_setups()
        code = "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))
        s = Setup(secrets.token_hex(8), code, name, owner and owner.id, wanted, _strings(data.get("tools", []), "tools"),
                  time.monotonic() + self.settings.setup_lifetime, agents={a: known[a]["name"] for a in agents}, kind=kind)
        self.setups[s.id] = s
        return JSONResponse(self.setup_view(s), 201)

    async def setup(self, request: Request):
        s = self.the_setup(request)
        found = {"talks": False, "acts": False, "device": s.key}
        if s.key:
            for d in await self.joined(request.state.who):
                if d["id"] == s.key:
                    found = {"talks": bool(d["key"]["last_used"]), "acts": bool(d["phone"] and d["phone"]["online"]), "device": d["id"]}
        else:
            shown = "-".join(s.code[i:i + 4] for i in range(0, CODE_LENGTH, 4))
            link = f"voiceassistant://setup?server={self.settings.public_url.replace(':', '%3A').replace('/', '%2F')}&code={s.code}"
            found |= {"code": shown, "server": self.settings.public_url.removeprefix("https://")}
            if s.kind == PHONE:  # speakers have no camera
                found |= {"qr": segno.make(link, error="m").svg_data_uri(scale=5, border=3, light="#fff")}
        return JSONResponse({**self.setup_view(s), "phone_actions": s.kind == PHONE and self.has("tools"),
                             "agents": list(s.agents.values()), "agents_ready": s.agents_ready, **found})

    async def cancel_setup(self, request: Request):
        s = self.the_setup(request)
        if s.key:
            raise Refused(409, "This code was already used. Remove the device under Devices instead.")
        del self.setups[s.id]
        return JSONResponse({"ok": True})

    async def redeem(self, request: Request):
        """The device gets its own key, and a phone also a pairing code for the tools server, made at this moment."""
        self.forget_old_setups()
        body = await read_body(request)
        given = body.get("code")
        given = re.sub(r"[\s-]", "", given).upper() if isinstance(given, str) else ""
        s = next((s for s in self.setups.values() if secrets.compare_digest(s.code.encode(), given.encode()) and not s.key), None)
        if s is None:
            raise Refused(403, "This code isn't valid. It works once, for a few minutes. Ask for a new one.")
        if body.get("kind", PHONE) != s.kind:  # the code stays good for the right device
            raise Refused(400, "This code is for a room speaker." if s.kind == SPEAKER else "This code is for a phone.")
        owner, who = self.owner(s.owner), VISITOR
        models, phones = await self.items("s2s", "models", who), await self.items("tools", "phones", who)
        self.check_models(owner, s.models, models, self.store.access())  # it may have changed since
        made = await self.ask("s2s", "POST", "keys", who, {"name": s.name, "owner": s.owner, "models": s.models})
        tools = None
        if s.kind == PHONE and self.has("tools"):
            try:
                pairing = await self.ask("tools", "POST", "pairings", who, {"name": s.name, "owner": s.owner, "tools": s.tools})
                tools = {"server": pairing["server"], "code": pairing["code"]}
            except Exception:
                await self.ask("s2s", "DELETE", f"keys/{made['id']}", who)  # so the code can be tried again
                raise
        s.key, s.phones_before = made["id"], set(phones)
        self.store.set_device(made["id"], s.kind)
        if tools and s.agents:
            task = asyncio.create_task(self.let_agents_use(s))
            self.waiting.add(task)
            task.add_done_callback(self.waiting.discard)
        return JSONResponse({"name": s.name, "tools": tools, "realtime": {
            "url": self.settings.realtime_url, "key": made["key"], "models": [models[m]["name"] for m in s.models]}}, 201)

    async def let_agents_use(self, s: Setup):
        """The phone only exists in the tools server once it has paired, moments after it used the setup code."""
        left, end = list(s.agents), time.monotonic() + PAIRS_WITHIN
        while left and time.monotonic() < end:
            await asyncio.sleep(1)
            try:
                if not s.phone:
                    self.find_new_phones(await self.items("tools", "phones", VISITOR))
                if not s.phone:
                    continue
                agents = await self.items("tools", "assistants", VISITOR)
                for a in list(left):
                    if a in agents and s.phone not in agents[a]["phones"]:
                        await self.ask("tools", "PATCH", f"assistants/{a}", VISITOR,
                                       {"revision": agents[a]["revision"], "phones": [*agents[a]["phones"], s.phone]})
                    left.remove(a)
            except (PartProblem, Refused) as e:  # the server is away, or someone changed the agent just now
                log.info("letting agents use %s: %s, trying again", s.name, e.message)
        s.agents_ready = not left
        if left:
            log.warning("no agent was allowed to use %s: it didn't pair in time", s.name)

    def find_new_phones(self, phones: dict):
        """Which phone used which setup code. Its certificate tells too, but not every installation uses them."""
        for s in self.setups.values():
            if s.key and s.kind == PHONE and not s.phone:
                taken = {phone for _, phone in self.store.devices().values()}
                new = [p for p in phones.values() if p["id"] not in s.phones_before | taken and (p["name"], p["owner"]) == (s.name, s.owner)]
                if len(new) == 1:
                    s.phone = new[0]["id"]
                    self.store.set_device(s.key, PHONE, s.phone)

    # Sessions

    async def sessions(self, who: Visitor) -> dict:
        """For the overview, which must also work while a part is down."""
        try:
            return await self.ask("s2s", "GET", "sessions", who)
        except (PartProblem, Refused):
            return {"items": [], "max_sessions": None}

    async def end_session(self, request: Request):
        return JSONResponse(await self.ask("s2s", "DELETE", f"sessions/{request.path_params['id']}", request.state.who))

    # Realtime models

    async def models(self, request: Request):
        who, access = request.state.who, self.store.access()
        models, services, keys = await self.lists(who, "models", "connections", "keys")

        def view(m: dict) -> dict:
            if not (who.admin or m["owner"] == who.id):
                return {"id": m["id"], "name": m["name"], "mine": False}
            allowed = access.get(m["id"], set())
            return {**m, "mine": True, "owner_name": self.person_name(m["owner"]), "services": {r: services.get(m[r], {}).get("name") for r in SERVICES},
                    "used_by": [k["name"] for k in keys.values() if m["id"] in k["models"] and (who.admin or k["owner"] == who.id)],
                    "access": "everyone" if EVERYONE in allowed else sorted(allowed)}
        return JSONResponse({"items": [view(m) for m in models.values() if self.sees(who, m, access)]})

    async def check_model(self, who: Visitor, owner: Account | None, model: dict, changed: dict):
        self.check_services(owner, model, await self.items("s2s", "connections", who), self.store.access())
        if not who.admin and "speakers" in changed:  # a builder's agent must not learn who else lives here
            voices = await self.items("speaker", "voices", who)
            if changed["speakers"] == "all" or any(voices.get(v, {}).get("owner") != who.id for v in _strings(changed["speakers"], "speakers")):
                raise Refused(403, "You can only choose your own voice.", "speakers")

    async def add_model(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), MODEL_FIELDS - {"revision"} | {"access"})
        access = data.pop("access", None)
        if access is not None and not who.admin:
            raise Refused(403, "Only an admin can choose who may use it.")
        rights = None if access is None else await self.give_access(who, "", access, everyone=True)
        await self.check_model(who, who.account, data, data)
        made = await self.ask("s2s", "POST", "models", who, {**data, "owner": None if who.admin else who.id})
        self.save_new(rights, made["id"])
        return JSONResponse(made, 201)

    async def the_model(self, request: Request) -> dict:
        return self.mine(request.state.who, (await self.items("s2s", "models", request.state.who)).get(request.path_params["id"]))

    async def change_model(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), MODEL_FIELDS | {"access"})
        m = await self.the_model(request)
        access = data.pop("access", None)
        if access is not None:
            if not who.admin:
                raise Refused(403, "Only an admin can choose who may use it.")
            access = await self.give_access(who, m["id"], access, everyone=True)
        await self.check_model(who, self.owner(m["owner"]), {**m, **data}, data)
        made = await self.ask("s2s", "PATCH", f"models/{m['id']}", who, data)
        if access is not None:
            self.store.set_access(access)
        return JSONResponse(made)

    async def remove(self, request: Request, kind: str, thing: dict):
        await self.ask("s2s", "DELETE", f"{kind}/{thing['id']}", request.state.who)
        self.store.set_access({t: p for t, p in self.store.access().items() if t != thing["id"]})
        return JSONResponse({"ok": True})

    async def remove_model(self, request: Request):
        return await self.remove(request, "models", await self.the_model(request))

    async def test_model(self, request: Request):
        m = await self.the_model(request)
        return JSONResponse(await self.ask("s2s", "POST", f"models/{m['id']}/test", request.state.who, timeout=TEST_WITHIN))

    # Backend services

    async def services(self, request: Request):
        who, access = request.state.who, self.store.access()
        services, models = await self.lists(who, "connections", "models")

        def view(c: dict) -> dict:
            if not (who.admin or c["owner"] == who.id):
                return {"id": c["id"], "name": c["name"], "role": ROLE_OF[c["type"]], "type": c["type"], "mine": False}
            return {**c, "mine": True, "role": ROLE_OF[c["type"]], "owner_name": self.person_name(c["owner"]),
                    "used_by": [m["name"] for m in models.values() if c["id"] in [m[r] for r in SERVICES]], "access": sorted(access.get(c["id"], set()))}
        about = await self.ask("s2s", "GET", "about", who)
        return JSONResponse({"can_add": who.admin or "public_only" in about["supports"],
                             "items": [view(c) for c in services.values() if c["type"] in ROLE_OF and self.sees(who, c, access)]})

    async def builders_service(self, who: Visitor, data: dict) -> dict:
        """A builder's own service must be on the internet, or s2s would reach into the home network for them.
        s2s checks where the address leads each time it connects; here is only the quick answer."""
        if who.admin:
            return data
        if "public_only" not in (await self.ask("s2s", "GET", "about", who))["supports"]:
            raise Refused(409, "s2s has to be updated before builders can add their own services.")
        if "url" in data and not (isinstance(data["url"], str) and data["url"].startswith(("https://", "wss://"))):
            raise Refused(400, "The address must start with https://, or wss:// for MiniMax.", "url")
        return {**data, "public_only": True}

    async def add_service(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), SERVICE_FIELDS - {"revision"} | {"type", "access"})
        access = data.pop("access", None)
        if access is not None and not who.admin:
            raise Refused(403, "Only an admin can choose who may build with it.")
        rights = None if access is None else await self.give_access(who, "", access, everyone=False)
        made = await self.ask("s2s", "POST", "connections", who, {**await self.builders_service(who, data), "owner": None if who.admin else who.id})
        self.save_new(rights, made["id"])
        return JSONResponse(made, 201)

    async def the_service(self, request: Request) -> dict:
        return self.mine(request.state.who, (await self.items("s2s", "connections", request.state.who)).get(request.path_params["id"]))

    async def change_service(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), SERVICE_FIELDS | {"access"})
        c, access = await self.the_service(request), data.pop("access", None)
        if access is not None:
            if not who.admin:
                raise Refused(403, "Only an admin can choose who may build with it.")
            access = await self.give_access(who, c["id"], access, everyone=False)
        made = await self.ask("s2s", "PATCH", f"connections/{c['id']}", who, await self.builders_service(who, data))
        if access is not None:
            self.store.set_access(access)
        return JSONResponse(made)

    async def remove_service(self, request: Request):
        return await self.remove(request, "connections", await self.the_service(request))

    async def test_service(self, request: Request):
        c, data = await self.the_service(request), _only(await read_body(request), {"voice"})
        return JSONResponse(await self.ask("s2s", "POST", f"connections/{c['id']}/test", request.state.who, data, timeout=TEST_WITHIN))

    # Voices

    async def voices(self, request: Request):
        who = request.state.who
        voices = await self.items("speaker", "voices", who)
        invites = await self.items("speaker", "invites", who) if who.admin else {}
        return JSONResponse({"available": self.has("speaker"), "can_record": who.account is not None, "invites": list(invites.values()), "items": [
            {**v, "owner_name": self.person_name(v["owner"]), "mine": v["owner"] == who.id, "can_record": self.may_record(who, v),
             "enrolled_by": self.enrolled_by(v)} for v in voices.values() if who.admin or v["owner"] == who.id]})

    @staticmethod
    def may_record(who: Visitor, voice: dict) -> bool:
        """Once a voice is someone's, only they add to it, so nobody else can change how they're recognized."""
        return voice["owner"] == who.id or (who.admin and voice["owner"] is None)

    def enrolled_by(self, voice: dict) -> str | None:
        by = (voice.get("consent") or {}).get("given_by") or ""
        if not by.startswith(IN_PERSON):
            return None
        return self.person_name(by.removeprefix(IN_PERSON)) or "an admin"

    async def one_voice_each(self, who: Visitor, person: str, besides: str | None = None):
        if any(v["owner"] == person and v["id"] != besides for v in (await self.items("speaker", "voices", who)).values()):
            raise Refused(409, "You already have a voice here." if person == who.id else f"{self.person_name(person)} already has a voice here.", "owner")

    async def the_voice(self, request: Request) -> dict:
        return self.mine(request.state.who, (await self.items("speaker", "voices", request.state.who)).get(request.path_params["id"]))

    async def add_voice(self, request: Request):
        """Someone's own voice. Or, for an admin, the voice of someone who is with them and agrees on their screen:
        it's nobody's until it's linked to an account, so that the admin can record it."""
        who, data = request.state.who, _only(await read_body(request), {"name", "language", "agree", "in_person"})
        in_person = data.pop("in_person", False) is True
        if in_person and not who.admin:
            raise Refused(403, "Only an admin can add someone else's voice.")
        if who.account is None and not in_person:
            raise Refused(409, "Sign in with your own account to record your voice.")
        if data.pop("agree", None) is not True:
            raise Refused(400, "They have to agree first." if in_person else "Please agree first.", "agree")
        if not in_person:
            await self.one_voice_each(who, who.id)
        made = await self.ask("speaker", "POST", "voices", who, {
            **data, "owner": None if in_person else who.id, "consent": {"given_by": IN_PERSON + who.id if in_person else who.id}})
        return JSONResponse(made, 201)

    async def change_voice(self, request: Request):
        who, data = request.state.who, _only(await read_body(request), {"revision", "name", "language", "owner"})
        v = await self.the_voice(request)
        if "owner" in data:
            if not who.admin:
                raise Refused(403, "Only an admin can change that.")
            if self.owner(data["owner"]):
                await self.one_voice_each(who, data["owner"], besides=v["id"])
        return JSONResponse(await self.ask("speaker", "PATCH", f"voices/{v['id']}", who, data))

    async def remove_voice(self, request: Request):
        v = await self.the_voice(request)
        return JSONResponse(await self.ask("speaker", "DELETE", f"voices/{v['id']}", request.state.who))

    async def add_sample(self, request: Request):
        who, v = request.state.who, await self.the_voice(request)
        if not self.may_record(who, v):
            raise Refused(403, "Only the person themselves can record their voice.")
        return JSONResponse(await self.ask("speaker", "POST", f"voices/{v['id']}/samples", who, timeout=60, files=await self.recording(request)), 201)

    async def test_voice(self, request: Request):
        return JSONResponse(await self.ask("speaker", "POST", "voices/test", request.state.who, timeout=60, files=await self.recording(request)))

    @staticmethod
    async def recording(request: Request) -> dict:
        return {"file": ("recording.wav", await read_bytes(request, MAX_RECORDING), "audio/wav")}

    async def add_invite(self, request: Request):
        data = _only(await read_body(request), {"name", "email"})
        return JSONResponse(await self.ask("speaker", "POST", "invites", request.state.who, data, timeout=40), 201)

    async def cancel_invite(self, request: Request):
        return JSONResponse(await self.ask("speaker", "DELETE", f"invites/{request.path_params['id']}", request.state.who))

    # Which agents may use phones, what they did, and the certificate setup

    async def assistants(self, request: Request):
        return JSONResponse({"items": list((await self.items("tools", "assistants", request.state.who)).values())})

    async def add_assistant(self, request: Request):
        data = _only(await read_body(request), {"name", "phones"})
        return JSONResponse(await self.ask("tools", "POST", "assistants", request.state.who, data), 201)

    async def change_assistant(self, request: Request):
        data = _only(await read_body(request), {"revision", "name", "phones"})
        return JSONResponse(await self.ask("tools", "PATCH", f"assistants/{request.path_params['id']}", request.state.who, data))

    async def remove_assistant(self, request: Request):
        return JSONResponse(await self.ask("tools", "DELETE", f"assistants/{request.path_params['id']}", request.state.who))

    async def new_assistant_key(self, request: Request):
        return JSONResponse(await self.ask("tools", "POST", f"assistants/{request.path_params['id']}/replace", request.state.who), 201)

    async def activity(self, request: Request):
        who, params = request.state.who, {"limit": "50"}
        if before := request.query_params.get("before"):
            params["before"] = before
        if not who.admin:
            params["owner"] = who.id
        return JSONResponse(await self.ask("tools", "GET", "activity", who, params=params))

    async def ca(self, request: Request):
        return JSONResponse(await self.ask("tools", "GET", "ca", request.state.who))

    async def test_ca(self, request: Request):
        return JSONResponse(await self.ask("tools", "POST", "ca/test", request.state.who, timeout=TEST_WITHIN))

    def routes(self):
        """Method, path, handler, roles (None: everyone who is approved), and whether nothing else may change meanwhile."""
        admin, build = (ADMIN,), (BUILDER, ADMIN)
        return [
            ("GET", "/devices", self.devices, None, False),
            ("PATCH", "/devices/{id}", self.change_device, None, True),
            ("DELETE", "/devices/{id}", self.remove_device, None, True),
            ("DELETE", "/devices/{id}/certificate", self.reset_certificate, None, True),
            ("POST", "/devices/{id}/key", self.replace_key, None, True),
            ("GET", "/keys", self.keys, build, False),
            ("POST", "/keys", self.add_key, None, True),
            ("POST", "/setups", self.add_setup, None, True),
            ("GET", "/setups/{id}", self.setup, None, False),
            ("DELETE", "/setups/{id}", self.cancel_setup, None, True),
            ("DELETE", "/sessions/{id}", self.end_session, admin, False),
            ("GET", "/models", self.models, None, False),
            ("POST", "/models", self.add_model, build, True),
            ("PATCH", "/models/{id}", self.change_model, build, True),
            ("DELETE", "/models/{id}", self.remove_model, build, True),
            ("POST", "/models/{id}/test", self.test_model, build, False),
            ("GET", "/services", self.services, build, False),
            ("POST", "/services", self.add_service, build, True),
            ("PATCH", "/services/{id}", self.change_service, build, True),
            ("DELETE", "/services/{id}", self.remove_service, build, True),
            ("POST", "/services/{id}/test", self.test_service, build, False),
            ("GET", "/voices", self.voices, None, False),
            ("POST", "/voices", self.add_voice, None, True),
            ("POST", "/voices/test", self.test_voice, admin, False),
            ("PATCH", "/voices/{id}", self.change_voice, None, True),
            ("DELETE", "/voices/{id}", self.remove_voice, None, True),
            ("POST", "/voices/{id}/samples", self.add_sample, None, False),
            ("POST", "/invites", self.add_invite, admin, False),
            ("DELETE", "/invites/{id}", self.cancel_invite, admin, False),
            ("GET", "/assistants", self.assistants, admin, False),
            ("POST", "/assistants", self.add_assistant, admin, False),
            ("PATCH", "/assistants/{id}", self.change_assistant, admin, False),
            ("DELETE", "/assistants/{id}", self.remove_assistant, admin, False),
            ("POST", "/assistants/{id}/key", self.new_assistant_key, admin, False),
            ("GET", "/activity", self.activity, None, False),
            ("GET", "/ca", self.ca, admin, False),
            ("POST", "/ca/test", self.test_ca, admin, False),
        ]


class _System(Visitor):
    """The console itself, when no signed-in person is asking."""
    id = "system"


VISITOR = _System()
