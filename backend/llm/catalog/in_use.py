"""Which models people depend on right now. The small check looks at these between two full checks."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

import config
from llm.catalog.cache import ONLINE_DAYS
from llm.catalog.store import list_rows
from models import Conversation, Message, ScheduledPrompt

_USED_WITHIN = timedelta(days=7)


async def models_in_use(db) -> set[str]:
    """The roles, the picture model, and what chats and automations chose or used lately. Hidden ones not."""
    from llm.catalog.promotion import effective_role_model
    since = datetime.now(timezone.utc) - _USED_WITHIN
    fixed = {*config.MODELS.values(), *(effective_role_model(r) for r in config.MODELS), config.MODEL_VISION}
    chosen: set[str | None] = set()
    for query in (
        select(Conversation.locked_model).where(Conversation.updated_at >= since),
        select(ScheduledPrompt.model_override).where(ScheduledPrompt.is_active),
        select(Message.model).where(Message.created_at >= since),
    ):
        chosen.update((await db.execute(query.distinct())).scalars())
    shown = {r.id for r in await list_rows(db) if r.enabled and r.status != "delisted"}
    return fixed | (chosen & shown)


def worth_another_look(rows) -> set[str]:
    """Answered lately, then failed in a way that often passes. Looked at again before the next full check."""
    since = datetime.now(timezone.utc) - timedelta(days=ONLINE_DAYS)
    return {r.id for r in rows if r.enabled and r.status in ("timeout", "error") and r.last_live_at and r.last_live_at > since}
