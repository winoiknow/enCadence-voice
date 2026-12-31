"""The console's web server: signing in, and who may do what.

People sign in with single sign-on, or as the built-in admin with a password. LOCAL_ADMIN_LOGON turns the password
on, as a way in when the provider is down. A person's role is looked up for each request, so changes apply at once.

Beyond this machine it insists on HTTPS. Changes need a custom header, which other websites can't make a browser send.
The parts trust the console, so every check of a person's rights must happen here.
"""

import asyncio
import contextlib
import logging
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from .config import Settings
from .limits import RateLimiter
from .manage import Manage
from .parts import Parts, PartProblem
from .requests import Refused, Visitor, read_body
from .sso import SignInFailed, SingleSignOn
from .store import ADMIN, BLOCKED, BUILDER, GIVEN, LEAVING, USER, Account, Store

log = logging.getLogger("encadence.web")

PAGE = Path(__file__).parent / "page"
EVERY_ROLE = (USER, BUILDER, ADMIN)

COOKIE = "encadence"
SSO_COOKIE = "__Host-encadence-sso"
SSO_WITHIN = 10 * 60
SIGNED_IN_FOR = 12 * 3600
SIGN_INS_PER_MINUTE = 5
REMOTE_SIGN_INS_PER_MINUTE = 20  # from all addresses together, as a visitor may be able to fake theirs
LOCAL = {"127.0.0.1", "localhost"}

HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


@dataclass(frozen=True)
class Session:
    expires: float
    person: str | None = None         # with single sign-on
    password_hash: str | None = None  # with the password: changing it ends the session


def _local(request: Request) -> bool:
    """Opened as localhost, not through a proxy: on the server itself, or over an SSH tunnel to it."""
    return request.url.hostname in LOCAL and "x-forwarded-for" not in request.headers


