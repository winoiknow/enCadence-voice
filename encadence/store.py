"""What the console itself remembers: people, their roles, and what it still has to tell the parts.

Everything else (devices, models, voices) stays in the parts, so they keep working without the console.
"""

import contextlib
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
  id TEXT PRIMARY KEY, issuer TEXT NOT NULL, subject TEXT NOT NULL, name TEXT NOT NULL, email TEXT,
  role TEXT NOT NULL, in_admin_group INTEGER NOT NULL DEFAULT 0, last_sign_in REAL,
  imported INTEGER NOT NULL DEFAULT 0,  -- from the Device Tools Server, and not signed in here yet
  UNIQUE (issuer, subject));
CREATE TABLE IF NOT EXISTS untold (  -- what a part hasn't confirmed yet
  person TEXT NOT NULL, part TEXT NOT NULL, state TEXT NOT NULL, change TEXT NOT NULL, problem TEXT,
  PRIMARY KEY (person, part));
CREATE TABLE IF NOT EXISTS access (  -- who may use a model, or build with a service. Admins and owners always may.
  thing TEXT NOT NULL, person TEXT NOT NULL, PRIMARY KEY (thing, person));  -- person '*' is everyone who is approved
CREATE TABLE IF NOT EXISTS devices (  -- what s2s doesn't know about its keys
  key TEXT PRIMARY KEY, kind TEXT NOT NULL, phone TEXT UNIQUE);  -- phone: the same device in the tools server
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
VERSION = 1

PENDING, USER, BUILDER, ADMIN, BLOCKED, LEAVING = "pending", "user", "builder", "admin", "blocked", "leaving"
GIVEN = (USER, BUILDER, ADMIN, BLOCKED)  # what an admin can choose; LEAVING is someone being deleted
PHONE, SPEAKER, PROGRAM = "phone", "speaker", "program"
EVERYONE = "*"
OPEN, GONE = "open", "gone"  # with BLOCKED: what a part can be told about someone


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    email: str | None
    given_role: str
    in_admin_group: bool
    last_sign_in: float | None

    @property
    def role(self) -> str:
        return ADMIN if self.in_admin_group and self.given_role not in (BLOCKED, LEAVING) else self.given_role

    @property
    def approved(self) -> bool:
        return self.role in (USER, BUILDER, ADMIN)


@dataclass(frozen=True)
class Untold:
    person: str
    part: str
    state: str
    change: str  # which change this belongs to, so confirming an old one doesn't hide a newer one
    problem: str | None


def _slow_hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024).hex()


