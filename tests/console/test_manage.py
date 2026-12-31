"""Who may see and change devices, models, services, keys and voices."""

import contextlib

import pytest
from conftest import until

pytestmark = pytest.mark.anyio

SERVICE = {"type": "openai-stt", "name": "own-stt", "url": "https://stt.kim.test", "api_key": "secret"}


@contextlib.asynccontextmanager
async def home(site, **changes):
    """alex is the admin, kim a builder and jo a user. The household has two models and a full set of services."""
    async with site(**changes) as s:
        s.alex, s.kim, s.jo = await s.person("alex", "admins"), await s.person("kim", "family"), await s.person("jo", "family")
        s.id = {a.name: a.id for a in s.store.accounts()}
        for name, role in (("kim", "builder"), ("jo", "user")):
            assert (await s.alex.go(f"/api/people/{s.id[name]}", "PUT", {"role": role})).status_code == 200
        s.s2s, s.tools, s.speaker = s.fakes["s2s"], s.fakes["tools"], s.fakes["speaker"]
        s.svc = {n: s.s2s.add("connections", name=n, type=t, url=f"http://10.0.0.5/{n}")["id"]
                 for n, t in (("agent", "hermes"), ("whisper", "openai-stt"), ("minimax", "minimax"))}
        s.parts_of_model = {"llm": s.svc["agent"], "stt": s.svc["whisper"], "tts": s.svc["minimax"]}
        s.model = {n: s.s2s.add("models", name=n, voice="v", speakers=[], certificates="off", **s.parts_of_model)["id"] for n in ("skylar", "home")}

        async def allow(name, *things, role=None):
            return await s.alex.go(f"/api/people/{s.id[name]}", "PUT", {"role": role or s.store.account(s.id[name]).role, "access": list(things)})
        s.allow = allow
        s.s2s.calls.clear()
        yield s


async def names(v, kind):
    return {i["name"] for i in (await v.go(f"/api/{kind}")).json()["items"]}


def changes(part):
    return [c for c in part.calls if c[0] != "GET"]


async def test_every_address_needs_the_right_role(site):
    async with home(site) as s:
        from encadence.manage import Manage
        nobody = s.visitor()
        for method, path, _, roles, _ in Manage(None, None, None).routes():
            path = "/api" + path.replace("{id}", "x")
            assert (await nobody.go(path, method, {})).status_code == 401, path
            for v, role in ((s.jo, "user"), (s.kim, "builder")):
                refused = (await v.go(path, method, {})).status_code == 403
                assert refused or roles is None or role in roles, (role, path)
        assert all(c[2].get("owner") == s.id["kim"] for c in changes(s.s2s)) and not changes(s.tools)


async def test_people_see_only_what_they_may_use(site):
    async with home(site) as s:
        assert await names(s.alex, "models") == {"skylar", "home"} and await names(s.jo, "models") == set()
        await s.alex.go(f"/api/models/{s.model['home']}", "PATCH", {"revision": 1, "access": "everyone"})
        await s.allow("kim", s.model["skylar"], s.svc["whisper"])
        assert await names(s.jo, "models") == {"home"} and await names(s.kim, "models") == {"home", "skylar"}
        assert await names(s.kim, "services") == {"whisper"}
        shown = (await s.kim.go("/api/services")).text + (await s.kim.go("/api/models")).text
        assert "10.0.0.5" not in shown and s.svc["agent"] not in shown


