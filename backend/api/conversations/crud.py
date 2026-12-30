import json
import logging
import re
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from auth.security import get_current_user
from core.db import get_db
from models import Conversation, Message, User

from api.chat.model_resolve import _resolve_model
from api.chat.usage_ledger import LEDGER_TITLE, is_ledger, keep_spend_of
from .lock import apply_locked_model

logger = logging.getLogger("conversations")
router = APIRouter()


@router.get("/conversations")
async def list_conversations(
    q:            str | None   = None,
    db:           AsyncSession = Depends(get_db),
    current_user: User         = Depends(get_current_user),
):
    stmt = (
        select(Conversation)
        .where(
            Conversation.user_id == current_user.id,
            Conversation.is_archived == False,
        )
        .order_by(Conversation.updated_at.desc())
        .limit(100)
    )

    if q and q.strip():
        stmt = (
            stmt
            .join(Message, Message.conversation_id == Conversation.id)
            .where(text("messages.content_tsv @@ websearch_to_tsquery('simple', :q)").bindparams(q=q.strip()))
            .distinct()
        )

    result = await db.execute(stmt)
    convs  = result.scalars().all()
    return [
        {
            "id":             str(c.id),
            "title":          c.title,
            "updated_at":     c.updated_at.isoformat(),
            "memory_enabled": True,
            "system_prompt":  c.system_prompt  or "",
            "locked_model":   c.locked_model   or "",
            # Live model catalog: whether the stored locked_model
            # still resolves to a routable model right now — a catalog pick
            # the admin later disabled/delisted resolves to None here even
            # though the DB value is untouched (stream falls back to Auto).
            "locked_model_available": (_resolve_model(c.locked_model) is not None) if c.locked_model else None,
        }
        for c in convs
    ]


@router.get("/conversations/{conversation_id}/messages")
async def get_messages(
    conversation_id: str,
    db:              AsyncSession = Depends(get_db),
    current_user:    User         = Depends(get_current_user),
):
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    conv = await db.get(Conversation, cid)
    if not conv or conv.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Not found")

    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == cid)
        .order_by(Message.created_at.asc(), Message.role.desc())  # same moment: question first
    )
    msgs = result.scalars().all()
    return [
        {
            "role":              m.role,
            "content":           m.content,
            "model":             m.model,
            "prompt_tokens":     m.prompt_tokens,
            "completion_tokens": m.completion_tokens,
            "total_tokens":      m.total_tokens,
            "cost_usd":          m.cost_usd,
            "activity_trace":    m.activity_trace,
            "grounding":         (m.render_meta or {}).get("grounding"),
            "query_type":        (m.render_meta or {}).get("query_type", ""),
            "src_count":         (m.render_meta or {}).get("src_count", 0),
            "provenance":        (m.render_meta or {}).get("provenance", []),
            "compare":           (m.render_meta or {}).get("compare"),
        }
        for m in msgs
    ]


def _download_as(title: str, ext: str) -> dict:
    """Header that names the download. Headers hold plain letters only, so the real title goes along encoded."""
    safe  = re.sub(r'[\"\r\n\x00-\x1f\\/]', '', title or '')[:40].strip() or 'conversation'
    plain = re.sub(r'[^\x20-\x7e]', '', safe).strip() or 'conversation'
    return {"Content-Disposition": f"attachment; filename=\"{plain}.{ext}\"; filename*=UTF-8''{quote(f'{safe}.{ext}', safe='')}"}


class ConversationPatch(BaseModel):
    title:         str | None = Field(None, max_length=100)
    system_prompt: str | None = None
    locked_model:  str | None = None


@router.patch("/conversations/{conversation_id}")
async def patch_conversation(
    conversation_id: str,
    body:            ConversationPatch,
    db:              AsyncSession = Depends(get_db),
    current_user:    User         = Depends(get_current_user),
):
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    conv = await db.get(Conversation, cid)
    if not conv or conv.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Not found")

    updated = body.model_dump(exclude_unset=True)

    if "title" in updated:
        title = " ".join("".join(c if c.isprintable() else " " for c in body.title or "").split())
        if not title:
            raise HTTPException(status_code=422, detail="Type a name for this chat.")
        if is_ledger(conv):
            raise HTTPException(status_code=409, detail="This is the usage record and can't be renamed")
        if title == LEDGER_TITLE:
            raise HTTPException(status_code=422, detail="This name is taken. Type another one.")
        conv.title = title

    if "system_prompt" in updated:
        conv.system_prompt = body.system_prompt.strip() or None if body.system_prompt else None

    if "locked_model" in updated:
        # Raises HTTP 422 model_unavailable if body.locked_model is non-empty
        # and doesn't resolve to a routable model (role name/id or an
        # available live-catalog id).
        apply_locked_model(conv, body.locked_model)

    await db.commit()
    return {
        "ok":             True,
        "memory_enabled": True,
        "title":          conv.title,
        "system_prompt":  conv.system_prompt  or "",
        "locked_model":   conv.locked_model   or "",
        "locked_model_available": (_resolve_model(conv.locked_model) is not None) if conv.locked_model else None,
    }


@router.get("/conversations/{conversation_id}/export")
async def export_conversation(
    conversation_id: str,
    format:          str          = "markdown",
    db:              AsyncSession = Depends(get_db),
    current_user:    User         = Depends(get_current_user),
):
    if format not in ("markdown", "md", "json"):
        raise HTTPException(status_code=422, detail="Format must be markdown or json.")
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    conv = await db.get(Conversation, cid)
    if not conv or conv.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Not found")

    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == cid)
        .order_by(Message.created_at.asc(), Message.role.desc())  # same moment: question first
    )
    msgs = result.scalars().all()

    if format == "json":
        payload = json.dumps([
            {
                "role":              m.role,
                "content":           m.content,
                "model":             m.model,
                "created_at":        m.created_at.isoformat(),
                "prompt_tokens":     m.prompt_tokens,
                "completion_tokens": m.completion_tokens,
                "total_tokens":      m.total_tokens,
                "cost_usd":          m.cost_usd,
            }
            for m in msgs
        ], indent=2)
        return StreamingResponse(
            iter([payload]),
            media_type="application/json",
            headers=_download_as(conv.title, "json"),
        )

    def _md_lines():
        yield f"# {conv.title}\n\n"
        for m in msgs:
            label = "**User:**" if m.role == "user" else f"**AI** ({m.model or 'unknown'}):"
            yield f"{label}\n\n{m.content}\n\n---\n\n"

    return StreamingResponse(
        _md_lines(),
        media_type="text/markdown",
        headers=_download_as(conv.title, "md"),
    )


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    db:              AsyncSession = Depends(get_db),
    current_user:    User         = Depends(get_current_user),
):
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    conv = await db.get(Conversation, cid)
    if not conv or conv.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Not found")

    # What a chat cost still counts toward the account's limit after it is gone.
    if is_ledger(conv):
        raise HTTPException(status_code=409, detail="This is the usage record and can't be deleted")
    await keep_spend_of(db, conv)
    await db.delete(conv)
    await db.commit()
    return {"ok": True}
