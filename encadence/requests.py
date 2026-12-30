"""What every request handler needs: who is asking, what they sent, and how to refuse."""

import json
from dataclasses import dataclass

from starlette.requests import Request

from .store import ADMIN, Account

MAX_BODY = 64 * 1024
PASSWORD_PERSON = "local-admin"  # Acting-Person of whoever signed in with the password


class Refused(Exception):
    def __init__(self, status: int, message: str, field: str | None = None):
        self.status, self.message, self.field = status, message, field


@dataclass(frozen=True)
class Visitor:
    """Who is asking. Without an account, it's whoever knows the admin password."""
    account: Account | None = None

    @property
    def id(self) -> str:
        return self.account.id if self.account else PASSWORD_PERSON

    @property
    def role(self) -> str:
        return self.account.role if self.account else ADMIN

    @property
    def admin(self) -> bool:
        return self.role == ADMIN

    def __str__(self):
        return f"{self.account.name} ({self.id})" if self.account else "the admin password"


async def read_bytes(request: Request, limit: int) -> bytes:
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > limit:
            raise Refused(413, "That's too large.")
    return bytes(raw)


async def read_body(request: Request) -> dict:
    try:
        data = json.loads(await read_bytes(request, MAX_BODY))
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise Refused(400, "Send a JSON object.")
    return data
