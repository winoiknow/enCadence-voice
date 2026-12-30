"""Settings, from environment variables."""

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

LOOPBACK = ("http://127.0.0.1:", "http://localhost:")


@dataclass(frozen=True)
class PartSettings:
    id: str
    name: str
    url: str  # without /manage/v1
    key: str = field(repr=False)


@dataclass(frozen=True)
class Settings:
    db_path: str = "console.db"
    listen_host: str = "127.0.0.1"
    port: int = 8780
    public_url: str = ""           # the console's own address, for signing in and for setup codes
    realtime_url: str = ""         # where devices and programs reach s2s, for setup codes and API keys
    trusted_proxies: str = ""
    parts: tuple[PartSettings, ...] = ()

    local_admin: bool = True
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = field(default="", repr=False)
    oidc_admin_group: str = ""     # its members are always admins
    oidc_user_group: str = ""      # its members may ask an admin for access
    oidc_name: str = "single sign-on"

    tell_every: float = 15         # seconds between tries to reach a part that hasn't confirmed
    part_timeout: float = 5
    setup_lifetime: float = 600    # seconds a setup code works

    def __post_init__(self):
        if self.public_url and not self.public_url.startswith(("https://", *LOOPBACK)):
            raise SystemExit("PUBLIC_URL must start with https://")
        if self.realtime_url and not self.realtime_url.startswith(("wss://", "ws://127.0.0.1:", "ws://localhost:")):
            raise SystemExit("REALTIME_URL must start with wss://")
        if self.oidc_issuer and not self.oidc_issuer.startswith(("https://", *LOOPBACK)):
            raise SystemExit("OIDC_ISSUER must start with https://")
        if self.oidc_issuer and not self.public_url:
            raise SystemExit("OIDC_ISSUER needs PUBLIC_URL, the console's own address")
        for part in self.parts:
            if len(part.key) < 32:
                raise SystemExit(f"{part.id.upper()}_MANAGEMENT_KEY must be the part's own MANAGEMENT_API_KEY, at least 32 characters")
            if urlsplit(part.url).scheme not in ("http", "https"):
                raise SystemExit(f"{part.id.upper()}_MANAGEMENT_URL must start with http:// or https://")
        if len({p.key for p in self.parts}) < len(self.parts):
            raise SystemExit("Give each part its own management key")

    @property
    def hosts(self) -> list[str]:
        return ["127.0.0.1", "localhost", *([urlsplit(self.public_url).hostname] if self.public_url else [])]


PARTS = {"s2s": "Conversations", "tools": "Phone actions", "speaker": "Voice recognition"}


def _switch(name: str, default: bool) -> bool:
    text = os.environ.get(name, "").strip().lower()
    if text in ("", "true", "false"):
        return text == "true" if text else default
    raise SystemExit(f"{name} must be True or False")


def _parts(env):
    for part, name in PARTS.items():
        url, key = (env(f"{part.upper()}_MANAGEMENT_{x}", "").strip() for x in ("URL", "KEY"))
        if url or key:
            if not (url and key):
                raise SystemExit(f"Set both {part.upper()}_MANAGEMENT_URL and {part.upper()}_MANAGEMENT_KEY, or neither")
            yield PartSettings(part, name, url.rstrip("/"), key)


def from_env() -> Settings:
    env = os.environ.get
    try:
        port = int(env("PORT", "").strip() or Settings.port)
    except ValueError:
        raise SystemExit("PORT must be a port number") from None
    return Settings(
        db_path=env("DB_PATH", Settings.db_path), listen_host=env("LISTEN_HOST", "").strip() or "127.0.0.1", port=port,
        public_url=env("PUBLIC_URL", "").strip().rstrip("/"), trusted_proxies=env("TRUSTED_PROXIES", "").strip(),
        realtime_url=env("REALTIME_URL", "").strip().rstrip("/"),
        parts=tuple(_parts(env)),
        # Without single sign-on it's the only way in, so on unless turned off.
        local_admin=_switch("LOCAL_ADMIN_LOGON", default=not env("OIDC_ISSUER", "").strip()),
        oidc_issuer=env("OIDC_ISSUER", "").strip(), oidc_client_id=env("OIDC_CLIENT_ID", "").strip(),
        oidc_client_secret=env("OIDC_CLIENT_SECRET", "").strip(), oidc_admin_group=env("OIDC_ADMIN_GROUP", "").strip(),
        oidc_user_group=env("OIDC_USER_GROUP", "").strip(), oidc_name=env("OIDC_NAME", "").strip() or "single sign-on")
