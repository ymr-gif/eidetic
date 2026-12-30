"""Ephemeral per-login demo accounts.

Every login as the public `demo` seed account mints a fresh, isolated
`demo_<rand>` account instead of authenticating the shared seed. Two
reviewers a few minutes apart get two independent sandboxes. Idle
ephemerals are purged by `reap_idle_demos` (called from
`services/scheduler_worker.py` on an interval). Spend is bounded both
per-account (`User.cost_limit_usd`, enforced by the existing
`_check_cost_cap`) and globally across the whole `demo_*` pool
(`pool_spend_usd`, enforced here and at login-mint time).

All config is read as `config.X` at call time (never `from config import`)
so `/admin/env/reload` reaches this module live.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from redis.exceptions import RedisError
from sqlalchemy import and_, delete, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

import config
from cache.keys import user_prefix
from core.redis_client import get_redis
from models import Conversation, File, FileChunk, Message, User

logger = logging.getLogger("demo")

DEMO_USERNAME_PREFIX = "demo_"

_POOL_CACHE_KEY = "demo:pool:spend"
_POOL_CACHE_TTL = 30  # seconds
# Spend of accounts that were wiped, so it stays in the pool until it ages out.
# Sorted set: member "<user id>:<usd>", score = time of that account's last answer.
_POOL_WIPED_KEY = "demo:pool:wiped"


def is_ephemeral_demo(username: str) -> bool:
    """A minted ephemeral demo account — never the seed `demo` login itself."""
    return username.startswith(DEMO_USERNAME_PREFIX)


async def pool_spend_usd(db: AsyncSession) -> float:
    """Total assistant-message spend across all `demo_*` accounts in the
    rolling global window (`DEMO_GLOBAL_WINDOW_HOURS`). Redis-cached (TTL
    ~30s) when USE_REDIS; falls back to a live query otherwise or on a
    Redis miss/error.
    """
    if config.USE_REDIS:
        try:
            cached = await get_redis().get(_POOL_CACHE_KEY)
            if cached is not None:
                return float(cached)
        except (RedisError, ValueError):
            pass

    cutoff = datetime.now(timezone.utc) - timedelta(hours=config.DEMO_GLOBAL_WINDOW_HOURS)
    q = (
        select(func.coalesce(func.sum(Message.cost_usd), 0.0))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(User, User.id == Conversation.user_id)
        .where(
            User.username.like(r"demo\_%", escape="\\"),
            Message.role == "assistant",
            Message.created_at >= cutoff,
        )
    )
    total = float((await db.execute(q)).scalar_one() or 0.0)

    if config.USE_REDIS:
        try:
            wiped = await get_redis().zrangebyscore(_POOL_WIPED_KEY, cutoff.timestamp(), "+inf")
            total += sum(float(member.rsplit(":", 1)[1]) for member in wiped)
            await get_redis().set(_POOL_CACHE_KEY, str(total), ex=_POOL_CACHE_TTL)
        except RedisError:
            pass

    return total


async def count_live_demo_accounts(db: AsyncSession) -> int:
    """Row-count guard, disabled by default (`DEMO_MAX_LIVE_ACCOUNTS=0`)."""
    q = select(func.count()).select_from(User).where(User.username.like(r"demo\_%", escape="\\"))
    return int((await db.execute(q)).scalar_one() or 0)


async def mint_ephemeral_demo(db: AsyncSession) -> User:
    """Create a fresh isolated `demo_<rand>` account. The password hash is
    random and discarded immediately — this account is never a direct
    login target, only reachable via the seed-login mint path.

    `hash_password` is imported here, not at module level: `auth/__init__.py`
    imports `auth.router`, which imports this module — a top-level
    `from auth.security import hash_password` here closes that into a real
    circular import whenever something reaches `services.demo` before `auth`
    has started loading (e.g. `api/chat/helpers.py`, imported earlier than
    `auth` in `main.py`). Deferring to call time sidesteps it entirely.
    """
    from auth.security import hash_password

    username = f"{DEMO_USERNAME_PREFIX}{secrets.token_hex(6)}"
    user = User(
        username=username,
        hashed_password=hash_password(secrets.token_urlsafe(32)),
        role="user",
        is_active=True,
        cost_limit_usd=config.DEMO_PER_ACCOUNT_CAP_USD,
        cost_window_days=config.DEMO_PER_ACCOUNT_WINDOW_DAYS,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def _window_spend(db: AsyncSession, user_id: int) -> tuple[float, datetime | None]:
    """What one account spent inside the pool window, and when it last did."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=config.DEMO_GLOBAL_WINDOW_HOURS)
    q = (
        select(func.coalesce(func.sum(Message.cost_usd), 0.0), func.max(Message.created_at))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.user_id == user_id,
            Message.role == "assistant",
            Message.created_at >= cutoff,
        )
    )
    spent, last_at = (await db.execute(q)).one()
    return float(spent or 0.0), last_at


