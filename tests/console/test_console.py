import dataclasses
import re

import pytest
from conftest import PASSWORD, until

from encadence import config
from encadence.store import Store

pytestmark = pytest.mark.anyio

API = [("GET", "/api/overview"), ("GET", "/api/people"), ("PUT", "/api/people/x"), ("DELETE", "/api/people/x")]


async def everyone(v):
    return {p["name"]: p for p in (await v.go("/api/people")).json()["items"]}


async def test_nothing_is_open_without_signing_in(site):
    async with site() as s:
        v = s.visitor()
        for method, path in API:
            assert (await v.go(path, method, {"role": "admin"})).status_code == 401, path
        assert (await v.go("/api/session")).json() == {
            "signed_in": False, "name": None, "role": None, "sso": {"name": "Authentik", "ready": True}, "password": "set"}


async def test_only_admins_get_the_admin_side(site):
    async with site() as s:
        admin, kim = await s.person("alex", "admins"), await s.person("kim", "family")
        who = (await everyone(admin))["kim"]["id"]
        for role in ("pending", "user", "builder"):
            if role != "pending":
                assert (await admin.go(f"/api/people/{who}", "PUT", {"role": role})).status_code == 200
            assert await kim.role() == role
            for method, path in API:
                assert (await kim.go(path, method, {"role": "admin"})).status_code == (401 if role == "pending" else 403)
        await admin.go(f"/api/people/{who}", "PUT", {"role": "admin"})
        assert (await kim.go("/api/people")).status_code == 200


async def test_strangers_and_people_who_left_the_group(site):
    async with site() as s:
        assert (await s.person("eve", "others")).problem == "not_member" and not s.store.accounts()
        first = await s.person("alex", "admins")
        assert await first.role() == "admin"
        assert (await s.person("alex")).problem == "not_member"
        assert await first.role() is None


async def test_password_sign_in(site):
    async with site() as s:
        v = s.visitor()
        assert (await v.password("wrong")).status_code == 403
        r = await v.password()
        cookie = r.headers["set-cookie"].lower()
        assert all(x in cookie for x in ("httponly", "secure", "samesite=strict")) and await v.role() == "admin"
        s.store.set_admin_password("another long password")
        assert await v.role() is None
        for _ in range(3):
            r = await v.password()
        r = await v.password()
        assert r.status_code == 429
    async with site(local_admin=False) as s:
        assert (await s.visitor().password()).status_code == 403


async def test_other_sites_and_hosts(site):
    async with site() as s:
        v = s.visitor()
        assert (await v.go("/api/session", "POST", {"password": PASSWORD}, **{"x-encadence": ""})).status_code == 403
        assert (await v.go("/api/session", host="evil.test")).status_code == 400
        assert (await v.go("/api/session", **{"x-forwarded-proto": "http"})).status_code == 403
        assert "frame-ancestors 'none'" in (await v.go("/health")).headers["content-security-policy"]


async def test_nobody_locks_themselves_out(site):
    async with site() as s:
        alex, sam = await s.person("alex", "admins"), await s.person("sam", "admins")
        ids = {n: p["id"] for n, p in (await everyone(alex)).items()}
        assert (await alex.go(f"/api/people/{ids['alex']}", "PUT", {"role": "blocked"})).status_code == 409
        assert (await alex.go(f"/api/people/{ids['alex']}", "DELETE")).status_code == 409
        assert (await alex.go(f"/api/people/{ids['sam']}", "PUT", {"role": "user"})).status_code == 409
        assert (await alex.go(f"/api/people/{ids['sam']}", "PUT", {"role": "king"})).status_code == 400
        assert (await alex.go(f"/api/people/{ids['sam']}", "PUT", {"role": "blocked"})).status_code == 200
        assert await sam.role() == "blocked" and (await sam.go("/api/people")).status_code == 401


async def test_blocking_reaches_every_part_even_later(site):
    async with site() as s:
        admin, _ = await s.person("alex", "admins"), await s.person("kim", "family")
        kim = (await everyone(admin))["kim"]["id"]
        s.fakes["tools"].problem = {("PUT", "people"): (500, None, None)}
        await admin.go(f"/api/people/{kim}", "PUT", {"role": "blocked"})
        blocked = ("PUT", f"people/{kim}", {"blocked": True})
        assert blocked in s.fakes["s2s"].calls and blocked in s.fakes["speaker"].calls
        waiting, = (await everyone(admin))["kim"]["unconfirmed"]
        assert waiting["part"] == "tools" and "Part tools" in waiting["problem"]
        s.fakes["tools"].problem = None
        await until(lambda: not s.store.untold())
        assert s.fakes["tools"].calls[-1] == blocked
        await admin.go(f"/api/people/{kim}", "PUT", {"role": "user"})
        assert all(f.calls[-1] == ("PUT", f"people/{kim}", {"blocked": False}) for f in s.fakes.values())


async def test_only_the_newest_change_counts(tmp_path):
    store = Store(str(tmp_path / "c.db"), ["s2s"])
    store.import_people([{"id": "p", "issuer": "i", "subject": "s", "name": "P", "email": None, "role": "user", "in_admin_group": False}])
    store.set_role("p", "blocked")
    old, = store.untold()
    store.set_role("p", "user")
    store.set_role("p", "blocked")
    store.told(old)  # the answer to the first one arrives late
    assert [u.state for u in store.untold()] == ["blocked"]
    # After a restart, a blocked person is passed on again: a part may have been restored from a backup.
    store.told(store.untold()[0])
    assert not store.untold()
    store.close()
    again = Store(str(tmp_path / "c.db"), ["s2s", "tools"])
    assert {u.part for u in again.untold()} == {"s2s", "tools"}
    again.close()


