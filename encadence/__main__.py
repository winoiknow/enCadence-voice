"""python -m encadence serve | set-admin-password"""

import argparse
import getpass
import logging
import os
import sys

import uvicorn

from . import config
from .parts import Parts
from .store import Store
from .web import build

MIN_PASSWORD = 12


def main():
    parser = argparse.ArgumentParser(prog="encadence")
    parser.add_argument("command", choices=["serve", "set-admin-password"], nargs="?", default="serve")
    command = parser.parse_args().command
    os.umask(0o077)  # the database holds names, email addresses and a password hash
    settings = config.from_env()
    store = Store(settings.db_path, [p.id for p in settings.parts])
    if command == "set-admin-password":
        password = getpass.getpass("New admin password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
        if len(password) < MIN_PASSWORD:
            raise SystemExit(f"Use at least {MIN_PASSWORD} characters.")
        if sys.stdin.isatty() and getpass.getpass("Again: ") != password:
            raise SystemExit("Those weren't the same.")
        store.set_admin_password(password)
        print("Saved. Anyone signed in with the old password is signed out.")
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(build(settings, store, Parts(settings, store)), host=settings.listen_host, port=settings.port,
                proxy_headers=bool(settings.trusted_proxies), forwarded_allow_ips=settings.trusted_proxies or None,
                access_log=False, server_header=False)


if __name__ == "__main__":
    main()