async def test_builders_bring_their_own_services_and_use_only_assigned_ones(site):
    async with home(site) as s:
        await s.allow("kim", s.svc["whisper"])
        mine = {}
        for role, kind in (("llm", "hermes"), ("tts", "openai-tts")):
            r = await s.kim.go("/api/services", "POST", {**SERVICE, "type": kind, "name": f"kims-{role}"})
            assert r.status_code == 201
            mine[role] = r.json()["id"]
        assert all(c[2]["public_only"] is True and c[2]["owner"] == s.id["kim"] for c in changes(s.s2s))
        for bad in ("http://stt.kim.test", "file:///etc/passwd", 7):
            assert (await s.kim.go("/api/services", "POST", {**SERVICE, "url": bad})).status_code == 400
        for sneaky in ({"public_only": False}, {"owner": None}):
            assert (await s.kim.go("/api/services", "POST", {**SERVICE, **sneaky})).status_code == 400
        assert (await s.kim.go(f"/api/services/{mine['tts']}", "PATCH", {"revision": 1, "model": "x"})).status_code == 200
        assert changes(s.s2s)[-1][2]["public_only"] is True

        model = {"name": "tutor", "voice": "calm", "stt": s.svc["whisper"], **mine}
        made = await s.kim.go("/api/models", "POST", model)
        assert made.status_code == 201 and made.json()["owner"] == s.id["kim"]
        for role in ("llm", "tts"):
            r = await s.kim.go("/api/models", "POST", {**model, "name": "other", role: s.parts_of_model[role]})
            assert r.status_code == 400 and r.json()["error"]["field"] == role
        assert (await s.kim.go(f"/api/models/{made.json()['id']}", "PATCH", {"revision": 1, "tts": s.svc["minimax"]})).status_code == 400
        assert (await s.kim.go("/api/models", "POST", {**model, "name": "o", "access": "everyone"})).status_code == 403
        assert (await s.kim.go("/api/models", "POST", {**model, "name": "o", "stt": mine["tts"]})).status_code == 400
        # An old s2s can't keep a builder out of the home network, so then it isn't possible at all.
        s.s2s.supports = []
        assert (await s.kim.go("/api/services", "POST", {**SERVICE, "name": "late"})).status_code == 409
        assert (await s.kim.go("/api/services")).json()["can_add"] is False


async def test_what_belongs_to_others_doesnt_exist(site):
    async with home(site) as s:
        await s.allow("kim", *s.model.values(), *s.svc.values())
        key = s.s2s.add("keys", name="Jo's phone", owner=s.id["jo"], models=[s.model["home"]])["id"]
        voice = s.speaker.add("voices", name="Jo", owner=s.id["jo"])["id"]
        before = len(changes(s.s2s))
        for method, path in (("PATCH", f"models/{s.model['home']}"), ("DELETE", f"models/{s.model['home']}"), ("POST", f"models/{s.model['home']}/test"),
                             ("PATCH", f"services/{s.svc['agent']}"), ("DELETE", f"services/{s.svc['agent']}"), ("POST", f"services/{s.svc['agent']}/test"),
                             ("PATCH", f"devices/{key}"), ("DELETE", f"devices/{key}"), ("POST", f"devices/{key}/key"), ("DELETE", f"devices/{key}/certificate"),
                             ("PATCH", f"voices/{voice}"), ("DELETE", f"voices/{voice}"), ("POST", f"voices/{voice}/samples")):
            assert (await s.kim.go("/api/" + path, method, {})).status_code == 404, path
        assert len(changes(s.s2s)) == before and not changes(s.tools)
        assert (await s.alex.go(f"/api/voices/{voice}/samples", "POST", {})).status_code == 403  # recording is for the person only


async def test_a_builder_doesnt_learn_who_lives_here(site):
    async with home(site) as s:
        await s.allow("kim", *s.svc.values())
        own, other = (s.speaker.add("voices", name=n, owner=s.id[n])["id"] for n in ("kim", "jo"))
        model = {"name": "tutor", "voice": "v", **s.parts_of_model}
        for speakers in ("all", [other], [own, other], ["jo"]):
            assert (await s.kim.go("/api/models", "POST", {**model, "speakers": speakers})).status_code == 403
        assert (await s.kim.go("/api/models", "POST", {**model, "speakers": [own]})).status_code == 201
        assert await names(s.kim, "voices") == {"kim"}


async def test_nobody_keeps_more_than_they_may_use(site):
    async with home(site) as s:
        await s.allow("jo", s.model["home"])
        body = {"name": "Jo's speaker", "kind": "speaker", "models": [s.model["home"]]}
        assert (await s.jo.go("/api/keys", "POST", {**body, "models": [s.model["skylar"]]})).status_code == 400
        assert (await s.jo.go("/api/keys", "POST", {**body, "kind": "program"})).status_code == 403
        made = (await s.jo.go("/api/keys", "POST", body)).json()
        assert made["key"] and made["url"] == "wss://voice.test/v1/realtime" and made["model"] == "home"
        path = f"/api/devices/{made['id']}"
        assert (await s.jo.go(path, "PATCH", {"key_revision": 1, "models": [s.model["skylar"]]})).status_code == 400
        for only_admin in ({"owner": None}, {"owner": s.id["kim"]}, {"kind": "program"}):
            assert (await s.jo.go(path, "PATCH", {"key_revision": 1, **only_admin})).status_code == 403
        # Not even an admin gives someone a device with a model they may not use.
        assert (await s.alex.go(path, "PATCH", {"key_revision": 1, "models": [s.model["skylar"]]})).status_code == 400
        r = await s.allow("jo")
        assert r.status_code == 409 and "Jo's speaker uses home" in r.json()["error"]["message"]
        assert s.id["jo"] in s.store.access()[s.model["home"]]
        assert (await s.alex.go(f"/api/people/{s.id['jo']}", "PUT", {"role": "blocked"})).status_code == 200  # always possible
        assert (await s.jo.go("/api/devices")).status_code == 401


