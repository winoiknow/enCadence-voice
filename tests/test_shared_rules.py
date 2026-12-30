"""The rules every part must follow, so that the console can treat them alike. See "Rules for every part" in API.md."""

import os
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from parts import PARTS, TIME, Running, running

KEY = "management-key-of-this-test-only-"


def _params(items, name):
    return [pytest.param(i, id=name(i), marks=pytest.mark.xdist_group((i[0] if isinstance(i, tuple) else i).name)) for i in items]


EVERY_PART = _params(PARTS, lambda p: p.name)
EVERY_KIND = _params([(p, k) for p in PARTS for k in p.kinds], lambda i: i[1].path)


def needs(part):
    if not part.python:
        (pytest.fail if os.environ.get("REQUIRE_ALL") else pytest.skip)(f"no Python set for {part.name}, see README.md")


@pytest.fixture(scope="session")
def started(tmp_path_factory):
    """Each part is started once, when first needed."""
    open_, found = [], {}

    def get(part):
        needs(part)
        if part.name not in found:
            context = running(part, tmp_path_factory.mktemp(part.name), KEY + part.name)
            found[part.name] = context.__enter__()
            open_.append(context)
        return found[part.name]

    yield get
    for context in open_:
        context.__exit__(None, None, None)


@pytest.fixture
def r(request, started):
    return started(request.param)


@pytest.fixture
def rk(request, started):
    part, kind = request.param
    return started(part), kind


each_part = pytest.mark.parametrize("r", EVERY_PART, indirect=True)
each_kind = pytest.mark.parametrize("rk", EVERY_KIND, indirect=True)


def problem(response):
    """Checks the form of an error; returns its status, code and field."""
    assert response.headers["content-type"].startswith("application/json"), response.text
    body = response.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "field", "items"}, body
    error = body["error"]
    assert isinstance(error["message"], str) and error["message"][0].isupper() and isinstance(error["items"], list), body
    return response.status_code, error["code"], error["field"]


def names(r, kind):
    return [i["name"] for i in r.api.get(kind.path).json()["items"]]


# Every part


@each_part
def test_it_says_who_it_is(r):
    assert httpx.get(str(r.api.base_url) + "health").json() == {"ok": True}  # without a key
    about, status = r.api.get("about").json(), r.api.get("status").json()
    assert about["part"] == r.part.name and about["version"][0].isdigit()
    assert {k.path for k in r.part.kinds} | {"people"} <= set(about["supports"])
    assert isinstance(status["ok"], bool) and status["checks"]
    assert all(set(c) == {"name", "ok", "detail"} for c in status["checks"])


@each_part
def test_nothing_works_without_the_key(r):
    paths = ["about", "status", "nonsense", *(k.path for k in r.part.kinds), *(k.path + "/x" for k in r.part.kinds)]
    requests = [("GET", p) for p in paths] + [("PUT", "people/x"), ("DELETE", "people/x")] + [
        (m, k.path + end) for k in r.part.kinds for m, end in (("POST", ""), ("PATCH", "/x"), ("DELETE", "/x"))]
    others = [f"Bearer {KEY}{p.name}" for p in PARTS if p is not r.part]
    for method, path in requests:
        for wrong in ("", "Bearer", "Bearer wrong", f"Basic {r.key}", f"Bearer {r.key}x", *others):
            refused = r.api.request(method, path, headers={"Authorization": wrong})
            assert problem(refused) == (401, "unauthorized", None), (method, path, wrong)
        for person in ("", "two words", "x" * 65):
            refused = r.api.request(method, path, headers={"Acting-Person": person})
            assert problem(refused) == (400, "invalid", "Acting-Person"), (method, path, person)


@each_part
def test_what_doesnt_exist(r):
    assert problem(r.api.get("nonsense")) == (404, "not_found", None)
    for kind in r.part.kinds:
        for method in ("GET", "DELETE", "PATCH"):
            sent = {"json": {"revision": 1}} if method == "PATCH" else {}
            assert problem(r.api.request(method, kind.path + "/nope", **sent)) == (404, "not_found", None), (method, kind.path)
        assert 400 <= problem(r.api.put(kind.path, json={}))[0] < 500  # there's no PUT


