import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import MODELS
from core.db import AsyncSessionLocal
from models import Conversation, Message, UserMemory
from llm.nim import call
from llm.model_extras import apply_request_extras
from core.locks import user_write_lock
from .prompts import _MEMORY_SYSTEM
from .sheet import apply_changes, new_version, numbered, own_words, split_approved

logger = logging.getLogger("summarizer")

_MODEL        = MODELS["llama"]
_MAX_MESSAGES = 40
_MESSAGES_PER_CALL = 5


async def get_memory(db: AsyncSession, user_id: int) -> str:
    row = await db.get(UserMemory, user_id)
    return row.content if row and row.content else ""


async def update_memory(user_id: int, after_replies: int = 10) -> None:
    """Learn from the person's new messages, once there were enough replies in all their
    chats together since the last time."""
    async with AsyncSessionLocal() as db:
        try:
            async with user_write_lock(db, user_id):
                await _update_memory(db, user_id, after_replies)
        except Exception:
            logger.exception("[summarizer] update_memory failed user_id=%s", user_id)


async def _update_memory(db: AsyncSession, user_id: int, after_replies: int) -> None:
    row     = await db.get(UserMemory, user_id)
    last_at = row.last_summarized_at if row else None

    new = [Conversation.user_id == user_id, Conversation.is_archived == False]
    if last_at:
        new.append(Message.created_at > last_at)

    replies = await db.scalar(
        select(func.count()).select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(*new, Message.role == "assistant")
    )
    if (replies or 0) < after_replies:
        return

    result = await db.execute(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(*new)
        .order_by(Message.created_at.desc(), Message.role)  # a question and its answer share one time
        .limit(_MAX_MESSAGES)
    )
    messages = result.scalars().all()[::-1]
    read_to  = messages[-1].created_at
    said     = [text for m in messages if m.role == "user" and (text := own_words(m.content))]
    replies  = await _ask(user_id, row.content if row else "", said)
    if replies is None:
        return

    # The person may have changed the sheet while the model was thinking.
    row = await db.get(UserMemory, user_id, with_for_update=True, populate_existing=True)
    if not row:
        row = UserMemory(user_id=user_id, content="", version=0, updated_at=datetime.now(timezone.utc))
        db.add(row)
    before  = row.content or ""
    updated = before
    for part, reply, seen in replies:
        if numbered(updated) != seen:  # numbers no longer fit: take only the new facts
            reply = "\n".join(l for l in reply.split("\n") if "REMOVE" not in l)
        updated = apply_changes(updated, reply, part)
    if updated.split() != before.split():
        if row.version:
            new_version(db, row, updated)
        else:
            row.content, row.version = updated, 1
    row.last_summarized_at = read_to
    await db.commit()
    logger.info("[summarizer] memory read user_id=%s messages=%d changed=%s",
                user_id, len(messages), row.content != before)


async def _ask(user_id: int, content: str, said: list[str]) -> list[tuple] | None:
    """What a model would change, a few messages at a time: it misses facts in longer lists."""
    replies = []
    for i in range(0, len(said), _MESSAGES_PER_CALL):
        part, seen = said[i:i + _MESSAGES_PER_CALL], numbered(content)
        facts    = "\n".join(f"{n}. {header} {fact}" for n, (header, fact) in enumerate(seen, 1))
        approved = "\n".join(split_approved(content)[1])
        result = await call(
            model      = _MODEL,
            messages   = [
                {"role": "system", "content": _MEMORY_SYSTEM},
                {"role": "user",   "content": (
                    f"Facts in the sheet:\n{facts or '(none)'}\n\n"
                    f"Approved facts (fixed):\n{approved or '(none)'}\n\n"
                    "Newest messages:\n" + "\n".join(f"M{n}: {m}" for n, m in enumerate(part, 1))
                )},
            ],
            request_id = f"mem-{user_id}",
            model_params = apply_request_extras(_MODEL, None),
        )
        if not result.get("ok"):
            logger.warning("[summarizer] nim failed user_id=%s err=%s", user_id, result.get("error"))
            return None
        reply = result.get("content") or ""
        replies.append((part, reply, seen))
        content = apply_changes(content, reply, part)
    return replies
