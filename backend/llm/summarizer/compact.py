import logging

from sqlalchemy.ext.asyncio import AsyncSession

from config import MODELS
from core.db import AsyncSessionLocal
from models import UserMemory
from llm.nim import call
from llm.model_extras import apply_request_extras
from core.locks import user_write_lock
from .prompts import _COMPACT_SYSTEM, _NO_UPDATE
from .salience import decay_fact_saliences, decay_salience
from .conflicts import record_conflicts
from .sheet import join_approved, model_sheet, new_version, split_approved

logger = logging.getLogger("summarizer")

_MODEL = MODELS["llama"]


async def compact_memory(user_id: int) -> None:
    lock_key = f"compact:running:{user_id}"
    _locked = False
    try:
        from config import USE_REDIS
        if USE_REDIS:
            from core.redis_client import get_redis
            await get_redis().set(lock_key, "1", ex=300)
            _locked = True
    except Exception:
        pass

    try:
        async with AsyncSessionLocal() as db:
            try:
                async with user_write_lock(db, user_id):
                    changed = await _compact_memory(db, user_id)
                if changed:
                    await record_conflicts(db, user_id)
            except Exception:
                logger.exception("[summarizer] compact_memory failed user_id=%s", user_id)
    finally:
        if _locked:
            try:
                from core.redis_client import get_redis
                await get_redis().delete(lock_key)
            except Exception:
                pass


async def _compact_memory(db: AsyncSession, user_id: int) -> bool:
    """True when the sheet has a new, shorter version."""
    row = await db.get(UserMemory, user_id)
    if not row or not row.content:
        return False

    before, version   = row.content, row.version
    current, approved = split_approved(before)
    if len(current.split()) < 100:
        logger.info("[summarizer] compact skip user_id=%s too small (%d words)", user_id, len(current.split()))
        return False

    row.salience = decay_salience(row.salience)
    row.fact_saliences = decay_fact_saliences(row.fact_saliences or {})

    if row.salience < 0.3:
        new_version(db, row, join_approved("", approved), "")
        row.salience        = 0.0
        row.confidence      = 0.0
        row.fact_saliences  = {}
        await db.commit()
        logger.info("[summarizer] compact cleared user_id=%s (salience below 0.3)", user_id)
        return False

    prompt = f"""\
Current memory sheet:
{current}

Compact this sheet. Remove stale, duplicate, and low-value information.
Keep high-salience facts only. Output the full compacted sheet or {_NO_UPDATE}.\
"""

    result = await call(
        model      = _MODEL,
        messages   = [
            {"role": "system", "content": _COMPACT_SYSTEM},
            {"role": "user",   "content": prompt},
        ],
        request_id = f"compact-{user_id}",
        model_params = apply_request_extras(_MODEL, None),
    )

    if not result.get("ok"):
        logger.warning("[summarizer] compact nim failed user_id=%s", user_id)
        return False

    updated = model_sheet(result.get("content"))
    if not updated:
        logger.info("[summarizer] compact noop user_id=%s", user_id)
        return False

    # The person may have changed the sheet while the model was thinking.
    row = await db.get(UserMemory, user_id, with_for_update=True, populate_existing=True)
    if not row or row.version != version:
        await db.rollback()
        logger.info("[summarizer] compact dropped, sheet changed user_id=%s", user_id)
        return False
    new_version(db, row, join_approved(updated, approved))
    row.salience      = min(row.salience + 0.1, 2.0)
    row.confidence    = min(row.confidence + 0.05, 1.0)

    await db.commit()
    logger.info("[summarizer] compact done user_id=%s words=%d->%d salience=%.4f", user_id, len(current.split()), len(updated.split()), row.salience)
    return True