@each_part
def test_people(r):
    kinds = [k for k in r.part.kinds if k.owned]
    made = [(k, k.make(r, r.name(), "kim")["id"], k.make(r, r.name(), "sam")["id"]) for k in kinds]
    for blocked in (True, True, False, False):  # the console repeats until every part has confirmed
        assert r.api.put("people/kim", json={"blocked": blocked}).status_code == 200
        for kind, kims, _ in made:
            assert r.api.get(f"{kind.path}/{kims}").json()["owner"] == "kim"  # nothing is deleted
    for body, field in (({"blocked": "yes"}, "blocked"), ({"blocked": 1}, "blocked"), ({}, "blocked"), ([], None)):
        assert problem(r.api.put("people/kim", json=body)) == (400, "invalid", field), body
    assert problem(r.api.put("people/two%20words", json={"blocked": True}))[:2] == (400, "invalid")
    for _ in range(2):
        assert r.api.delete("people/kim").status_code == 200
    assert r.api.delete("people/never-seen").status_code == 200
    for kind, kims, sams in made:
        assert r.api.get(f"{kind.path}/{kims}").status_code == 404 and r.api.get(f"{kind.path}/{sams}").status_code == 200


# Every kind of item


@each_kind
def test_from_making_to_removing(rk):
    r, kind = rk
    name = r.name()
    made = kind.make(r, name, "kim" if kind.owned else None)
    path = f"{kind.path}/{made['id']}"
    one = r.api.get(path).json()
    assert one["name"] == name and one["revision"] == 1 and (not kind.owned or one["owner"] == "kim")
    assert {k: v for k, v in made.items() if k != "key"} == one
    assert one in r.api.get(kind.path).json()["items"]
    for field in kind.times:
        assert one[field] is None or TIME.fullmatch(one[field]), field

    changed = r.api.patch(path, json={"revision": 1, **kind.change}).json()
    assert changed == {**one, **kind.change, "revision": 2} == r.api.get(path).json()  # and nothing else
    renamed = r.api.patch(path, json={"revision": 2, "name": name + "-new"}).json()
    assert renamed == {**changed, "name": name + "-new", "revision": 3}
    if kind.owned:
        assert r.api.patch(path, json={"revision": 3, "owner": None}).json()["owner"] is None
    assert r.api.delete(path).status_code == 200
    assert problem(r.api.delete(path)) == (404, "not_found", None) and name + "-new" not in names(r, kind)


@each_kind
def test_lost_answers(rk):
    r, kind = rk
    name = r.name()
    made, other = kind.make(r, name), kind.make(r, r.name())
    if kind.unique:
        with pytest.raises(AssertionError, match="name_taken"):
            kind.make(r, name)
        taken = r.api.patch(f"{kind.path}/{other['id']}", json={"revision": 1, "name": name})
        assert problem(taken) == (409, "name_taken", None) and taken.json()["error"]["items"] == [made["id"]]
        assert names(r, kind).count(name) == 1
    same = r.api.patch(f"{kind.path}/{made['id']}", json={"revision": 1, "name": name})
    assert same.status_code == 200  # its own name is free for itself


@each_kind
def test_two_admins_at_once(rk):
    r, kind = rk
    path = f"{kind.path}/{kind.make(r, r.name())['id']}"
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda n: r.api.patch(path, json={"revision": 1, "name": f"{path[-6:]}-{n}"}), range(8)))
    won = [a.json() for a in answers if a.status_code == 200]
    assert len(won) == 1 and won[0]["revision"] == 2 and r.api.get(path).json()["name"] == won[0]["name"]
    assert {problem(a) for a in answers if a.status_code != 200} == {(409, "changed", None)}
    assert problem(r.api.patch(path, json={"revision": 9, "name": "x"})) == (409, "changed", None)