async def test_taking_a_service_away_from_a_builder(site):
    async with home(site) as s:
        await s.allow("kim", *s.svc.values())
        await s.kim.go("/api/models", "POST", {"name": "tutor", "voice": "v", **s.parts_of_model})
        assert (await s.allow("kim", s.svc["whisper"])).status_code == 409
        r = await s.alex.go(f"/api/services/{s.svc['agent']}", "PATCH", {"revision": 1, "access": []})
        assert r.status_code == 409 and "Tutor is built with agent" in r.json()["error"]["message"]
        assert s.id["kim"] in s.store.access()[s.svc["agent"]]


async def test_no_longer_an_admin(site):
    async with home(site) as s:
        await s.allow("kim", role="admin")
        s.s2s.add("keys", name="Kim's phone", owner=s.id["kim"], models=[s.model["skylar"]])
        assert (await s.alex.go(f"/api/people/{s.id['kim']}", "PUT", {"role": "user"})).status_code == 409
        assert (await s.allow("kim", s.model["skylar"], role="user")).status_code == 200


async def test_the_phone_and_its_key_are_one_device(site):
    async with home(site) as s:
        await s.allow("jo", s.model["home"])
        phone = s.tools.add("phones", name="Old name", owner=s.id["jo"], tools=["show_map"], online=True)["id"]
        key = s.s2s.add("keys", name="Jo's Pixel", models=[s.model["home"]], certificate={"name": phone, "serial": "1"})["id"]
        lone = s.tools.add("phones", name="Tools only", owner=None, tools=[], online=False)["id"]
        rows = {d["id"]: d for d in (await s.alex.go("/api/devices")).json()["items"]}
        assert set(rows) == {key, lone} and rows[key]["owner"] == s.id["jo"] and rows[key]["phone"]["online"]
        r = await s.jo.go(f"/api/devices/{key}", "PATCH", {"key_revision": 1, "phone_revision": 1, "name": "Mine", "tools": []})
        assert r.status_code == 200 and s.tools.items["phones"][phone]["name"] == s.s2s.items["keys"][key]["name"] == "Mine"
        # Resetting the certificate must not tear them apart.
        await s.alex.go(f"/api/devices/{key}/certificate", "DELETE")
        s.s2s.items["keys"][key]["certificate"] = None
        assert len((await s.alex.go("/api/devices")).json()["items"]) == 2
        # One half fails: it says so, and nothing is hidden.
        s.tools.problem = {("PATCH", "phones"): (502, "unreachable", "No answer")}
        r = await s.jo.go(f"/api/devices/{key}", "PATCH", {"key_revision": 2, "phone_revision": 2, "name": "Again"})
        assert r.status_code == 502 and "Saved for conversations, but not for phone actions" in r.json()["error"]["message"]
        s.tools.problem = {("DELETE", "phones"): (502, "unreachable", "No answer")}
        assert (await s.jo.go(f"/api/devices/{key}", "DELETE")).status_code == 502 and key in s.s2s.items["keys"]
        s.tools.problem = None
        assert (await s.jo.go(f"/api/devices/{key}", "DELETE")).status_code == 200
        assert key not in s.s2s.items["keys"] and phone not in s.tools.items["phones"]


