"""
缓存 + 限流,共用一个极小接口:get / set / incr / decr。

    配了 CACHE_REDIS_URL → Redis(多进程共享,生产用)
    没配                 → 进程内存(单进程够用,重启即清空)

两个用途:
    1. 检索结果缓存(retrieval.py)
    2. 问答限流:每用户每分钟次数 + 同时在答的并发数(chat.py)
"""
import logging
import threading
import time

from errors import AppError
from settings import settings

log = logging.getLogger(__name__)


class MemoryCache:
    def __init__(self):
        self._data: dict[str, tuple[str, float]] = {}  # key -> (value, 过期时间)
        self._lock = threading.Lock()

    def _live(self, key: str) -> str | None:
        item = self._data.get(key)
        if not item:
            return None
        if item[1] and item[1] < time.time():
            del self._data[key]
            return None
        return item[0]

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._live(key)

    def set(self, key: str, value: str, ttl: int) -> None:
        with self._lock:
            self._data[key] = (value, time.time() + ttl)

    def incr(self, key: str, ttl: int) -> int:
        """+1,第一次创建时设置过期时间。"""
        with self._lock:
            cur = self._live(key)
            if cur is None:
                self._data[key] = ("1", time.time() + ttl)
                return 1
            n = int(cur) + 1
            self._data[key] = (str(n), self._data[key][1])
            return n

    def decr(self, key: str) -> None:
        with self._lock:
            cur = self._live(key)
            if cur is not None:
                self._data[key] = (str(max(int(cur) - 1, 0)), self._data[key][1])


class RedisCache:
    def __init__(self, url: str):
        import redis

        self.r = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    def get(self, key: str) -> str | None:
        v = self.r.get(key)
        return v.decode() if v is not None else None

    def set(self, key: str, value: str, ttl: int) -> None:
        self.r.set(key, value, ex=ttl)

    def incr(self, key: str, ttl: int) -> int:
        n = int(self.r.incr(key))
        if n == 1:
            self.r.expire(key, ttl)
        return n

    def decr(self, key: str) -> None:
        self.r.decr(key)


def _make_cache():
    if settings.CACHE_REDIS_URL:
        try:
            c = RedisCache(settings.CACHE_REDIS_URL)
            c.r.ping()
            return c
        except Exception as e:
            log.warning("Redis 不可用,降级为内存缓存: %s", e)
    return MemoryCache()


cache = _make_cache()


# ── 限流 ──
def acquire_chat_slot(user_id: str) -> None:
    """问答前调用:超过每分钟次数或并发数就抛 429。成功后必须在结束时调 release_chat_slot。"""
    if not settings.RATE_LIMIT_ENABLED:
        return
    minute = time.strftime("%Y%m%d%H%M")
    if cache.incr(f"rl:{user_id}:{minute}", 70) > settings.RATE_LIMIT_PER_MINUTE:
        raise AppError("RATE_LIMITED", "请求过于频繁,请稍后再试", 429)
    # 并发计数带 10 分钟过期:即使异常没释放,也不会永久占坑
    if cache.incr(f"conc:{user_id}", 600) > settings.RATE_LIMIT_CONCURRENT:
        cache.decr(f"conc:{user_id}")
        raise AppError("CONCURRENT_LIMITED", "同时进行的问答过多,请稍后再试", 429)


def release_chat_slot(user_id: str) -> None:
    if settings.RATE_LIMIT_ENABLED:
        cache.decr(f"conc:{user_id}")
