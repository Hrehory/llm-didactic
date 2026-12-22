#!/usr/bin/env python3
"""Laptop version: demo accounts in Open WebUI and model sharing (called by scripts/laptop.sh up).

Creates (only if missing) two accounts with random passwords and saves them in dev/.laptop-webui-accounts
(outside git, chmod 600; format: dev/devkit.py). The first account created in Open WebUI becomes the
administrator; the administrator adds the student. Then runs scripts/openwebui-models.py --small-model.
"""
import os
import secrets
import subprocess
import sys
import urllib.error

from devkit import ACCOUNTS_FILE, ROOT, OpenWebUI, read_accounts, write_accounts

URL = "http://localhost:3000"
ADMIN = ("Administrator", "admin@university.example")
STUDENT = ("Anna Nowak", "anna.nowak@university.example")


def ensure_admin(ui: OpenWebUI, acc: dict) -> str:
    token = ui.signin(*acc["admin"]) if "admin" in acc else None
    if token:
        return token
    pw = secrets.token_urlsafe(12)
    try:
        ui.call("/api/v1/auths/signup", {"name": ADMIN[0], "email": ADMIN[1], "password": pw})
    except urllib.error.HTTPError as e:
        sys.exit(f"Cannot create the chat admin account (HTTP {e.code}). Open WebUI already has another "
                 f"account: delete the data (scripts/laptop.sh down -v) or put its credentials in {ACCOUNTS_FILE}.")
    acc["admin"] = (ADMIN[1], pw)
    print("Created the chat admin account:", ADMIN[1])
    return ui.signin(*acc["admin"])


def ensure_student(ui: OpenWebUI, acc: dict, admin_token: str) -> None:
    if "student" in acc and ui.signin(*acc["student"]):
        return
    pw = secrets.token_urlsafe(12)
    try:
        ui.call("/api/v1/auths/add", {"name": STUDENT[0], "email": STUDENT[1], "password": pw, "role": "user"},
                admin_token)
    except urllib.error.HTTPError as e:
        sys.exit(f"Cannot add the student account (HTTP {e.code}); if it already exists, put its password in "
                 f"{ACCOUNTS_FILE}.")
    acc["student"] = (STUDENT[1], pw)
    print("Created the student account:", STUDENT[1])


def main():
    ui = OpenWebUI(URL)
    if not ui.wait_ready():
        sys.exit(f"Open WebUI is not responding at {URL} (scripts/laptop.sh logs open-webui)")
    acc = read_accounts()
    ensure_student(ui, acc, ensure_admin(ui, acc))
    write_accounts(acc)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "openwebui-models.py"), "--url", URL,
                    "--email", acc["admin"][0], "--small-model"],
                   env=dict(os.environ, OPENWEBUI_ADMIN_PASSWORD=acc["admin"][1]), check=True)
    print(f"Demo chat accounts: {ACCOUNTS_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