async def test_halves_of_different_people_stay_apart(site):
    async with home(site) as s:
        phone = s.tools.add("phones", name="Alex's Pixel", owner=s.id["alex"], tools=[], online=True)["id"]
        key = s.s2s.add("keys", name="Jo's key", owner=s.id["jo"], models=[s.model["home"]], certificate={"name": phone, "serial": "1"})["id"]
        mine = (await s.jo.go("/api/devices")).json()["items"]
        assert [d["id"] for d in mine] == [key] and mine[0]["phone"] is None
        assert (await s.jo.go(f"/api/devices/{key}", "DELETE")).status_code == 200 and phone in s.tools.items["phones"]


async def scan(s, code, v=None):
    return await (v or s.visitor()).go("/api/setup", "POST", {"code": code})


async def test_one_setup_code_for_everything(site):
    async with home(site) as s:
        await s.allow("jo", s.model["home"])
        body = {"name": "Jo's Pixel", "models": [s.model["home"]], "tools": ["show_map"]}
        assert (await s.jo.go("/api/setups", "POST", {**body, "models": [s.model["skylar"]]})).status_code == 400
        made = (await s.jo.go("/api/setups", "POST", {**body, "owner": None})).json()
        assert not changes(s.s2s) and not changes(s.tools)  # nothing exists until a phone uses it
        path = f"/api/setups/{made['id']}"
        shown = (await s.jo.go(path)).json()
        assert shown["qr"].startswith("data:image/svg") and (await s.kim.go(path)).status_code == 404
        r = await scan(s, shown["code"].lower())
        assert r.status_code == 201 and r.json() == {
            "name": "Jo's Pixel", "tools": {"server": "https://tools.test", "code": "PAIR-CODE"},
            "realtime": {"url": "wss://voice.test/v1/realtime", "key": "K" * 40, "models": ["home"]}}
        key, = s.s2s.items["keys"].values()
        assert key["owner"] == s.id["jo"]
        assert (await scan(s, shown["code"])).status_code == 403
        used = (await s.jo.go(path)).json()
        assert used["used"] and not used["acts"] and "code" not in used and "K" * 40 not in str(used)
        s.tools.add("phones", name="Jo's Pixel", owner=s.id["jo"], tools=["show_map"], online=True)
        assert (await s.jo.go(path)).json()["acts"]
        assert len((await s.jo.go("/api/devices")).json()["items"]) == 1


async def test_a_setup_code_for_a_room_speaker(site):
    async with home(site) as s:
        await s.allow("jo", s.model["home"])
        body = {"name": "Kitchen", "models": [s.model["home"]], "kind": "speaker"}
        assert (await s.jo.go("/api/setups", "POST", {**body, "kind": "program"})).status_code == 400
        assert (await s.jo.go("/api/setups", "POST", {**body, "tools": ["show_map"]})).status_code == 400
        path = "/api/setups/" + (await s.jo.go("/api/setups", "POST", body)).json()["id"]
        shown = (await s.jo.go(path)).json()
        assert shown["kind"] == "speaker" and shown["code"] and "qr" not in shown and not shown["phone_actions"]
        assert (await scan(s, shown["code"])).status_code == 400 and not s.s2s.items["keys"]  # a phone can't use it up
        r = await s.visitor().go("/api/setup", "POST", {"code": shown["code"], "kind": "speaker"})
        assert r.status_code == 201 and r.json()["tools"] is None and r.json()["realtime"]["models"] == ["home"]
        assert not changes(s.tools)
        device, = (await s.jo.go("/api/devices")).json()["items"]
        assert device["kind"] == "speaker" and device["owner"] == s.id["jo"] and (await s.jo.go(path)).json()["used"]
        s.tools.add("phones", name="Kitchen", owner=s.id["jo"], tools=[], online=True)
        assert len((await s.jo.go("/api/devices")).json()["items"]) == 2  # a phone of that name is another device


