"""Buffer memori cepat: sliding window percakapan, dedupe webhook, rate limit, lock.

RedisStore untuk produksi (multi-proses); InMemoryStore untuk dev/tes (satu proses).
"""

import json
import threading
import time
from collections import defaultdict
from contextlib import contextmanager


class InMemoryStore:
    def __init__(self):
        self._windows: dict[str, list[dict]] = defaultdict(list)
        self._expiring: dict[str, tuple[float, int]] = {}
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._guard = threading.Lock()

    def append(self, conv_id: str, role: str, content: str, limit: int) -> None:
        with self._guard:
            w = self._windows[conv_id]
            w.append({"role": role, "content": content})
            del w[:-limit]

    def window(self, conv_id: str) -> list[dict]:
        with self._guard:
            return list(self._windows.get(conv_id, []))

    def clear(self, conv_id: str) -> None:
        with self._guard:
            self._windows.pop(conv_id, None)

    def seen_before(self, key: str, ttl: int) -> bool:
        return self.incr(f"seen:{key}", ttl) > 1

    def incr(self, key: str, ttl: int) -> int:
        now = time.monotonic()
        with self._guard:
            expires, count = self._expiring.get(key, (0.0, 0))
            if expires <= now:
                expires, count = now + ttl, 0
            self._expiring[key] = (expires, count + 1)
            return count + 1

    @contextmanager
    def lock(self, key: str):
        with self._guard:
            lock = self._locks[key]
        with lock:
            yield


class RedisStore:
    def __init__(self, url: str, client=None):
        import redis

        self.r = client or redis.Redis.from_url(url, decode_responses=True)

    def _key(self, conv_id: str) -> str:
        return f"persona:window:{conv_id}"

    def append(self, conv_id: str, role: str, content: str, limit: int) -> None:
        key = self._key(conv_id)
        pipe = self.r.pipeline()
        pipe.rpush(key, json.dumps({"role": role, "content": content}))
        pipe.ltrim(key, -limit, -1)
        pipe.expire(key, 60 * 60 * 24)
        pipe.execute()

    def window(self, conv_id: str) -> list[dict]:
        return [json.loads(x) for x in self.r.lrange(self._key(conv_id), 0, -1)]

    def clear(self, conv_id: str) -> None:
        self.r.delete(self._key(conv_id))

    def seen_before(self, key: str, ttl: int) -> bool:
        return self.incr(f"seen:{key}", ttl) > 1

    def incr(self, key: str, ttl: int) -> int:
        k = f"persona:counter:{key}"
        pipe = self.r.pipeline()
        pipe.incr(k)
        pipe.expire(k, ttl, nx=True)
        return int(pipe.execute()[0])

    @contextmanager
    def lock(self, key: str):
        with self.r.lock(f"persona:lock:{key}", timeout=120, blocking_timeout=60):
            yield


def make_store(redis_url: str):
    return RedisStore(redis_url) if redis_url else InMemoryStore()
