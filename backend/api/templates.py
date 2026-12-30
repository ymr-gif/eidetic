import re
import unicodedata
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

import config
from auth.security import get_current_user
from core.db import get_db
from models import Conversation, PromptTemplate, User
from services.demo import is_ephemeral_demo

router = APIRouter(prefix="/templates", tags=["templates"])

CONTENT_MAX = 20_000
DESCRIPTION_MAX = 1_000
# Unseen by a reader, read by a model, and not in Unicode "C*": fillers and variation selectors.
_UNSEEN = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\uffa0"
    "\ufe00-\ufe0d\U000e0100-\U000e01ef]"
)
# Emoji and some scripts need joiners and selectors: at most two together (heart + selector +
# joiner), and none after plain ASCII except keycaps (1 + selector + U+20E3).
_JOINERS = "\u200c\u200d\ufe0e\ufe0f"
_BAD_JOINERS = re.compile(
    f"[{_JOINERS}]{{3}}|\\A[{_JOINERS}]|(?![0-9#*]\ufe0f\u20e3)[\\x00-\\x7f][{_JOINERS}]"
)


def _has_unseen(text: str) -> bool:
    return bool(_UNSEEN.search(text) or _BAD_JOINERS.search(text)) or any(
        unicodedata.category(ch).startswith("C") and ch not in "\n\r\t" + _JOINERS
        for ch in text
    )


def _check_may_share(user: User, *texts: str | None) -> None:
    """A shared template becomes chat instructions for whoever applies it."""
    if is_ephemeral_demo(user.username) or user.username == config.DEMO_SEED_USERNAME:
        raise HTTPException(status_code=403, detail="Demo accounts can't share templates")
    if any(_has_unseen(t) for t in texts if t):
        raise HTTPException(status_code=422, detail="Shared templates can't have hidden characters")


def _row(t: PromptTemplate, user_id: int) -> dict:
    return {
        "id":          str(t.id),
        "user_id":     t.user_id,
        "name":        t.name,
        "description": t.description or "",
        "content":     t.content,
        "is_shared":   t.is_shared,
        "is_owner":    t.user_id == user_id,
        "created_at":  t.created_at.isoformat(),
        "updated_at":  t.updated_at.isoformat(),
    }


class TemplateCreate(BaseModel):
    name:        str  = Field(..., min_length=1, max_length=100)
    description: str | None = Field(None, max_length=DESCRIPTION_MAX)
    content:     str  = Field(..., min_length=1, max_length=CONTENT_MAX)
    is_shared:   bool = False


class TemplateUpdate(BaseModel):
    name:        str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=DESCRIPTION_MAX)
    content:     str | None = Field(None, min_length=1, max_length=CONTENT_MAX)
    is_shared:   bool | None = None


@router.post("", status_code=201)
async def create_template(
    body:         TemplateCreate,
    db:           AsyncSession = Depends(get_db),
    current_user: User         = Depends(get_current_user),
):
    if body.is_shared:
        _check_may_share(current_user, body.name, body.description, body.content)
    t = PromptTemplate(
        user_id     = current_user.id,
        name        = body.name.strip(),
        description = body.description,
        content     = body.content,
        is_shared   = body.is_shared,
    )
    db.add(t)
    await db.commit()
    return _row(t, current_user.id)


@router.get("")
async def list_templates(
    db:           AsyncSession = Depends(get_db),
    current_user: User         = Depends(get_current_user),
):
    result = await db.execute(
        select(PromptTemplate)
        .where(or_(PromptTemplate.user_id == current_user.id, PromptTemplate.is_shared == True))
        .order_by(PromptTemplate.updated_at.desc())
    )
    return [_row(t, current_user.id) for t in result.scalars().all()]


@router.get("/{template_id}")
async def get_template(
    template_id:  str,
    db:           AsyncSession = Depends(get_db),
    current_user: User         = Depends(get_current_user),
):
    try:
        tid = uuid.UUID(template_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    t = await db.get(PromptTemplate, tid)
    if not t or (t.user_id != current_user.id and not t.is_shared):
        raise HTTPException(status_code=404, detail="Not found")
    return _row(t, current_user.id)


@router.put("/{template_id}")
async def update_template(
    template_id:  str,
    body:         TemplateUpdate,
    db:           AsyncSession = Depends(get_db),
    current_user: User         = Depends(get_current_user),
):
    try:
        tid = uuid.UUID(template_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    t = await db.get(PromptTemplate, tid)
    if not t or t.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not owner")

    updated = body.model_dump(exclude_unset=True)
    if "name"        in updated: t.name        = body.name.strip()
    if "description" in updated: t.description = body.description
    if "content"     in updated: t.content     = body.content
    if "is_shared"   in updated: t.is_shared   = body.is_shared
    if t.is_shared:
        _check_may_share(current_user, t.name, t.description, t.content)
    t.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return _row(t, current_user.id)


@router.delete("/{template_id}", status_code=204)
async def delete_template(
    template_id:  str,
    db:           AsyncSession = Depends(get_db),
    current_user: User         = Depends(get_current_user),
):
    try:
        tid = uuid.UUID(template_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found")

    t = await db.get(PromptTemplate, tid)
    if not t:
        raise HTTPException(status_code=404, detail="Not found")
    if t.user_id != current_user.id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Not owner")

    await db.delete(t)
    await db.commit()


@router.post("/{template_id}/apply/{conversation_id}")
async def apply_template(
    template_id:     str,
    conversation_id: str,
    db:              AsyncSession = Depends(get_db),
    current_user:    User         = Depends(get_current_user),
):
    try:
        tid = uuid.UUID(template_id)
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid id")

    t = await db.get(PromptTemplate, tid)
    if not t or (t.user_id != current_user.id and not t.is_shared):
        raise HTTPException(status_code=404, detail="Template not found")

    conv = await db.get(Conversation, cid)
    if not conv or conv.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")

    conv.system_prompt = t.content
    await db.commit()
    return {"ok": True, "conversation_id": str(cid), "template_id": str(tid)}
