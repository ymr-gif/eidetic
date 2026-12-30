"""Admin model-catalog curation: review scan results, enable/
disable + price/context-window override individual models, trigger a manual
Rescan. Same require_role("admin") + _audit() pattern as the rest of
api/admin/*.py.

`enabled` means "shown to people". Every model starts as shown; `false` hides
it, and it stays hidden after every check until an admin shows it again. A
shown model is still only offered while it answers.
"""
import asyncio
import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import config
from auth.security import require_role
from core.arq_pool import get_arq_pool
from core.db import get_db
from models import ModelCatalog, User
from llm.catalog import cache as catalog_cache
from llm.catalog.scanner import get_scan_meta, is_scan_running, run_scan
from llm.catalog.schedule import next_at
from llm.catalog.store import get_row, list_rows
from llm.catalog.verify import TTFB_FAIL_RATE_LIMITED, probe_ttfb, verify_model

from .utils import _audit

logger = logging.getLogger("admin.models")

router = APIRouter()

# request_extras is admin-editable but must never carry an unverified field to
# NIM — same allowlist the config.py MODEL_REQUEST_EXTRAS table's two known
# fields use.
_EXTRAS_ALLOWED_KEYS = {"reasoning_effort", "chat_template_kwargs"}
_EXTRAS_MAX_BYTES = 1024


def _row_out(row: ModelCatalog) -> dict:
    return {
        "id":              row.id,
        "label":           row.label,
        "status":          row.status,
        "http_status":     row.http_status,
        "latency_ms":      row.latency_ms,
        "fail_count":      row.fail_count,
        "enabled":         row.enabled,
        "price_in":        row.price_in,
        "price_out":       row.price_out,
        "context_window":  row.context_window,
        "supports_tools":  row.supports_tools,
        "reasoning":       row.reasoning,
        "request_extras":  row.request_extras,
        "min_max_tokens":  row.min_max_tokens,
        "last_live_at":    row.last_live_at.isoformat() if row.last_live_at else None,
        # Why a model is or is not a promotion candidate.
        "ttfb_ms":         row.ttfb_ms,
        "tool_ok":         row.tool_ok,
        "reasoning_leak":  row.reasoning_leak,
        "ttfb_fail_reason": row.ttfb_fail_reason,
        "verified_at":     row.verified_at.isoformat() if row.verified_at else None,
        "last_checked":    row.last_checked.isoformat() if row.last_checked else None,
        "first_seen":      row.first_seen.isoformat()   if row.first_seen   else None,
        "updated_at":      row.updated_at.isoformat()   if row.updated_at   else None,
        "is_role_model":   row.id in set(config.MODELS.values()),
    }


@router.get("/models")
async def list_catalog(
    q:      str | None = None,
    status: str | None = None,
    admin:  User        = Depends(require_role("admin")),
    db:     AsyncSession = Depends(get_db),
):
    rows = await list_rows(db, q=q, status=status)
    full = await get_scan_meta()
    return {
        "models":        [_row_out(r) for r in rows],
        "scan_meta":     full,
        "small_check":   await get_scan_meta("small"),
        "next_check_at": next_at(full),
    }