@each_kind
def test_mistakes_name_the_field(rk):
    r, kind = rk
    path = f"{kind.path}/{kind.make(r, r.name())['id']}"
    before = r.api.get(path).json()
    wrong = [({"name": "x"}, "revision"), ({"revision": "1", "name": "x"}, "revision"), ({"revision": None, "name": "x"}, "revision"),
             ({"revision": 1, "name": ""}, "name"), ({"revision": 1, "name": 5}, "name"), ({"revision": 1, "name": None}, "name"),
             ({"revision": 1, "name": "x" * 500}, "name"), ({"revision": 1, "colour": "red"}, "colour"), ({"revision": 1, "id": "mine"}, "id")]
    if kind.owned:
        wrong += [({"revision": 1, "owner": "two words"}, "owner"), ({"revision": 1, "owner": 5}, "owner"), ({"revision": 1, "owner": ""}, "owner")]
    for body, field in wrong:
        assert problem(r.api.patch(path, json=body)) == (400, "invalid", field), body
    for raw in (b"", b"{", b"[]", b"5", b"null", b"\xff", b"[" * 50_000):
        for method, where in (("PATCH", path), ("POST", kind.path if kind.path != "phones" else "pairings")):
            assert problem(r.api.request(method, where, content=raw, headers={"Content-Type": "application/json"})) == (400, "invalid", None), raw[:9]
    assert r.api.get(path).json() == before


# Secrets, and the switch. Last, so that the log and the data hold everything from before.


@each_part
def test_secrets_never_come_back(r):
    for kind in r.part.kinds:
        kind.make(r, r.name())
    assert len(r.secrets) > (1 if r.part.name != "speaker-id" else 0)
    lists = "".join(r.api.get(p).text for p in (*(k.path for k in r.part.kinds), "about", "status"))
    data = b"".join(f.read_bytes() for f in r.folder.rglob("*") if f.is_file() and f != r.log)
    log = r.output()
    assert data and "admin-1" in log  # who did it
    for secret in r.secrets:
        assert secret not in lists and secret not in log and secret.encode() not in data


@each_part
def test_only_this_machine_can_reach_it(r):
    addresses = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}
    for address in addresses:
        with pytest.raises(OSError):
            socket.create_connection((address, r.port), timeout=3).close()


@pytest.mark.parametrize("part", EVERY_PART)
def test_the_switch_never_changes_the_data(part, tmp_path):
    needs(part)
    kind = part.kinds[-1]
    with running(part, tmp_path, KEY + part.name) as r:
        kept, removed = kind.make(r, r.name()), kind.make(r, r.name())
        r.api.delete(f"{kind.path}/{removed['id']}")
        before = r.api.get(kind.path).json()
    with running(part, tmp_path, KEY + part.name, UNIFIED_SYSTEM_ACCESS="False") as r:
        assert not r.answers(str(r.api.base_url) + "health")
    with running(part, tmp_path, KEY + part.name) as r:
        assert r.api.get(kind.path).json() == before and [i["id"] for i in before["items"]] == [kept["id"]]


@pytest.mark.parametrize("wrong", [{"MANAGEMENT_API_KEY": "short"}, {"MANAGEMENT_API_KEY": ""}, {"UNIFIED_SYSTEM_ACCESS": "maybe"}], ids=["short", "none", "maybe"])
@pytest.mark.parametrize("part", EVERY_PART)
def test_wrong_settings_stop_the_start(part, wrong, tmp_path):
    needs(part)
    r = Running(part, tmp_path, KEY + part.name, **wrong)
    r.start()
    try:
        assert r.process.wait(60) != 0
    except subprocess.TimeoutExpired:
        pytest.fail(f"it started anyway:\n{r.output()[-2000:]}")
    finally:
        r.stop()
    assert next(iter(wrong)) in r.output()  # says which setting
