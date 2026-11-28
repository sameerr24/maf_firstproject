"""Optional Redis cache of whole recommendation results, one entry set per customer.

The recommendation API reads and fills it; the Flask apps (website, Telegram bot) clear a
customer's entries when they subscribe or cancel, because live subscriptions are left out of
the recommendations. Off unless REDIS_URL is set.

    REDIS_URL               e.g. redis://127.0.0.1:6379/0 (unset: no caching)
    REC_CACHE_TTL_SECONDS   how long a result is kept (default 300)

Keys:
    recs:v1:gen:<customer_id>         a counter, bumped to invalidate
    recs:v1:<customer_id>:<gen>       a hash: "<limit>:<as_of>" -> response JSON (expires)

Bumping the counter instead of deleting means a request that started before a subscribe
can't put an outdated result back: it writes under the old counter, which is never read.

Redis is never required: if it is down or slow (200 ms timeouts), every call behaves like a
miss, so requests fall back to the database. Warnings are logged at most once a minute.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

log = logging.getLogger(__name__)

PREFIX = "recs:v1"
DEFAULT_TTL_SECONDS = 300
TIMEOUT_SECONDS = 0.2
_WARN_EVERY_SECONDS = 60


class RecommendationCache:
    def __init__(self, client: Any, ttl_seconds: int = DEFAULT_TTL_SECONDS):
        self.client = client
        self.ttl_seconds = ttl_seconds
        self._last_warning = 0.0

    @classmethod
    def from_env(cls) -> RecommendationCache | None:
        """None when REDIS_URL is unset (caching off). Doesn't connect until first use."""
        url = (os.getenv("REDIS_URL") or "").strip()
        if not url:
            return None
        import redis  # only needed when caching is on

        ttl = int((os.getenv("REC_CACHE_TTL_SECONDS") or "").strip() or DEFAULT_TTL_SECONDS)
        client = redis.Redis.from_url(url, socket_connect_timeout=TIMEOUT_SECONDS,
                                      socket_timeout=TIMEOUT_SECONDS, decode_responses=True)
        return cls(client, ttl)

    @staticmethod
    def _gen_key(customer_id: str) -> str:
        return f"{PREFIX}:gen:{customer_id}"

    @staticmethod
    def _entries_key(customer_id: str, gen: str) -> str:
        return f"{PREFIX}:{customer_id}:{gen}"

    def get(self, customer_id: str, variant: str) -> tuple[str | None, str | None]:
        """(generation, cached JSON or None). Generation is None when Redis is unavailable;
        pass it back to put()."""
        try:
            gen = self.client.get(self._gen_key(customer_id)) or "0"
            return gen, self.client.hget(self._entries_key(customer_id, gen), variant)
        except Exception as e:
            self._warn("read", e)
            return None, None

    def put(self, customer_id: str, gen: str | None, variant: str, payload: str) -> None:
        if gen is None:
            return
        key = self._entries_key(customer_id, gen)
        try:
            pipe = self.client.pipeline()
            pipe.hset(key, variant, payload)
            pipe.expire(key, self.ttl_seconds)
            pipe.execute()
        except Exception as e:
            self._warn("write", e)

    def invalidate(self, customer_id: str) -> None:
        try:
            self.client.incr(self._gen_key(customer_id))
        except Exception as e:
            self._warn("invalidate", e)

    def _warn(self, action: str, error: Exception) -> None:
        now = time.monotonic()
        if now - self._last_warning >= _WARN_EVERY_SECONDS:
            self._last_warning = now
            log.warning("Recommendation cache %s failed (%s: %s); using the database",
                        action, type(error).__name__, error)
