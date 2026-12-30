"""The console's own code against the three real parts."""

import asyncio
import sqlite3
import sys
from pathlib import Path

import pytest
from parts import PARTS, key, phone, running, voice

sys.path.insert(0, str(Path(__file__).parents[1]))

from encadence.config import PartSettings, Settings  # noqa: E402
from encadence.parts import Parts  # noqa: E402
from encadence.store import Store  # noqa: E402

pytestmark = pytest.mark.xdist_group("console")
KIM = "00112233aabbccdd"


@pytest.mark.skipif(not all(p.python for p in PARTS), reason="needs all three parts")
def test_takeover_status_blocking_and_deleting(tmp_path):
    s2s, tools, speaker = PARTS
    folders = [tmp_path / p.name for p in PARTS]
    for f in folders:
        f.mkdir()
    with running(s2s, folders[0], "a" * 40) as a, running(tools, folders[1], "b" * 40) as b, running(speaker, folders[2], "c" * 40) as c:
        db = sqlite3.connect(folders[1] / tools.file, timeout=5)
        db.execute("INSERT INTO people (issuer,subject,name,email,last_sign_in,id,role,in_admin_group) VALUES ('https://idp.test/tools/','kim','Kim','k@example.com',1,?,'user',0)", (KIM,))
        db.commit()
        db.close()
        made = [(a, "keys", key(a, "Kim's phone", KIM)["id"]), (b, "phones", phone(b, "Kim's phone", KIM)["id"]), (c, "voices", voice(c, "Kim", KIM)["id"])]
        ids = ("s2s", "tools", "speaker")
        settings = Settings(parts=tuple(PartSettings(i, i, f"http://127.0.0.1:{r.port}", r.key) for i, r in zip(ids, (a, b, c))))
        store = Store(str(tmp_path / "console.db"), ids)

        async def go():
            parts = Parts(settings, store)
            try:
                await parts.import_people()
                assert store.imported, parts.import_problem
                kim, = store.accounts()
                assert (kim.id, kim.role) == (KIM, "user")
                status = await parts.status()
                assert all(s["problem"] is None and s["checks"] for s in status), status
                store.set_role(KIM, "blocked")
                await parts.tell()
                assert not store.untold()
                blocked = b.api.get(f"phones/{made[1][2]}").json()
                assert blocked["blocked"] is True, blocked
                store.set_role(KIM, "user")
                await parts.tell()
                assert b.api.get(f"phones/{made[1][2]}").json()["blocked"] is False
                store.delete(KIM)
                await parts.tell()
                assert store.account(KIM) is None, store.untold()
            finally:
                await parts.close()
        asyncio.run(go())
        store.close()
        for r, kind, item in made:
            assert r.api.get(f"{kind}/{item}").status_code == 404, kind
