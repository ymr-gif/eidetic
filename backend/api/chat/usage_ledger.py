"""Spend accounting for the stateless chat endpoints (/chat and /v1/chat/completions).

The cost ledger IS `messages` rows — `_check_cost_cap` (helpers.py) and GET /usage both
aggregate Message.cost_usd through the conversation join. The stateless endpoints persist no
conversation, so their spend was invisible to the rolling window.
Rather than a new table + migration, each user's stateless spend is
recorded as assistant-role Message rows in ONE hidden, archived "[API usage]" conversation:
both aggregators then include it automatically.

Never raises to the caller — a ledger failure must not break the chat reply.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select

from llm.catalog.pricing import get_pricing
from models import Conversation, Message

logger = logging.getLogger("usage_ledger")

LEDGER_TITLE = "[API usage] stateless endpoints"

# Runs by itself (scheduled prompts, insights): its rows count as spending, not as the person being there.
SCHEDULED_ENDPOINT = "scheduled prompt"


def tokens_and_cost(
    usage: dict | None,
    prompt_text: str,
    response_text: str,
    model: str,
) -> tuple[int, int, int, float, bool]:
    """Return (prompt_tokens, completion_tokens, total_tokens, cost_usd, estimated).

    Mirrors background._calculate_tokens_and_cost: NIM usage when present, else the
    4-chars-per-token heuristic (flagged estimated, like migration 032 backfills).
    """
    pricing = get_pricing(model)
    if usage and isinstance(usage, dict):
        prompt_tokens     = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)
        total_tokens      = usage.get("total_tokens", prompt_tokens + completion_tokens)
        estimated = False
    else:
        prompt_tokens     = len(prompt_text) // 4
        completion_tokens = len(response_text) // 4
        total_tokens      = prompt_tokens + completion_tokens
        estimated = True
    cost_usd = (
        prompt_tokens     / 1_000_000 * pricing.get("input",  0.0) +
        completion_tokens / 1_000_000 * pricing.get("output", 0.0)
    )
    return prompt_tokens, completion_tokens, total_tokens, cost_usd, estimated


def is_ledger(conv: Conversation) -> bool:
    """A chat a person named the same is not archived, so its title alone proves nothing."""
    return conv.title == LEDGER_TITLE and bool(conv.is_archived)


async def _ledger_conversation(db, user_id: int) -> Conversation:
    conv = (
        await db.execute(
            select(Conversation).where(
                Conversation.user_id == user_id,
                Conversation.title == LEDGER_TITLE,
                Conversation.is_archived.is_(True),
            )
        )
    ).scalars().first()
    if conv is None:
        conv = Conversation(
            user_id=user_id,
            title=LEDGER_TITLE,
            is_archived=True,
            archived_at=datetime.now(timezone.utc),
        )
        db.add(conv)
        await db.flush()
    return conv


async def keep_spend_of(db, conv: Conversation) -> None:
    """Copy a chat's cost (numbers only, one row per model) to the ledger before it is deleted.

    Rows are dated like the last reply, to age out of the spending window with it. The caller
    commits, so chat and cost can't get separated; an error here stops the delete.
    """
    rows = (
        await db.execute(
            select(
                Message.model,
                func.sum(Message.prompt_tokens), func.sum(Message.completion_tokens),
                func.sum(Message.total_tokens), func.sum(Message.cost_usd),
                func.max(Message.created_at),
            )
            .where(Message.conversation_id == conv.id, Message.role == "assistant", Message.cost_usd > 0)
            .group_by(Message.model)
        )
    ).all()
    if not rows:
        return
    ledger = await _ledger_conversation(db, conv.user_id)
    for model, prompt_tokens, completion_tokens, total_tokens, cost, last in rows:
        db.add(
            Message(
                conversation_id=ledger.id,
                role="assistant",
                content=f"[deleted chat] {model}",
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                cost_usd=cost,
                created_at=last,
            )
        )


async def record_stateless_usage(
    db,
    user_id: int,
    *,
    endpoint: str,
    model: str,
    prompt_text: str,
    response_text: str,
    usage: dict | None,
) -> None:
    """Append one assistant ledger row for a stateless call. Commits; never raises."""
    try:
        pt, ct, tt, cost, estimated = tokens_and_cost(usage, prompt_text, response_text, model)
        conv = await _ledger_conversation(db, user_id)
        db.add(
            Message(
                conversation_id=conv.id,
                role="assistant",
                content=f"[{endpoint}] {model}",
                model=model,
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                cost_usd=cost,
                token_estimate=estimated or None,
            )
        )
        await db.commit()
    except Exception:
        logger.exception("[usage_ledger] record failed endpoint=%s user=%s", endpoint, user_id)
        try:
            await db.rollback()
        except Exception:
            pass
