#!/usr/bin/env python3
"""Shares the chat models in Open WebUI with all logged-in users.

By default Open WebUI (0.14) shows connection models only to administrators; a regular
user sees an empty list until an admin grants access. This script:
  * names `chat/<alias>` models `<alias>` (as in the API) and gives everyone read access,
  * hides the embedding and reranker models (no chat/ prefix) from the chat model list.

On the server, run it inside the chat container (no TLS needed, no password in the shell history):

    read -rsp "Chat admin password: " OPENWEBUI_ADMIN_PASSWORD; export OPENWEBUI_ADMIN_PASSWORD
    docker compose exec -T -e OPENWEBUI_ADMIN_PASSWORD open-webui \
        python3 - --url http://localhost:8080 --email admin@... < scripts/openwebui-models.py

Password: --password, the OPENWEBUI_ADMIN_PASSWORD variable, or a terminal prompt.

On the laptop (3B model) use --small-model: by default Open WebUI 0.14 makes the model search
attached files itself with a tool, which a small model does badly (and it is unstable at temperature > 0).

To restrict access to selected groups use the admin panel: Admin → Models → Access
(https://docs.openwebui.com/features/authentication-access/rbac/groups).
"""
import argparse
import getpass
import json
import os
import urllib.request

DESCRIPTIONS = {
    "qwen-coder": "Code, agents, most tasks – the fastest.",
    "qwen-instruct": "General tasks and reasoning.",
    "qwen-large": "The hardest tasks; slower.",
    "bielik": "Polish-language texts.",
    "slot-a": "A model requested for specific classes.",
    "slot-b": "A model requested for specific classes.",
}


def call(url, path, token=None, body=None, method=None):
    req = urllib.request.Request(url.rstrip("/") + path, method=method or ("POST" if body is not None else "GET"),
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--password", help="admin password (better: the OPENWEBUI_ADMIN_PASSWORD variable; default: prompt)")
    ap.add_argument("--small-model", action="store_true",
                    help="settings for a small model (laptop version): attached files are inserted into the prompt "
                         "(function_calling=legacy) and temperature 0")
    a = ap.parse_args()
    token = call(a.url, "/api/v1/auths/signin", body={"email": a.email, "password": a.password or os.environ.get("OPENWEBUI_ADMIN_PASSWORD") or getpass.getpass()})["token"]

    existing = {m["id"]: m for m in call(a.url, "/api/v1/models/all", token) or []}
    for m in call(a.url, "/api/models", token)["data"]:
        mid = m["id"]
        chat = mid.startswith("chat/")
        alias = mid.removeprefix("chat/")
        params = dict((existing.get(mid) or {}).get("params") or {})
        if a.small_model and chat:
            params.update(function_calling="legacy", temperature=0)
        form = {"id": mid, "name": alias, "meta": {"description": DESCRIPTIONS.get(alias, "")},
                "params": params, "is_active": chat}
        call(a.url, "/api/v1/models/model/update" if mid in existing else "/api/v1/models/create", token, form)
        if chat:
            call(a.url, "/api/v1/models/model/access/update", token,
                 {"id": mid, "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]})
        print(f"{mid:22} {'shared with everyone' if chat else 'hidden (not a chat model)'}")


if __name__ == "__main__":
    main()
