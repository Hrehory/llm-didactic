"""Gateway guard: a LiteLLM plugin (callbacks: guard.guard) – an adapter for the rules in guard_rules.py.

Only what depends on LiteLLM and Redis lives here: the pre-call hook, turning Rejected
into an HTTP response, and the chat counter in Redis (shared by all LiteLLM workers).
When Redis is down the chat limit is skipped (requests pass) and the other rules still apply.
"""
import logging
import os
import sys
import time

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # guard_rules.py sits next to this file
import guard_rules as rules

log = logging.getLogger("guard")
BUCKET_TTL_S = 120


class Guard(CustomLogger):
    def __init__(self, limits: rules.Limits | None = None):
        super().__init__()
        self.limits = limits or rules.Limits.from_env()
        self._redis = None

    def _r(self):
        if self._redis is None:
            import redis.asyncio as aioredis
            self._redis = aioredis.Redis(host=os.environ.get("REDIS_HOST", "redis"),
                                         port=int(os.environ.get("REDIS_PORT", "6379")),
                                         socket_timeout=1, socket_connect_timeout=1)
        return self._redis

    async def async_pre_call_hook(self, user_api_key_dict, cache, data: dict, call_type):
        try:
            rules.apply_rules(data, call_type, self.limits)
            email = rules.chat_user(data, call_type)
            if email:
                count = await self._count(rules.chat_bucket(email, time.time()))
                if count is not None:
                    rules.check_chat_count(count, self.limits)
        except rules.Rejected as exc:
            raise HTTPException(status_code=exc.status, detail=exc.detail) from None
        return data

    async def _count(self, bucket: str) -> int | None:
        try:
            r = self._r()
            count = await r.incr(bucket)
            if count == 1:
                await r.expire(bucket, BUCKET_TTL_S)
            return count
        except Exception as exc:   # Redis unavailable – do not block the chat
            log.warning("guard: chat counter unavailable: %s", exc)
            return None


guard = Guard()
