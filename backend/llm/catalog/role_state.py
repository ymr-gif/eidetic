"""In-process copy of the role overrides, so a chat request reads them without I/O.

Shared through a Redis version number, with the database as fallback."""
import json
import logging
import time
import uuid

import config

logger = logging.getLogger("catalog.role_state")

_REDIS_VER_KEY     = "roles:ver"
_REDIS_ENTRIES_KEY = "roles:entries"
_REFRESH_GUARD_SECONDS = 15

_snapshot: dict[str, dict] = {}       # role -> {model_id, pinned, promoted_at, reason, base_model_id}
_snapshot_ver: str | None = None
_last_checked_at: float = 0.0


def row_to_entry(row) -> dict:
    return {
        "role":          row.role,
        "model_id":      row.model_id,
        "pinned":        bool(row.pinned),
        "promoted_at":   row.promoted_at.isoformat() if row.promoted_at else None,
        "reason":        row.reason,
        "base_model_id": row.base_model_id,
    }


def _replace_snapshot(entries: dict[str, dict]) -> None:
    global _snapshot
    _snapshot = dict(entries)


def _set_snapshot_ver(ver: str | None) -> None:
    global _snapshot_ver
    _snapshot_ver = ver


async def _reload_from_db() -> None:
    from core.db import AsyncSessionLocal
    from llm.catalog.role_store import list_role_overrides

    async with AsyncSessionLocal() as db:
        rows = await list_role_overrides(db)
    _replace_snapshot({r.role: row_to_entry(r) for r in rows})


async def ensure_fresh() -> None:
    """Reload if the copy may be old, at most every 15 s. Never raises."""
    global _last_checked_at
    if config.LLM_BACKEND == "homeserver":
        return

    now = time.monotonic()
    if now - _last_checked_at < _REFRESH_GUARD_SECONDS:
        return
    _last_checked_at = now

    if not config.USE_REDIS:
        try:
            await _reload_from_db()
        except Exception:
            logger.warning("[role_state] DB reload failed — serving stale snapshot", exc_info=True)
        return

    try:
        from core.redis_client import get_redis
        redis = get_redis()
        ver = await redis.get(_REDIS_VER_KEY)
        if ver is not None and ver == _snapshot_ver:
            return
        if ver is None:
            await _reload_from_db()
            return
        raw = await redis.hgetall(_REDIS_ENTRIES_KEY)
        _replace_snapshot({k: json.loads(v) for k, v in raw.items()} if raw else {})
        _set_snapshot_ver(ver)
    except Exception:
        logger.warning("[role_state] Redis refresh failed — falling back to DB", exc_info=True)
        try:
            await _reload_from_db()
        except Exception:
            logger.warning("[role_state] DB fallback also failed — serving stale snapshot", exc_info=True)


async def publish(entries: dict[str, dict] | None = None) -> None:
    """Share the overrides after a commit. Without `entries`, reads them from the database."""
    if entries is None:
        try:
            await _reload_from_db()
        except Exception:
            logger.warning("[role_state] publish: DB reload failed", exc_info=True)
            return
        entries = dict(_snapshot)
    else:
        _replace_snapshot(entries)

    if not config.USE_REDIS:
        return
    try:
        from core.redis_client import get_redis
        redis = get_redis()
        ver = uuid.uuid4().hex
        if entries:
            await redis.hset(_REDIS_ENTRIES_KEY, mapping={k: json.dumps(v) for k, v in entries.items()})
            existing_fields = await redis.hkeys(_REDIS_ENTRIES_KEY)
            stale = [f for f in existing_fields if f not in entries]
            if stale:
                await redis.hdel(_REDIS_ENTRIES_KEY, *stale)
        else:
            await redis.delete(_REDIS_ENTRIES_KEY)
        await redis.set(_REDIS_VER_KEY, ver)
        _set_snapshot_ver(ver)
    except Exception:
        logger.warning("[role_state] publish to Redis failed — other workers stay stale until their DB fallback", exc_info=True)


# ── synchronous readers (hot path — no I/O) ──────────────────────────────────

def get(role: str) -> dict | None:
    return _snapshot.get(role)


def all_overrides() -> dict[str, dict]:
    return dict(_snapshot)


def _reset_for_tests() -> None:
    global _snapshot, _snapshot_ver, _last_checked_at
    _snapshot = {}
    _snapshot_ver = None
    _last_checked_at = 0.0
