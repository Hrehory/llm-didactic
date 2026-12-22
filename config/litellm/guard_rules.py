"""Gateway guard rules – plain Python, no LiteLLM (tests: tests/test_guard_rules.py).

A client cannot change the terms under which it uses the cluster:
  * the vLLM priority is set only by the gateway (chat 0, API 10 – config.yaml); `priority`
    and `extra_body` from the client are dropped, otherwise a student could jump ahead of the chat;
  * n > 1 is rejected – vLLM 0.11 with --scheduling-policy priority crashes on such a request
    (EngineCore, TypeError in the queue), and n takes n queue slots with a single request;
  * beam search parameters (best_of, use_beam_search…) are dropped;
  * max_tokens / max_completion_tokens above the limit are capped;
  * chat: a requests-per-minute limit PER PERSON, counted by the e-mail Open WebUI forwards –
    the whole chat uses one key, so without this one script could take over the chat.

A new rule = a new function `(data, call_type, limits) -> None` added to RULES.
A rule modifies `data` in place or raises Rejected.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass

USER_HEADER = "x-openwebui-user-email"
DROPPED = ("priority", "extra_body", "best_of", "use_beam_search", "length_penalty", "early_stopping")
GENERATION = frozenset({"completion", "acompletion", "text_completion", "atext_completion",
                        "responses", "aresponses"})
CHAT_PREFIX = "chat/"


class Rejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class Limits:
    max_tokens: int = 16384
    chat_user_rpm: int = 30

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Limits:
        return cls(max_tokens=int(env.get("GUARD_MAX_TOKENS", cls.max_tokens)),
                   chat_user_rpm=int(env.get("CHAT_USER_RPM", cls.chat_user_rpm)))


Rule = Callable[[dict, str, Limits], None]


def drop_client_overrides(data: dict, call_type: str, limits: Limits) -> None:
    for field in DROPPED:
        data.pop(field, None)


def reject_multiple_choices(data: dict, call_type: str, limits: Limits) -> None:
    if call_type in GENERATION and data.get("n") not in (None, 1):
        raise Rejected(400, "The parameter n > 1 is not supported. Send several separate requests.")


def cap_max_tokens(data: dict, call_type: str, limits: Limits) -> None:
    if call_type not in GENERATION:
        return
    for field in ("max_tokens", "max_completion_tokens"):
        value = data.get(field)
        if isinstance(value, int) and not isinstance(value, bool) and value > limits.max_tokens:
            data[field] = limits.max_tokens


RULES: tuple[Rule, ...] = (drop_client_overrides, reject_multiple_choices, cap_max_tokens)


def apply_rules(data: dict, call_type: str, limits: Limits, rules: tuple[Rule, ...] = RULES) -> dict:
    for rule in rules:
        rule(data, call_type, limits)
    return data


# --- per-person chat limit (the adapter keeps the counter, e.g. in Redis) ----------------------
def chat_user(data: dict, call_type: str) -> str | None:
    """E-mail of the chat user whose request counts towards the limit; None – the request is not limited."""
    if call_type not in GENERATION or not str(data.get("model", "")).startswith(CHAT_PREFIX):
        return None
    headers = (data.get("proxy_server_request") or {}).get("headers") or {}
    email = next((v for k, v in headers.items() if k.lower() == USER_HEADER), None) or data.get("user")
    return str(email or "").strip().lower() or None


def chat_bucket(email: str, now: float) -> str:
    return f"guard:chat-rpm:{email}:{int(now // 60)}"


def check_chat_count(count: int, limits: Limits) -> None:
    if count > limits.chat_user_rpm:
        raise Rejected(429, f"Chat limit: {limits.chat_user_rpm} requests per minute per person. Try again shortly.")