async def test_setup_codes_that_no_longer_count(site):
    async with home(site) as s:
        await s.allow("jo", s.model["home"])
        body = {"name": "A", "models": [s.model["home"]], "tools": []}

        async def code(v):
            made = (await v.go("/api/setups", "POST", body)).json()
            return made["id"], (await v.go(f"/api/setups/{made['id']}")).json()["code"]
        setup, first = await code(s.jo)
        await s.jo.go(f"/api/setups/{setup}", "DELETE")
        assert (await scan(s, first)).status_code == 403
        # The tools server is down: no half-made device, and the same code works afterwards.
        _, second = await code(s.jo)
        s.tools.problem = {("POST", "pairings"): (502, "unreachable", "No answer")}
        assert (await scan(s, second)).status_code == 502 and not s.s2s.items["keys"]
        s.tools.problem = None
        await s.alex.go(f"/api/people/{s.id['jo']}", "PUT", {"role": "blocked"})
        assert (await scan(s, second)).status_code == 400 and not s.s2s.items["keys"]
        for _ in range(3):
            r = await scan(s, "AAAA")
        assert r.status_code == 429  # guessing is slowed down
    async with home(site, setup_lifetime=0) as s:
        made = (await s.alex.go("/api/setups", "POST", {**body, "models": [s.model["home"]]})).json()
        assert (await s.alex.go(f"/api/setups/{made['id']}")).status_code == 404


async def test_voices_need_the_persons_own_agreement(site):
    async with home(site) as s:
        assert (await s.jo.go("/api/voices", "POST", {"name": "Jo"})).status_code == 400
        assert (await s.jo.go("/api/voices", "POST", {"name": "Jo", "agree": True, "owner": s.id["kim"]})).status_code == 400
        assert (await s.jo.go("/api/voices", "POST", {"name": "Jo", "agree": True})).status_code == 201
        assert changes(s.speaker)[-1][2] == {"name": "Jo", "owner": s.id["jo"], "consent": {"given_by": s.id["jo"]}}
        assert (await s.jo.go("/api/voices", "POST", {"name": "Jo 2", "agree": True})).status_code == 409
        local = s.visitor()
        await local.password()
        assert (await local.go("/api/voices", "POST", {"name": "X", "agree": True})).status_code == 409


async def test_an_admin_adds_someone_who_is_there(site):
    async with home(site) as s:
        there = {"name": "Grandpa", "in_person": True}
        assert (await s.jo.go("/api/voices", "POST", {**there, "agree": True})).status_code == 403
        assert (await s.alex.go("/api/voices", "POST", there)).status_code == 400 and not changes(s.speaker)
        voice = (await s.alex.go("/api/voices", "POST", {**there, "agree": True})).json()["id"]
        assert changes(s.speaker)[-1][2] == {"name": "Grandpa", "owner": None, "consent": {"given_by": f"in-person:{s.id['alex']}"}}
        seen, = (await s.alex.go("/api/voices")).json()["items"]
        assert seen["enrolled_by"] == "alex" and seen["can_record"] and not seen["mine"]
        assert await names(s.jo, "voices") == set()
        path = f"/api/voices/{voice}"
        assert (await s.alex.go(path + "/samples", "POST", {})).status_code == 201
        assert (await s.jo.go(path + "/samples", "POST", {})).status_code == 404
        # Linked to an account, it's that person's: nobody else can add to it.
        assert (await s.alex.go(path, "PATCH", {"revision": 1, "owner": s.id["jo"]})).status_code == 200
        assert (await s.alex.go(path + "/samples", "POST", {})).status_code == 403
        assert (await s.jo.go(path + "/samples", "POST", {})).status_code == 201
        # Saving it again is fine, but nobody gets a second voice.
        assert (await s.alex.go(path, "PATCH", {"revision": 2, "owner": s.id["jo"]})).status_code == 200
        other = s.speaker.add("voices", name="Someone")["id"]
        assert (await s.alex.go(f"/api/voices/{other}", "PATCH", {"revision": 1, "owner": s.id["jo"]})).status_code == 409
        assert (await s.alex.go("/api/invites", "POST", {"name": "X", "voice": voice})).status_code == 400
        # The admin password alone is enough too.
        local = s.visitor()
        await local.password()
        assert (await local.go("/api/voices", "POST", {"name": "Guest", "in_person": True, "agree": True})).status_code == 201