@router.post("/models/{model_id:path}/verify")
async def verify_catalog_model(
    model_id: str,
    admin:    User        = Depends(require_role("admin")),
    db:       AsyncSession = Depends(get_db),
):
    """Run both stricter checks now (first word and tool call), as the scanner does.
    Both are needed: a model with no `ttfb_ms` can never be promoted."""
    row = await get_row(db, model_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Model not found in catalog")

    ttfb_result, verify_result = await asyncio.gather(
        probe_ttfb(model_id, asyncio.Semaphore(1)),
        verify_model(model_id),
    )
    if ttfb_result["fail_reason"] == TTFB_FAIL_RATE_LIMITED:  # says nothing about the model
        raise HTTPException(status_code=429, detail="NVIDIA is busy. Nothing was changed. Try again in a minute.")
    row.ttfb_ms = ttfb_result["ttfb_ms"]
    row.ttfb_fail_reason = ttfb_result["fail_reason"]
    row.tool_ok = verify_result["tool_ok"]
    row.reasoning_leak = verify_result["reasoning_leak"]
    row.verified_at = datetime.now(timezone.utc)
    row.updated_at = row.verified_at
    if ttfb_result["ttfb_ms"] is not None:  # it answered: online from now on
        row.status, row.http_status, row.fail_count = "live", 200, 0
        row.last_live_at = row.last_checked = row.verified_at

    result = {
        "ttfb_ms":          ttfb_result["ttfb_ms"],
        "ttfb_fail_reason": ttfb_result["fail_reason"],
        "tool_ok":          verify_result["tool_ok"],
        "reasoning_leak":   verify_result["reasoning_leak"],
        "error":            verify_result["error"],
        "latency_ms":       verify_result["latency_ms"],
    }
    await _audit(db, admin, "model_catalog.verified", detail={"model_id": model_id, **result})
    await db.commit()
    await catalog_cache.publish()

    return {"model_id": model_id, **result}


class ModelPatch(BaseModel):
    enabled:        bool | None  = None
    label:          str | None   = None
    price_in:       float | None = Field(None, ge=0, le=100)
    price_out:      float | None = Field(None, ge=0, le=100)
    context_window: int | None   = Field(None, ge=1)
    request_extras: dict | None  = None
    min_max_tokens: int | None   = Field(None, ge=1, le=4096)


@router.patch("/models/{model_id:path}")
async def patch_catalog_model(
    model_id: str,
    body:     ModelPatch,
    admin:    User        = Depends(require_role("admin")),
    db:       AsyncSession = Depends(get_db),
):
    row = await get_row(db, model_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Model not found in catalog")

    updated = body.model_dump(exclude_unset=True)
    if not updated:
        return _row_out(row)

    if updated.get("enabled") is False and model_id in set(config.MODELS.values()):
        raise HTTPException(status_code=409, detail="Cannot disable a role model (llama/coder/reasoning)")

    if ("price_in" in updated) != ("price_out" in updated):
        raise HTTPException(status_code=400, detail="price_in and price_out must be set together")

    if "request_extras" in updated and updated["request_extras"] is not None:
        extras = updated["request_extras"]
        if not isinstance(extras, dict) or not set(extras.keys()) <= _EXTRAS_ALLOWED_KEYS:
            raise HTTPException(
                status_code=400,
                detail=f"request_extras must be a JSON object with keys from {sorted(_EXTRAS_ALLOWED_KEYS)}",
            )
        if len(json.dumps(extras)) > _EXTRAS_MAX_BYTES:
            raise HTTPException(status_code=400, detail=f"request_extras must be <= {_EXTRAS_MAX_BYTES} bytes")

    for key, value in updated.items():
        setattr(row, key, value)
    row.updated_at = datetime.now(timezone.utc)

    await _audit(db, admin, "model_catalog.updated", detail={"model_id": model_id, "changes": updated})
    await db.commit()
    await catalog_cache.publish()

    return _row_out(row)


@router.post("/models/rescan", status_code=202)
async def rescan_models(
    admin: User        = Depends(require_role("admin")),
    db:    AsyncSession = Depends(get_db),
):
    if config.LLM_BACKEND == "homeserver":
        raise HTTPException(status_code=400, detail="Model catalog is inert in homeserver mode")
    if await is_scan_running():
        raise HTTPException(status_code=409, detail="A scan is already running")

    await _audit(db, admin, "model_catalog.rescan", detail={})
    await db.commit()

    pool = get_arq_pool()
    if pool:
        await pool.enqueue_job("scan_model_catalog_job", trigger="manual")
    else:
        import asyncio
        asyncio.create_task(run_scan(trigger="manual"))

    return {"queued": True}
