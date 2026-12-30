"""Sliding-window counters in Redis, with an in-process copy that keeps limits on during an outage.
No auth or config imports: the request limiter and the auth package both use this."""
import logging
import time
import uuid
from collections import OrderedDict, deque

from redis.exceptions import RedisError

from core.redis_client import get_redis

logger = logging.getLogger("rate_limiter")

# Oldest keys are dropped past this, so an outage can't grow memory without end.
_LOCAL_MAX_KEYS = 10_000
_local: OrderedDict[str, deque] = OrderedDict()


def _local_window(key: str, window: int, now: float) -> deque:
    hits = _local.get(key)
    if hits is None:
        hits = _local[key] = deque()
        while len(_local) > _LOCAL_MAX_KEYS:
            _local.popitem(last=False)
    _local.move_to_end(key)
    while hits and hits[0] <= now - window:
        hits.popleft()
    return hits


def _local_hit(key: str, limit: int, window: int, now: float) -> int:
    hits = _local_window(key, window, now)
    hits.append(now)
    # Only "over the limit or not" matters, so never keep more than that needs.
    while len(hits) > limit + 1:
        hits.popleft()
    return len(hits)


async def hit(key: str, limit: int, window: int) -> int:
    """Count one event under `key`; return how many fall inside the window."""
    now = time.time()
    try:
        async with get_redis().pipeline(transaction=True) as pipe:
            pipe.zremrangebyscore(key, 0, now - window)
            pipe.zadd(key, {f"{now}:{uuid.uuid4().hex[:8]}": now})
            pipe.zcard(key)
            pipe.expire(key, window)
            return (await pipe.execute())[2]
    except (RedisError, RuntimeError, OSError) as e:
        logger.warning("[rate_limiter] Redis unavailable, counting in process key=%s err=%s", key, e)
        return _local_hit(key, limit, window, now)


async def undo(key: str) -> None:
    """Take the newest event back, for one that turned out not to count."""
    if _local.get(key):
        _local[key].pop()
    try:
        await get_redis().zpopmax(key)
    except (RedisError, RuntimeError, OSError):
        pass


async def clear(key: str) -> None:
    _local.pop(key, None)
    try:
        await get_redis().delete(key)
    except (RedisError, RuntimeError, OSError):
        pass
