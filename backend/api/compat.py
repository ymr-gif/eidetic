"""OpenAI-compatible /v1/chat/completions endpoint.

Accepts OpenAI request schema, proxies to NIM, returns OpenAI response schema.
Supports both streaming and non-streaming. Auth: JWT or API key.
"""
import asyncio
import json
import logging
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

import llm.nim as nim
from llm.model_extras import apply_request_extras
from llm.catalog import cache as catalog_cache
from api.chat.helpers import _check_cost_cap
from api.chat.model_resolve import offered_model
from api.chat.usage_ledger import record_stateless_usage
from rate_limiter import limit
from auth.security import get_current_user
from rate_limiter import check_model_rate
from config import MODELS
from core.db import AsyncSessionLocal, get_db
from models import User

router = APIRouter(tags=["compat"])
logger = logging.getLogger("compat")

_MODEL_MAP: dict[str, str] = {
    "gpt-4":         MODELS["reasoning"],
    "gpt-4-turbo":   MODELS["reasoning"],
    "gpt-4o":        MODELS["reasoning"],
    "gpt-4o-mini":   MODELS["llama"],
    "gpt-3.5-turbo": MODELS["llama"],
}


NO_ANSWER = "The model did not answer. It may be busy or no longer offered. Try again or pick another model."
CUT_OFF   = "The model stopped before the end of its answer."


def _resolve_model(model: str) -> str:
    """Offered models answer as themselves, general names ("gpt-4.1") get our default.
    Other ids are refused: one model must not answer in another's name."""
    known = offered_model(model) or _MODEL_MAP.get(model)
    if not known and "/" in model:
        raise HTTPException(status_code=404, detail=f"The model {model[:100]} isn't offered here.")
    return known or MODELS["llama"]


class ChatMessage(BaseModel):
    role:    str
    content: str


class CompletionRequest(BaseModel):
    model:       str             = "gpt-3.5-turbo"
    messages:    list[ChatMessage] = Field(..., min_length=1)
    stream:      bool            = False
    temperature: float | None   = None
    max_tokens:  int | None     = None
    top_p:       float | None   = None


def _build_params(req: CompletionRequest) -> dict:
    p: dict = {}
    if req.temperature is not None:
        p["temperature"] = req.temperature
    if req.max_tokens is not None:
        p["max_tokens"] = req.max_tokens
    if req.top_p is not None:
        p["top_p"] = req.top_p
    return p


def _completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex[:24]}"


@router.post("/v1/chat/completions")
async def chat_completions(
    body:         CompletionRequest,
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
    _:            None         = limit(15, 60, "chat"),
):
    # Same cost-cap pre-flight as /chat — this endpoint was uncovered.
    await _check_cost_cap(current_user, db)
    # Live model catalog: refresh the in-process snapshot before this
    # endpoint's own _resolve_model runs.
    await catalog_cache.ensure_fresh()
    model      = _resolve_model(body.model)
    await check_model_rate(model, current_user.username)  # same per-model limit as /chat
    messages   = [{"role": m.role, "content": m.content} for m in body.messages]
    # OpenAI-compat is a real chat turn — same reasoning-toggle extras as /chat
    # (applied unconditionally, including to the reasoning role).
    params     = apply_request_extras(model, _build_params(body))
    request_id = str(uuid.uuid4())
    cid        = _completion_id()
    created    = int(time.time())
    prompt_text = "\n".join(m["content"] for m in messages)

    if body.stream:
        # Wait for the first piece, so a model that fails outright gives a real error status
        chunks = nim.call_stream(model, messages, request_id, model_params=params)
        first, usage = await _first_piece(chunks, model)
        if first is None:
            if usage:  # no text, but the model did work
                await _save_usage(db, current_user.id, model, prompt_text, "", usage)
            raise HTTPException(status_code=502, detail=NO_ANSWER)
        return StreamingResponse(
            _stream(model, chunks, first, cid, created,
                    user_id=current_user.id, prompt_text=prompt_text, usage=usage),
            media_type="text/event-stream",
        )

    result = await nim.call(model, messages, request_id, model_params=params)
    if not result["ok"]:
        logger.warning("[compat] failed model=%s err=%s", model, result.get("error"))
        raise HTTPException(status_code=502, detail=NO_ANSWER)

    usage = result.get("usage") or {}
    await _save_usage(db, current_user.id, model, prompt_text, result.get("content") or "", usage or None)
    return {
        "id":      cid,
        "object":  "chat.completion",
        "created": created,
        "model":   model,
        "choices": [{
            "index":         0,
            "message":       {"role": "assistant", "content": result["content"]},
            "finish_reason": "stop",
        }],
        "usage": {
            "prompt_tokens":     usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens":      usage.get("total_tokens", 0),
        },
    }


async def _save_usage(db, user_id: int, model: str, prompt_text: str, text: str, usage: dict | None) -> None:
    await record_stateless_usage(
        db, user_id, endpoint="/v1/chat/completions", model=model,
        prompt_text=prompt_text, response_text=text, usage=usage,
    )


async def _first_piece(chunks, model: str) -> tuple[str | None, dict | None]:
    """The first text of the answer (None when the model gives none), and any usage reported before it."""
    usage = None
    try:
        async for chunk in chunks:
            if isinstance(chunk, str) and chunk:
                return chunk, usage
            if isinstance(chunk, dict) and "__usage__" in chunk:
                usage = chunk["__usage__"]
    except Exception as e:
        logger.warning("[compat] no answer model=%s err=%s", model, e)
    return None, usage


_saving: set[asyncio.Task] = set()  # keeps the writes alive until they finish


async def _stream(
    model:      str,
    chunks,
    first:      str,
    cid:        str,
    created:    int,
    *,
    user_id:     int,
    prompt_text: str,
    usage:       dict | None = None,
):
    def _chunk(delta: dict, finish_reason: str | None) -> str:
        payload = {
            "id":      cid,
            "object":  "chat.completion.chunk",
            "created": created,
            "model":   model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }
        return f"data: {json.dumps(payload)}\n\n"

    parts: list[str] = [first]
    finish = "stop"
    failed = False
    try:
        yield _chunk({"role": "assistant"}, None)
        yield _chunk({"content": first}, None)
        try:
            async for chunk in chunks:
                if isinstance(chunk, str):
                    parts.append(chunk)
                    yield _chunk({"content": chunk}, None)
                elif isinstance(chunk, dict) and "__usage__" in chunk:
                    usage = chunk["__usage__"]   # recorded below; not surfaced in compat mode
                elif isinstance(chunk, dict) and "__budget_exceeded__" in chunk:
                    finish = "length"
                # skip __tool_calls__ — not surfaced in compat mode
        except Exception as e:
            logger.warning("[compat] stream error model=%s err=%s", model, e)
            failed = True

        if failed:  # the shape OpenAI's own clients turn into an error
            yield f"data: {json.dumps({'error': {'message': CUT_OFF, 'type': 'upstream_error', 'code': 'cut_off'}})}\n\n"
        else:
            yield _chunk({}, finish)
        yield "data: [DONE]\n\n"
    finally:
        # Counts a half-written answer too. Own session and task: the request's may be gone.
        task = asyncio.create_task(_save_stream_usage(user_id, model, prompt_text, "".join(parts), usage))
        _saving.add(task)
        task.add_done_callback(_saving.discard)
        await asyncio.shield(task)


async def _save_stream_usage(user_id: int, model: str, prompt_text: str, text: str, usage: dict | None) -> None:
    async with AsyncSessionLocal() as db:
        await _save_usage(db, user_id, model, prompt_text, text, usage)
