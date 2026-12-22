from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    litellm_url: str
    master_key: str
    policy_path: str
    backends_path: str
    requests_db: str
    vllm_api_key: str | None
    root_path: str = ""   # prefix under which Caddy serves the portal (production: /portal)

    @classmethod
    def from_env(cls) -> Settings:
        master = os.environ.get("LITELLM_MASTER_KEY", "")
        if not master:
            raise SystemExit("LITELLM_MASTER_KEY is not set")
        return cls(
            litellm_url=os.environ.get("LITELLM_URL", "http://litellm:4000"),
            master_key=master,
            policy_path=os.environ.get("POLICY_PATH", "/config/policy.toml"),
            backends_path=os.environ.get("BACKENDS_PATH", "/config/backends.toml"),
            requests_db=os.environ.get("REQUESTS_DB", "/data/model_requests.sqlite"),
            vllm_api_key=os.environ.get("VLLM_API_KEY") or None,
            root_path=os.environ.get("PORTAL_ROOT_PATH", "").rstrip("/"),
        )