class Store:
    def __init__(self, path: str, parts=(), clock=time.time):
        self.clock, self.parts = clock, tuple(parts)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, isolation_level=None, timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > VERSION:
            raise SystemExit(f"{path} was made by a newer version of the console")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._db.execute(f"PRAGMA user_version={VERSION}")
        with self._together():  # a part may be new, or restored from an old backup
            for a in self.accounts():
                if a.role in (BLOCKED, LEAVING):
                    self._tell(a.id, BLOCKED if a.role == BLOCKED else GONE)

    def close(self):
        self._db.close()

    @contextlib.contextmanager
    def _together(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # People

    @staticmethod
    def _account(row) -> Account | None:
        return row and Account(row["id"], row["name"], row["email"], row["role"], bool(row["in_admin_group"]), row["last_sign_in"])

    def account(self, person: str) -> Account | None:
        return self._account(self._db.execute("SELECT * FROM people WHERE id=?", (person,)).fetchone())

    def accounts(self) -> list[Account]:
        return [self._account(r) for r in self._db.execute("SELECT * FROM people ORDER BY name COLLATE NOCASE, id")]

    def _known(self, person):
        """Their row. Someone imported had signed in to another application at the same provider, which gives
        each application its own issuer address, so there only the provider's host has to match."""
        row = self._db.execute("SELECT * FROM people WHERE issuer=? AND subject=?", (person.issuer, person.subject)).fetchone()
        if row:
            return row
        same = [r for r in self._db.execute("SELECT * FROM people WHERE imported=1 AND subject=?", (person.subject,))
                if urlsplit(r["issuer"]).netloc == urlsplit(person.issuer).netloc]
        return same[0] if len(same) == 1 else None

    def signed_in(self, person) -> Account:
        """Record a sign-in. Newcomers are pending; a role given earlier is kept."""
        with self._together():
            row = self._known(person)
            who = row["id"] if row else secrets.token_hex(8)
            self._db.execute(
                "INSERT INTO people (id,issuer,subject,name,email,role,in_admin_group,last_sign_in) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT (id) DO UPDATE SET issuer=excluded.issuer, name=excluded.name, email=excluded.email, "
                "in_admin_group=excluded.in_admin_group, last_sign_in=excluded.last_sign_in, imported=0",
                (who, person.issuer, person.subject, person.name, person.email, PENDING, int(person.in_admin_group), self.clock()))
            return self.account(who)

    def left_groups(self, person) -> str | None:
        """The provider no longer lets this person in; returns their ID if they had been here."""
        with self._together():
            row = self._known(person)
            if row:
                self._db.execute("UPDATE people SET in_admin_group=0 WHERE id=?", (row["id"],))
            return row and row["id"]

    def import_people(self, people: list[dict]):
        """Take over the people the Device Tools Server knows, with the same IDs, so phones keep their owners. Only once."""
        with self._together():
            for p in people:
                role = USER if p["in_admin_group"] and p["role"] == ADMIN else p["role"]
                self._db.execute("INSERT OR IGNORE INTO people (id,issuer,subject,name,email,role,in_admin_group,imported) VALUES (?,?,?,?,?,?,?,1)",
                                 (p["id"], p["issuer"], p["subject"], p["name"], p["email"],
                                  role if role in (PENDING, *GIVEN) else PENDING, int(p["in_admin_group"])))
                if role == BLOCKED:
                    self._tell(p["id"], BLOCKED)
            self.set_setting("people_imported", str(len(people)))

    @property
    def imported(self) -> bool:
        return self.setting("people_imported") is not None

    def set_role(self, person: str, role: str):
        with self._together():
            before = self.account(person).role
            self._db.execute("UPDATE people SET role=? WHERE id=?", (role, person))
            if BLOCKED in (role, before) and role != before:
                self._tell(person, BLOCKED if role == BLOCKED else OPEN)

    def delete(self, person: str):
        """They can't sign in from now on. The account goes once every part has deleted what they owned."""
        with self._together():
            self._db.execute("UPDATE people SET role=? WHERE id=?", (LEAVING, person))
            self._tell(person, GONE)
            self._finish(person)

    # Telling the parts

    def _tell(self, person: str, state: str):
        for part in self.parts:
            self._db.execute("INSERT OR REPLACE INTO untold VALUES (?,?,?,?,NULL)", (person, part, state, secrets.token_hex(8)))

    def untold(self) -> list[Untold]:
        # Only parts that are still set up: one that was taken away will never answer.
        return [Untold(*r) for r in self._db.execute("SELECT * FROM untold ORDER BY rowid") if r["part"] in self.parts]

    def told(self, item: Untold):
        with self._together():
            self._db.execute("DELETE FROM untold WHERE person=? AND part=? AND change=?", (item.person, item.part, item.change))
            self._finish(item.person)

    def not_told(self, item: Untold, problem: str):
        self._db.execute("UPDATE untold SET problem=? WHERE person=? AND part=? AND change=?",
                         (problem, item.person, item.part, item.change))

    def _finish(self, person: str):
        if not any(u.person == person for u in self.untold()):
            self._db.execute("DELETE FROM access WHERE person=? AND EXISTS (SELECT 1 FROM people WHERE id=? AND role=?)", (person, person, LEAVING))
            self._db.execute("DELETE FROM people WHERE id=? AND role=?", (person, LEAVING))

    # Who may use what

    def access(self) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        for r in self._db.execute("SELECT thing, person FROM access"):
            found.setdefault(r["thing"], set()).add(r["person"])
        return found

    def set_access(self, access: dict[str, set[str]]):
        """Replaces all of it, also for what was deleted meanwhile."""
        with self._together():
            self._db.execute("DELETE FROM access")
            self._db.executemany("INSERT INTO access VALUES (?,?)", [(t, p) for t, people in access.items() for p in people])

    # Devices

    def devices(self) -> dict[str, tuple[str, str | None]]:
        """For each s2s key: what kind of thing has it, and its phone in the tools server."""
        return {r["key"]: (r["kind"], r["phone"]) for r in self._db.execute("SELECT * FROM devices")}

    def set_device(self, key: str, kind: str, phone: str | None = None):
        with self._together():
            if phone:
                self._db.execute("UPDATE devices SET phone=NULL WHERE phone=?", (phone,))
            self._db.execute("INSERT OR REPLACE INTO devices VALUES (?,?,?)", (key, kind, phone))

    def forget_device(self, key: str):
        self._db.execute("DELETE FROM devices WHERE key=?", (key,))

    # Settings and the admin password

    def setting(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row and row[0]

    def set_setting(self, key: str, value: str):
        self._db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def set_admin_password(self, password: str):
        salt = secrets.token_bytes(16)
        self.set_setting("admin_password", f"{salt.hex()}:{_slow_hash(password, salt)}")

    def admin_password_hash(self) -> str | None:
        return self.setting("admin_password")

    @staticmethod
    def password_matches(password: str, stored: str) -> bool:
        salt, expected = stored.split(":")
        return hmac.compare_digest(_slow_hash(password, bytes.fromhex(salt)), expected)