class _Guard:
    """Adds the security headers and refuses plain HTTP from other machines."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)

        request = Request(scope)
        app = self.app
        if request.url.scheme != "https" and request.url.hostname not in LOCAL:
            app = PlainTextResponse("The console needs HTTPS. Open it through your reverse proxy, "
                                    "or as http://localhost on the server itself.", 403)
        await app(scope, receive, send_with_headers)


def build(settings: Settings, store: Store, parts: Parts) -> Starlette:
    limiter = RateLimiter()
    manage = Manage(settings, store, parts)
    sessions: dict[str, Session] = {}
    sso = SingleSignOn(settings, f"{settings.public_url}/sso/callback") if settings.oidc_issuer else None

    def visitor(request: Request) -> Visitor | None:
        session = sessions.get(request.cookies.get(COOKIE, ""))
        if session is None or time.monotonic() >= session.expires:
            return None
        if session.person:
            account = store.account(session.person)
            return account and Visitor(account)
        return Visitor() if settings.local_admin and session.password_hash == store.admin_password_hash() else None

    def open_session(request: Request, response: Response, **who):
        now = time.monotonic()
        for old in [k for k, s in sessions.items() if s.expires <= now]:
            del sessions[old]
        sessions.pop(request.cookies.get(COOKIE, ""), None)
        token = secrets.token_urlsafe(32)
        sessions[token] = Session(now + SIGNED_IN_FOR, **who)
        response.set_cookie(COOKIE, token, max_age=SIGNED_IN_FOR, httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    def api(handler, public=False, roles: tuple[str, ...] = (ADMIN,), alone=False):
        """alone: what it checks must still be true when it acts, so nothing else may change meanwhile."""
        async def run(request: Request):
            try:
                if request.method != "GET" and request.headers.get("x-encadence") != "console":
                    raise Refused(403, "Use the console for this.")
                if not public:
                    who = visitor(request)
                    if who is None or (who.account and not who.account.approved):
                        raise Refused(401, "Please sign in.")  # the page then finds out why
                    if who.role not in roles:
                        raise Refused(403, "You don't have access to this.")
                    request.state.who = who
                async with manage.changing if alone else contextlib.nullcontext():
                    return await handler(request)
            except Refused as e:
                return JSONResponse({"error": {"message": e.message, "field": e.field}}, e.status)
            except PartProblem as e:
                return JSONResponse({"error": {"message": e.message, "code": e.code, "field": e.field, "items": e.items}}, e.status)
        return run

    def page(file: str, kind: str):  # not guessed from the name: Windows can get that wrong, and browsers then refuse the script
        async def show(_: Request):
            return FileResponse(PAGE / file, media_type=kind)
        return show

    async def health(_: Request):
        return JSONResponse({"ok": True})

    # Signing in

    async def session(request: Request):
        who = visitor(request)
        return JSONResponse({
            "signed_in": who is not None, "name": who and who.account and who.account.name, "role": who and who.role,
            "sso": sso and {"name": settings.oidc_name, "ready": sso.ready},
            "password": "off" if not settings.local_admin else "set" if store.admin_password_hash() else "unset"})

    async def sign_in(request: Request):
        if not settings.local_admin:
            raise Refused(403, "Signing in with a password is turned off.")
        address = request.client.host if request.client else "?"
        if not (limiter.allow(address, SIGN_INS_PER_MINUTE)
                and (_local(request) or limiter.allow("remote", REMOTE_SIGN_INS_PER_MINUTE))):
            raise Refused(429, "Too many attempts. Wait a minute, then try again.")
        password, stored = (await read_body(request)).get("password"), store.admin_password_hash()
        if stored is None:
            raise Refused(409, "No admin password has been set yet.")
        # Slow on purpose, so not on the event loop.
        if not isinstance(password, str) or not await asyncio.to_thread(store.password_matches, password, stored):
            log.warning("sign-in refused for %s: wrong password", address)
            raise Refused(403, "That password isn't right.")
        log.info("signed in with the password from %s", address)
        return open_session(request, JSONResponse({"ok": True}), password_hash=stored)

    def back(problem: str = ""):
        response = RedirectResponse("/" + (f"?problem={problem}" if problem else ""), 303)
        response.delete_cookie(SSO_COOKIE, secure=True, httponly=True)
        return response

    async def sso_start(_: Request):
        if not (sso and sso.ready):
            return back("setup")
        try:
            address, keep = await sso.start()
        except SignInFailed as e:
            log.warning("single sign-on couldn't start: %s", e)
            return back(e.reason)
        response = RedirectResponse(address, 303)
        response.set_cookie(SSO_COOKIE, keep, max_age=SSO_WITHIN, httponly=True, samesite="lax", secure=True)
        return response

    async def sso_callback(request: Request):
        if not (sso and sso.ready):
            return back("setup")
        try:
            person = await sso.finish(request.query_params, request.cookies.get(SSO_COOKIE, ""))
        except SignInFailed as e:
            log.warning("single sign-on refused: %s", e)
            return back(e.reason)
        if not (person.in_admin_group or person.in_user_group):
            log.warning("single sign-on refused: %s isn't in the group for admins or users", person.name)
            gone = store.left_groups(person)
            for token in [k for k, s in sessions.items() if gone and s.person == gone]:
                del sessions[token]
            return back("not_member")
        if not parts.ready_for_people:
            await parts.import_people()
        if not parts.ready_for_people:
            log.warning("single sign-on refused: the Device Tools Server hasn't handed over its people yet")
            return back("not_ready")
        account = store.signed_in(person)
        log.info("%s signed in with single sign-on (%s)", Visitor(account), account.role)
        return open_session(request, back(), person=account.id)

    async def redeem(request: Request):
        """A phone sends the setup code it scanned. The code is the only proof, so guessing is slowed down."""
        address = request.client.host if request.client else "?"
        if not (limiter.allow(f"setup {address}", SIGN_INS_PER_MINUTE) and limiter.allow("setup", REMOTE_SIGN_INS_PER_MINUTE)):
            raise Refused(429, "Too many attempts. Wait a minute, then try again.")
        return await manage.redeem(request)

    async def sign_out(request: Request):
        sessions.pop(request.cookies.get(COOKIE, ""), None)
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE)
        return response

    # People

    async def people(request: Request):
        waiting: dict[str, list] = {}
        access = store.access()
        for u in store.untold():
            waiting.setdefault(u.person, []).append({"part": u.part, "name": parts.all[u.part].name, "problem": u.problem})
        return JSONResponse({"me": request.state.who.id, "items": [
            {"id": a.id, "name": a.name, "email": a.email, "role": a.role, "in_admin_group": a.in_admin_group,
             "last_sign_in": a.last_sign_in, "unconfirmed": waiting.get(a.id, []),
             "access": [t for t, who in access.items() if a.id in who]} for a in store.accounts()]})

    def someone_else(request: Request) -> Account:
        account = store.account(request.path_params["id"])
        if account is None:
            raise Refused(404, "That person has been deleted.")
        if account.id == request.state.who.id:
            raise Refused(409, "You can't change your own access. Ask another admin.")
        if account.role == LEAVING:
            raise Refused(409, "That person is being deleted.")
        return account

    async def set_role(request: Request):
        data = await read_body(request)
        role, things = data.get("role"), data.get("access")
        if role not in GIVEN:
            raise Refused(400, "That isn't a valid role.")
        account = someone_else(request)
        if account.in_admin_group and role not in (ADMIN, BLOCKED):
            raise Refused(409, f"They're in the admin group of {settings.oidc_name}. Remove them there first.")
        access = await manage.new_access(account, role, things)
        store.set_role(account.id, role)
        if access is not None:
            store.set_access(access)
        log.info("%s changed %s (%s) from %s to %s", request.state.who, account.name, account.id, account.role, role)
        if BLOCKED in (role, account.role):
            await parts.tell()
        return JSONResponse({"ok": True})

    async def delete_person(request: Request):
        account = someone_else(request)
        store.delete(account.id)
        log.info("%s deleted %s (%s)", request.state.who, account.name, account.id)
        await parts.tell()
        return JSONResponse({"ok": True, "done": store.account(account.id) is None})

    async def overview(request: Request):
        status, sessions_now = await asyncio.gather(parts.status(), manage.sessions(request.state.who))
        return JSONResponse({"parts": status, "sessions": sessions_now, "import_problem": parts.import_problem,
                             "waiting": [a.id for a in store.accounts() if a.role == "pending"]})

    @contextlib.asynccontextmanager
    async def lifespan(_):
        async with parts.running():
            yield

    return Starlette(lifespan=lifespan, routes=[
        Route("/health", health),
        Route("/sso/login", sso_start), Route("/sso/callback", sso_callback),
        Route("/api/session", api(session, public=True)),
        Route("/api/session", api(sign_in, public=True), methods=["POST"]),
        Route("/api/session", api(sign_out, public=True), methods=["DELETE"]),
        Route("/api/overview", api(overview)),
        Route("/api/people", api(people)),
        Route("/api/people/{id}", api(set_role, alone=True), methods=["PUT"]),
        Route("/api/people/{id}", api(delete_person, alone=True), methods=["DELETE"]),
        Route("/api/setup", api(redeem, public=True, alone=True), methods=["POST"]),
        *(Route("/api" + path, api(handler, roles=roles or EVERY_ROLE, alone=alone), methods=[method])
          for method, path, handler, roles, alone in manage.routes()),
        *(Route(path, page(file, kind)) for path, file, kind in (
            ("/", "index.html", "text/html"), ("/app.js", "app.js", "text/javascript"), ("/style.css", "style.css", "text/css"),
            ("/favicon.svg", "favicon.svg", "image/svg+xml"), ("/mark.svg", "mark.svg", "image/svg+xml"),
            ("/apple-touch-icon.png", "apple-touch-icon.png", "image/png"))),
    ], middleware=[Middleware(_Guard), Middleware(TrustedHostMiddleware, allowed_hosts=settings.hosts)])