async def _keep_spend_in_pool(user_id: int, spent: float, last_at: datetime | None) -> None:
    if not config.USE_REDIS or not spent or last_at is None:
        return
    try:
        redis = get_redis()
        window = int(config.DEMO_GLOBAL_WINDOW_HOURS * 3600)
        await redis.zadd(_POOL_WIPED_KEY, {f"{user_id}:{spent:.6f}": last_at.timestamp()})
        await redis.zremrangebyscore(
            _POOL_WIPED_KEY, "-inf", datetime.now(timezone.utc).timestamp() - window
        )
        await redis.expire(_POOL_WIPED_KEY, window)
    except RedisError:
        logger.warning("[demo] pool spend of a wiped account not kept user_id=%s", user_id)


async def _forget_in_redis(user_id: int, username: str, conv_ids: list, file_ids: list) -> None:
    """Remove what Redis still holds for one account. These keys also expire
    by themselves; a wipe shouldn't have to wait for that."""
    if not config.USE_REDIS:
        return
    keys = [f"pref_extract:running:{user_id}", f"compact:running:{user_id}"]
    for conv_id in conv_ids:
        keys += [f"{name}:{conv_id}" for name in
                 ("drive_listing", "drive_latched", "calendar_latched", "gmail_latched")]
    keys += [f"proc_progress:{file_id}" for file_id in file_ids]
    try:
        redis = get_redis()
        for pattern in (
            f"{user_prefix(user_id)}*",
            f"notif:rl:{user_id}:*",
            f"rate:*:user:{username}",
        ):
            async for key in redis.scan_iter(match=pattern, count=500):
                keys.append(key)
        await redis.delete(*keys)
    except RedisError:
        logger.warning("[demo] redis purge failed user_id=%s", user_id)


async def _purge_demo_user(db: AsyncSession, user_id: int) -> None:
    """Delete one demo account and its non-cascading externals.

    `users.id` child FKs are `ondelete="CASCADE"` for every table EXCEPT
    `files.user_id` (no ondelete action) — its child `file_chunks.file_id`
    also has none, so both must be deleted explicitly before the User row,
    same as the existing manual-delete path in `api/files/router.py`.
    Neo4j entities, file blobs and Redis keys live outside Postgres, so they are cleaned
    here too.
    """
    user = await db.get(User, user_id)
    username = user.username if user else ""
    conv_ids = (
        await db.execute(select(Conversation.id).where(Conversation.user_id == user_id))
    ).scalars().all()
    spent, last_at = await _window_spend(db, user_id)

    try:
        from core.neo4j_client import get_driver
        driver = get_driver()
        if driver:
            async with driver.session() as session:
                await session.run(
                    "MATCH (e:Entity {user_id: $uid}) DETACH DELETE e",
                    uid=user_id,
                )
            from llm.graph_memory import _cache_del_user
            await _cache_del_user(user_id)
    except Exception:
        logger.exception("[demo] graph purge failed user_id=%s", user_id)

    files = (await db.execute(select(File).where(File.user_id == user_id))).scalars().all()
    for f in files:
        await db.execute(delete(FileChunk).where(FileChunk.file_id == f.id))
        try:
            Path(f.storage_path).unlink(missing_ok=True)
        except Exception:
            pass
    if files:
        await db.execute(delete(File).where(File.user_id == user_id))

    file_ids = [f.id for f in files]
    if user:
        await db.delete(user)
    await db.commit()

    await _keep_spend_in_pool(user_id, spent, last_at)
    await _forget_in_redis(user_id, username, conv_ids, file_ids)


async def reap_idle_demos(db: AsyncSession) -> int:
    """Purge `demo_*` accounts idle past `DEMO_IDLE_TTL_HOURS`.

    Idle = no message in any of their conversations more recent than the
    cutoff, falling back to `User.created_at` for an account that never
    sent one. Returns the count purged.

    A scheduled prompt's own runs don't count, or an account with one would
    never be idle.
    """
    from api.chat.usage_ledger import LEDGER_TITLE, SCHEDULED_ENDPOINT  # circular at import time

    cutoff = datetime.now(timezone.utc) - timedelta(hours=config.DEMO_IDLE_TTL_HOURS)

    last_activity = (
        select(
            Conversation.user_id.label("user_id"),
            func.max(Message.created_at).label("last_msg_at"),
        )
        .join(Message, Message.conversation_id == Conversation.id)
        .where(not_(and_(
            Conversation.title == LEDGER_TITLE,
            Message.content.startswith(f"[{SCHEDULED_ENDPOINT}]"),
        )))
        .group_by(Conversation.user_id)
        .subquery()
    )
    q = (
        select(User, last_activity.c.last_msg_at)
        .outerjoin(last_activity, last_activity.c.user_id == User.id)
        .where(User.username.like(r"demo\_%", escape="\\"))
    )
    rows = (await db.execute(q)).all()

    # Ids first: a rollback below expires the loaded rows.
    idle = []
    for user, last_msg_at in rows:
        last_active = last_msg_at or user.created_at
        if last_active is not None and last_active < cutoff:
            idle.append(user.id)

    reaped = 0
    for user_id in idle:
        try:
            await _purge_demo_user(db, user_id)
            reaped += 1
        except Exception:
            # One account that can't be wiped must not keep the others alive.
            logger.exception("[demo] wipe failed user_id=%s", user_id)
            await db.rollback()

    return reaped
