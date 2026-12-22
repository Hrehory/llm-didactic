"""Shared helpers for the laptop version and the tests (standard library only).

  * env_value      – a value from an env file (dev/.env.dev, dev/.env.laptop) without "source",
  * read_accounts / write_accounts – demo chat accounts in dev/.laptop-webui-accounts,
  * OpenWebUI      – a minimal Open WebUI API client (login, JSON calls).

scripts/openwebui-models.py stays self-contained: it is sometimes run inside a container via stdin.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS_FILE = ROOT / "dev" / ".laptop-webui-accounts"


def env_value(path: str | Path, key: str, default: str | None = None) -> str:
    for line in Path(path).read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    if default is None:
        raise KeyError(f"{key} not found in {path}")
    return default


def read_accounts(path: Path = ACCOUNTS_FILE) -> dict[str, tuple[str, str]]:
    """File format: `role: e-mail  password` (two spaces between the e-mail and the password)."""
    out = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        if ":" in line and "  " in line:
            role, rest = line.split(":", 1)
            email, pw = rest.strip().split("  ", 1)
            out[role.strip()] = (email.strip(), pw.strip())
    return out


def write_accounts(accounts: dict[str, tuple[str, str]], path: Path = ACCOUNTS_FILE) -> None:
    path.write_text("".join(f"{role}: {email}  {pw}\n" for role, (email, pw) in accounts.items()))
    path.chmod(0o600)


class OpenWebUI:
    def __init__(self, url: str = "http://localhost:3000", timeout: float = 30):
        self.url = url.rstrip("/")
        self.timeout = timeout

    def call(self, path: str, body=None, token: str | None = None, method: str | None = None):
        req = urllib.request.Request(
            self.url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read() or b"null")

    def signin(self, email: str, password: str) -> str | None:
        """Session token, or None when the credentials are wrong."""
        try:
            return self.call("/api/v1/auths/signin", {"email": email, "password": password})["token"]
        except urllib.error.HTTPError:
            return None

    def wait_ready(self, timeout: float = 600) -> bool:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                urllib.request.urlopen(self.url + "/health", timeout=5)
                return True
            except OSError:
                time.sleep(3)
        return False