async def test_deleting_someone(site):
    async with site() as s:
        admin, kim = await s.person("alex", "admins"), await s.person("kim", "family")
        who = (await everyone(admin))["kim"]["id"]
        s.fakes["s2s"].problem = {("DELETE", "people"): (409, "in_use", "Someone else uses kims-tutor.")}
        r = await admin.go(f"/api/people/{who}", "DELETE")
        assert r.json() == {"ok": True, "done": False}
        assert ("PUT", f"people/{who}", {"blocked": True}) in s.fakes["s2s"].calls  # nothing of theirs works meanwhile
        assert (await everyone(admin))["kim"]["unconfirmed"][0]["problem"] == "Someone else uses kims-tutor."
        assert await kim.role() == "leaving" and (await kim.go("/api/people")).status_code == 401
        assert (await admin.go(f"/api/people/{who}", "PUT", {"role": "admin"})).status_code == 409
        s.fakes["s2s"].problem = None
        await until(lambda: s.store.account(who) is None)
        assert await kim.role() is None
        again = await s.person("kim", "family")
        assert await again.role() == "pending" and (await everyone(admin))["kim"]["id"] != who


def known(**more):
    return {"id": "0011223344556677", "name": "Kim", "email": "k@example.com", "role": "user", "in_admin_group": False,
            "subject": "kim", "issuer": "", **more}


async def test_people_keep_the_id_that_owns_their_phones(site):
    async with site([known(issuer="http://127.0.0.1:1/other/")]) as s:
        await until(lambda: s.store.imported)
        # Another provider with the same subject is someone else.
        assert await (await s.person("kim", "family")).role() == "pending"
    kim = known(issuer="PROVIDER")
    async with site([], db_path=":memory:") as s:
        s.store._db.execute("DELETE FROM settings WHERE key='people_imported'")
        s.fakes["tools"].people = [{**kim, "issuer": s.provider.issuer.replace("/o/app", "/o/tools/")}]
        await until(lambda: s.store.imported)
        v = await s.person("kim", "family")
        assert await v.role() == "user" and [a.id for a in s.store.accounts()] == [kim["id"]]
        assert await (await s.person("kim", "family")).role() == "user" and len(s.store.accounts()) == 1


async def test_admins_only_through_the_group_dont_stay_admins(site):
    async with site([known(role="admin", in_admin_group=True), known(id="2", subject="b", role="blocked")]) as s:
        await until(lambda: s.store.imported)
        assert s.store.account(known()["id"]).role == "admin"
        assert dataclasses.replace(s.store.account(known()["id"]), in_admin_group=False).role == "user"
        await until(lambda: ("PUT", "people/2", {"blocked": True}) in s.fakes["s2s"].calls)


async def test_nobody_signs_in_before_the_takeover(site):
    old = {k: v for k, v in known().items() if k not in ("subject", "issuer")}
    async with site([old]) as s:
        assert (await s.person("kim", "family")).problem == "not_ready" and not s.store.accounts()
        admin = s.visitor()
        await admin.password()
        assert "too old" in (await admin.go("/api/overview")).json()["import_problem"]
        s.fakes["tools"].people = []
        assert (await s.person("kim", "family")).problem is None


async def test_overview(site):
    async with site() as s:
        admin = s.visitor()
        await admin.password()
        s.fakes["tools"].key = "changed" * 8
        s.fakes["speaker"].problem = {("GET", "status"): (200, None, None)}
        r = await admin.go("/api/overview")
        got = {p["id"]: p for p in r.json()["parts"]}
        assert got["s2s"]["ok"] and got["s2s"]["checks"][0]["detail"] == "0 of 8 in use"
        assert "management key" in got["tools"]["problem"] and "doesn't understand" in got["speaker"]["problem"]
        assert not re.search("|".join(f.key for f in s.fakes.values()), r.text)


async def test_settings(monkeypatch):
    for k, v in {"S2S_MANAGEMENT_URL": "http://s2s:8766/", "S2S_MANAGEMENT_KEY": "k" * 32}.items():
        monkeypatch.setenv(k, v)
    s = config.from_env()
    assert s.parts[0].url == "http://s2s:8766" and s.local_admin and "k" * 32 not in repr(s)
    for name, value in (("S2S_MANAGEMENT_KEY", "short"), ("TOOLS_MANAGEMENT_URL", "http://t"), ("PUBLIC_URL", "http://x.test"),
                        ("OIDC_ISSUER", "https://idp.test"), ("LOCAL_ADMIN_LOGON", "maybe"), ("PORT", "x")):
        with monkeypatch.context() as m, pytest.raises(SystemExit):
            m.setenv(name, value)
            config.from_env()
    monkeypatch.setenv("TOOLS_MANAGEMENT_URL", "http://t")
    monkeypatch.setenv("TOOLS_MANAGEMENT_KEY", "k" * 32)
    with pytest.raises(SystemExit, match="own management key"):
        config.from_env()
