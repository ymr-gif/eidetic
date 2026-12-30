"""Tell the admins, once, that something people use has stopped answering."""
import logging

from sqlalchemy import select

import config
from llm.catalog.labels import derive_label

logger = logging.getLogger("catalog.stopped")

_TOLD_KEY = "catalog:stopped:told"
_SEARCH   = "(search)"


async def search_model_answers() -> bool:
    from llm.embeddings import embed
    return await embed("check", input_type="query") is not None


async def tell_admins(stopped: set[str], answering: set[str], *, search_ok: bool | None = None) -> None:
    """Each one once, and again only after it has answered in between. Never raises."""
    stopped, answering = set(stopped), set(answering)
    if search_ok is not None:
        (answering if search_ok else stopped).add(_SEARCH)
    if not config.USE_REDIS:
        if stopped:
            logger.warning("[catalog.stopped] not answering: %s", sorted(stopped))
        return
    try:
        from core.redis_client import get_redis
        redis = get_redis()
        if answering:
            await redis.srem(_TOLD_KEY, *answering)
        new = [m for m in sorted(stopped) if await redis.sadd(_TOLD_KEY, m)]
        if not new:
            return
        logger.warning("[catalog.stopped] stopped answering: %s", new)
        lines = [f"{derive_label(m)} has stopped answering. Other models answer in its place." for m in new if m != _SEARCH]
        if _SEARCH in new:
            lines.append("The search model has stopped answering. Files and memory can't be searched.")

        from core.db import AsyncSessionLocal
        from models import User
        from services.notification import notify
        async with AsyncSessionLocal() as db:
            admins = (await db.execute(select(User.id).where(User.role == "admin", User.is_active))).scalars().all()
        for admin in admins:
            await notify(admin, "model_stopped", "A model stopped answering", " ".join(lines))
    except Exception:
        logger.warning("[catalog.stopped] could not tell the admins", exc_info=True)
