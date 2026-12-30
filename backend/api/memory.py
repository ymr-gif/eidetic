import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from core.arq_pool import get_arq_pool
from core.db import get_db
from llm.summarizer.salience import decay_salience
from llm.summarizer.conflicts import record_conflicts, resolve_conflict
from llm.summarizer.sheet import SheetFull, approve, cut_words, fit_sheet, new_version
from models import MemoryConflict, User, UserMemory, UserMemoryVersion
from rate_limiter import limit

router = APIRouter(prefix="/memory", tags=["memory"])
logger = logging.getLogger("memory")


class MemoryUpdate(BaseModel):
    content:         str = ""
    project_summary: str | None = ""  # exports may carry null here


class WriteMemoryBody(BaseModel):
    fact: str


class ResolveBody(BaseModel):
    strategy: str


# ── helpers ───────────────────────────────────────────────────────────────────

async def _write_memory(
    body:         MemoryUpdate,
    current_user: User,
    db:           AsyncSession,
) -> dict:
    content         = fit_sheet(body.content)
    project_summary = cut_words((body.project_summary or "").strip(), 300)
    now             = datetime.now(timezone.utc)

    row = await db.scalar(
        select(UserMemory)
        .where(UserMemory.user_id == current_user.id)
        .with_for_update()
    )

    if row:
        new_version(db, row, content, project_summary)
    else:
        row = UserMemory(
            user_id         = current_user.id,
            content         = content,
            project_summary = project_summary,
            version         = 1,
            updated_at      = now,
        )
        db.add(row)

    await db.commit()
    return {
        "content":         row.content         or "",
        "project_summary": row.project_summary or "",
        "version":         row.version,
        "updated_at":      row.updated_at.isoformat(),
    }


# ── endpoints ─────────────────────────────────────────────────────────────────

@router.post("/write")
async def write_memory_fact(
    body:         WriteMemoryBody,
    _:            None         = limit(30, 60, "memory_write"),
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    fact = body.fact.strip()[:500]
    now  = datetime.now(timezone.utc)

    row = await db.scalar(
        select(UserMemory)
        .where(UserMemory.user_id == current_user.id)
        .with_for_update()
    )

    try:
        content = approve(row.content if row else "", fact)
    except SheetFull as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    if row:
        new_version(db, row, content)
        row.salience = (row.salience or 0.0) + 0.1
    else:
        row = UserMemory(
            user_id         = current_user.id,
            content         = content,
            version         = 1,
            salience        = 0.1,
            updated_at      = now,
        )
        db.add(row)

    await db.commit()
    return {"status": "ok", "fact": fact}


@router.get("")
async def get_memory(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    row = await db.get(UserMemory, current_user.id)
    now = datetime.now(timezone.utc)

    active_conflicts_result = await db.execute(
        select(MemoryConflict).where(
            MemoryConflict.user_id    == current_user.id,
            MemoryConflict.resolution == "unresolved",
            (MemoryConflict.expires_at == None) | (MemoryConflict.expires_at > now),
        )
    )
    active_conflicts = len(active_conflicts_result.scalars().all())

    if not row:
        return {
            "content":          "",
            "project_summary":  "",
            "version":          0,
            "updated_at":       None,
            "salience":         0.0,
            "confidence":       0.0,
            "last_used_at":     None,
            "facts":            [],
            "active_conflicts": active_conflicts,
        }
    facts = [
        {"content": line.strip(), "salience": row.salience, "last_used_at": row.last_used_at.isoformat() if row.last_used_at else None, "confidence": row.confidence}
        for line in (row.content or "").split("\n")
        if line.strip()
    ]
    return {
        "content":          row.content         or "",
        "project_summary":  row.project_summary or "",
        "version":          row.version,
        "updated_at":       row.updated_at.isoformat() if row.updated_at else None,
        "salience":         row.salience,
        "confidence":       row.confidence,
        "last_used_at":     row.last_used_at.isoformat() if row.last_used_at else None,
        "facts":            facts,
        "active_conflicts": active_conflicts,
    }


@router.put("")
async def update_memory(
    body:         MemoryUpdate,
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    return await _write_memory(body, current_user, db)


@router.get("/export")
async def export_memory(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    row  = await db.get(UserMemory, current_user.id)
    data = {
        "content":         row.content         if row else "",
        "project_summary": (row.project_summary or "") if row else "",
        "version":         row.version         if row else 0,
        "exported_at":     datetime.now(timezone.utc).isoformat(),
    }
    return JSONResponse(
        content = data,
        headers = {"Content-Disposition": "attachment; filename=memory.json"},
    )


@router.post("/import")
async def import_memory(
    body:         MemoryUpdate,
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    return await _write_memory(body, current_user, db)


@router.post("/compact")
async def compact_memory(
    _:            None = limit(5, 60, "memory_compact"),
    current_user: User = Depends(get_current_user),
):
    pool = get_arq_pool()
    if pool:
        await pool.enqueue_job("compact_memory_job", current_user.id)
        return {"status": "queued"}
    return {"status": "skipped", "reason": "arq pool unavailable"}


@router.post("/decay")
async def decay_memory(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    row = await db.get(UserMemory, current_user.id)
    if not row:
        return {"status": "ok", "salience_before": None, "salience_after": None}
    before = row.salience
    row.salience = decay_salience(row.salience)
    row.last_used_at = None
    await db.commit()
    logger.info("[decay] user_id=%s salience=%.4f->%.4f", current_user.id, before, row.salience)
    return {
        "status":          "ok",
        "salience_before": before,
        "salience_after":  row.salience,
    }


@router.get("/conflicts")
async def list_conflicts(
    resolution:   str         = "unresolved",
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    q = select(MemoryConflict).where(MemoryConflict.user_id == current_user.id)
    if resolution != "all":
        q = q.where(MemoryConflict.resolution == resolution)
    result = await db.execute(q.order_by(MemoryConflict.created_at.desc()))
    rows = result.scalars().all()
    return [
        {
            "id":            str(r.id),
            "fact_a":        r.fact_a,
            "fact_b":        r.fact_b,
            "conflict_type": r.conflict_type,
            "resolution":    r.resolution,
            "created_at":    r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.post("/conflicts/{conflict_id}/resolve")
async def resolve_conflict_endpoint(
    conflict_id:  str,
    body:         ResolveBody,
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    import uuid as _uuid
    try:
        cid = _uuid.UUID(conflict_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid conflict_id")
    conflict = await db.get(MemoryConflict, cid)
    if not conflict or conflict.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Conflict not found")
    valid = ("keep_a", "keep_b", "merge", "discard_both", "keep_both")
    if body.strategy not in valid:
        raise HTTPException(status_code=400, detail=f"strategy must be one of {', '.join(valid)}")
    if not await resolve_conflict(conflict, body.strategy, db):
        raise HTTPException(status_code=409, detail="This was already settled.")
    await db.commit()
    return {"status": "ok", "resolution": conflict.resolution}


@router.post("/conflicts/scan")
async def scan_conflicts(
    _:            None         = limit(5, 60, "memory_scan"),
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    return {"detected": await record_conflicts(db, current_user.id)}


@router.get("/history")
async def get_memory_history(
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(UserMemoryVersion)
        .where(UserMemoryVersion.user_id == current_user.id)
        .order_by(UserMemoryVersion.created_at.desc())
        .limit(10)
    )
    versions = result.scalars().all()
    return [
        {
            "version":         v.version,
            "content":         v.content         or "",
            "project_summary": v.project_summary or "",
            "created_at":      v.created_at.isoformat() if v.created_at else None,
        }
        for v in versions
    ]