async def test_agents_may_use_a_phone_as_soon_as_it_has_paired(site):
    async with home(site) as s:
        await s.allow("jo", s.model["home"])
        agent = {n: s.tools.add("assistants", name=n, phones=["old"])["id"] for n in ("Skylar", "Home")}
        body = {"name": "Jo's Pixel", "models": [s.model["home"]], "tools": ["show_map"]}
        assert (await s.jo.go("/api/setups", "POST", {**body, "agents": []})).status_code == 403
        body["owner"] = s.id["jo"]
        assert (await s.alex.go("/api/setups", "POST", {**body, "agents": ["gone"]})).status_code == 409
        path = "/api/setups/" + (await s.alex.go("/api/setups", "POST", {**body, "agents": [agent["Skylar"]]})).json()["id"]
        assert (await scan(s, (await s.alex.go(path)).json()["code"])).status_code == 201
        used = (await s.alex.go(path)).json()
        assert used["agents"] == ["Skylar"] and not used["agents_ready"]
        # Someone else changes the agent just then: it's tried again.
        s.tools.problem = {("PATCH", "assistants"): (409, "changed", "Someone changed this")}
        phone = s.tools.add("phones", name="Jo's Pixel", owner=s.id["jo"], tools=["show_map"], online=True)["id"]
        await until(lambda: any(c[0] == "PATCH" for c in s.tools.calls))
        s.tools.problem = None
        agents = s.tools.items["assistants"]
        await until(lambda: phone in agents[agent["Skylar"]]["phones"])
        assert agents[agent["Skylar"]]["phones"] == ["old", phone] and agents[agent["Home"]]["phones"] == ["old"]
        assert (await s.alex.go(path)).json()["agents_ready"]


async def test_activity_shows_only_ones_own_phones(site):
    async with home(site) as s:
        assert (await s.jo.go("/api/activity?owner=" + s.id["alex"])).json()["owner"] == s.id["jo"]
        assert (await s.alex.go("/api/activity")).json()["owner"] is None


async def test_deleting_forgets_who_was_allowed(site):
    async with home(site) as s:
        await s.allow("jo", *s.model.values())
        await s.alex.go(f"/api/models/{s.model['home']}", "DELETE")
        assert s.store.access() == {s.model["skylar"]: {s.id["jo"]}}
        await s.alex.go(f"/api/people/{s.id['jo']}", "DELETE")
        assert s.store.account(s.id["jo"]) is None and not s.store.access()


async def test_the_pages_are_served(site):
    async with home(site) as s:
        v = s.visitor()
        for path, kind in (("/", "text/html"), ("/app.js", "javascript"), ("/style.css", "text/css"),
                           ("/favicon.svg", "image/svg+xml"), ("/mark.svg", "image/svg+xml"), ("/apple-touch-icon.png", "image/png")):
            r = await v.go(path)
            assert r.status_code == 200 and kind in r.headers["content-type"] and "script-src 'self'" in r.headers["content-security-policy"]


async def test_lists_hold_only_ones_own_keys_and_codes(site):
    async with home(site) as s:
        await s.allow("kim", s.model["home"])
        for v, name in ((s.alex, "Front desk"), (s.kim, "Kim's program")):
            body = {"name": name, "kind": "program", "models": [s.model["home"]]}
            assert (await v.go("/api/keys", "POST", body)).status_code == 201
            assert (await v.go("/api/setups", "POST", {"name": name + " phone", "models": body["models"], "tools": []})).status_code == 201
        assert await names(s.alex, "keys") == {"Front desk", "Kim's program"} and await names(s.kim, "keys") == {"Kim's program"}
        for v, waiting in ((s.alex, 2), (s.kim, 1), (s.jo, 0)):
            assert len((await v.go("/api/devices")).json()["setups"]) == waiting


async def test_only_an_admin_shares_things_or_gives_them_away(site):
    async with home(site) as s:
        await s.allow("kim", *s.svc.values())
        assert (await s.kim.go("/api/services", "POST", {**SERVICE, "access": "everyone"})).status_code == 403
        service = (await s.kim.go("/api/services", "POST", SERVICE)).json()["id"]
        model = (await s.kim.go("/api/models", "POST", {"name": "tutor", "voice": "v", **s.parts_of_model})).json()["id"]
        voice = s.speaker.add("voices", name="Kim", owner=s.id["kim"])["id"]
        before = s.store.access()
        for path in (f"services/{service}", f"models/{model}"):
            for access in ("everyone", [s.id["jo"]]):
                assert (await s.kim.go("/api/" + path, "PATCH", {"revision": 1, "access": access})).status_code == 403
        assert s.store.access() == before
        for owner in (s.id["jo"], None):
            assert (await s.kim.go(f"/api/voices/{voice}", "PATCH", {"revision": 1, "owner": owner})).status_code == 403
        assert s.speaker.items["voices"][voice]["owner"] == s.id["kim"]
