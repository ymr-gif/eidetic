import asyncio
import json as _json
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from core.db import AsyncSessionLocal, get_db
from llm import service
from llm.catalog import cache as catalog_cache
from llm.catalog import role_state
from models import Conversation, Message, User
from observability import events, metrics, observability
from observability.prom_metrics import (
    ALL_MODELS_FAILED, ERROR_COUNT, LATENCY, MODEL_LATENCY, MODEL_USAGE,
    REQUEST_COUNT, REQUEST_LATENCY, STREAM_INTERRUPTIONS,
)
from observability.token_metrics import record_tokens
from rate_limiter import limit, check_model_rate

from llm.service.chain import chosen_down_event
from llm.service.compare import NO_ANSWER
from llm.service.content_filter import compress_tool_dumps
from llm.service.context import _needs_memory_tool
from llm.summarizer.history import compress_history
from llm.summarizer.memory import update_memory
from llm.summarizer.project import update_project_summary

from .helpers import (
    _build_stream_context, _check_cost_cap, _extract_model_params,
    _resolve_conversation,
)
from .usage_ledger import record_stateless_usage
from .model_resolve import (
    resolve_compare_models, resolve_effective_model,
)
from .background import (
    _auto_title, _calculate_tokens_and_cost, _embed_exchange, _estimate_tokens, _generate_proactive,
)
from .schemas import ChatRequest

router = APIRouter()
logger = logging.getLogger("chat")


def _compute_grounding(provenance: list[dict], top_k: int) -> dict:
    """Grounding confidence from retrieval.

    Uses dense_score (cosine similarity, 0–1, fusion-mode-independent) — NOT
    final_score, which is not comparable across weighted vs RRF fusion. Combines
    top-chunk similarity with coverage (how full the result set is).
    """
    if not provenance:
        return {"level": "none", "score": None, "sources": []}
    top = sorted(provenance, key=lambda p: p.get("dense_score", 0.0), reverse=True)[:max(top_k, 1)]
    avg_dense = sum(p.get("dense_score", 0.0) for p in top) / len(top)
    coverage  = min(len(provenance) / max(top_k, 1), 1.0)
    score     = round(100 * (0.7 * avg_dense + 0.3 * coverage))
    level     = "high" if score >= 70 else "medium" if score >= 40 else "low"
    return {
        "level": level,
        "score": score,
        "sources": [
            {
                "source_id":      p.get("source_id"),
                "dense_score":    round(p.get("dense_score", 0.0), 3),
                "retrieval_type": p.get("retrieval_type", ""),
            }
            for p in top
        ],
    }


def _build_provenance(ctx: dict) -> list[dict]:
    """Dedup retrieved + file chunks into the provenance list (scores per source)."""
    seen: set = set()
    provenance = []
    for hit in ctx.get("retrieved", []) + ctx.get("file_chunks", []):
        cid = str(hit.get("chunk_id", ""))
        if not cid or cid in seen:
            continue
        seen.add(cid)
        provenance.append({
            "chunk_id":       cid,
            "source_id":      str(hit["source_id"]) if hit.get("source_id") is not None else None,
            "dense_score":    hit.get("dense_score", 0.0),
            "sparse_score":   hit.get("sparse_score", 0.0),
            "final_score":    hit.get("final_score", 0.0),
            "retrieval_type": hit.get("retrieval_type", ""),
        })
    return provenance


def _files_read(ctx: dict, tool_file_ids: set[str]) -> list[str]:
    """Ids of the files this answer was read from, also through earlier answers."""
    found = {str(c["source_id"]) for c in ctx.get("file_chunks", []) if c.get("source_id") is not None}
    found |= ctx.get("inherited_files") or set()
    for fid in tool_file_ids:  # written by the model, so not always an id
        try:
            found.add(str(uuid.UUID(fid)))
        except ValueError:
            pass
    return sorted(found)


def _build_render_meta(ctx: dict, provenance: list[dict], files_read: list[str] | None = None) -> dict:
    """Grounding badge payload persisted on the message so badges survive the
    post-send refetch + reload + history (not just the live SSE)."""
    return {
        # lets a deleted file take along what was remembered from it (services/file_service.py)
        **({"files_read": files_read} if files_read else {}),
        "grounding":  _compute_grounding(provenance, ctx.get("retrieval_top_k", 5)),
        "query_type": ctx.get("policy_used", ""),
        "src_count":  len(provenance),
        # persisted so the frontend provenance trace survives refetch/reload,
        # same rationale as the grounding badge (render_meta JSONB, migration 044)
        "provenance": provenance,
    }


async def _record_compare_usage(user_id: int, prompt_text: str, replies: dict, usage: dict) -> None:
    async with AsyncSessionLocal() as db:
        for model in replies.keys() | usage.keys():
            await record_stateless_usage(
                db, user_id, endpoint="/chat/stream compare", model=model,
                prompt_text=prompt_text, response_text=replies.get(model, ""), usage=usage.get(model),
            )


LEFT_EARLY = "Comparing stopped before all models were done."


def _compare_message(conv_id: uuid.UUID, cards: list[dict], replies: dict, problems: dict,
                     finished: bool = True, files_read: list[str] | None = None) -> Message:
    """All compared models in one saved answer; render_meta redraws the cards.
    Its cost is in the ledger."""
    saved = [{"id": c["id"], "label": c["label"], "text": replies.get(c["id"], "").strip(),
              "error": problems.get(c["id"]) or ("" if finished else LEFT_EARLY)} for c in cards]
    for card in saved:
        if not card["text"] and not card["error"]:
            card["error"] = NO_ANSWER
    content = "\n\n".join(f"**{c['label']}:**\n\n{c['text'] or c['error']}" for c in saved)
    return Message(conversation_id=conv_id, role="assistant", content=content, model="compare",
                   render_meta={"compare": saved, **({"files_read": files_read} if files_read else {})})


async def _save_compare(conv_id: uuid.UUID, cards: list[dict], replies: dict, problems: dict,
                        finished: bool = True, files_read: list[str] | None = None) -> None:
    try:
        async with AsyncSessionLocal() as db:
            db.add(_compare_message(conv_id, cards, replies, problems, finished, files_read))
            await db.commit()
    except Exception:  # for example the chat was deleted meanwhile
        logger.exception("[chat/stream] compare answers not saved")


_saving: set[asyncio.Task] = set()  # keeps the writes alive until they finish


def _in_background(work) -> asyncio.Task:
    task = asyncio.create_task(work)
    _saving.add(task)
    task.add_done_callback(_saving.discard)
    return task


async def _record_model_calls(user_id: int, calls: list[dict]) -> None:
    """Count calls whose cost is on no saved answer: earlier steps, stopped or abandoned replies."""
    async with AsyncSessionLocal() as db:
        for call in calls:
            await record_stateless_usage(
                db, user_id, endpoint="/chat/stream", model=call["model"],
                prompt_text=call["prompt"], response_text="".join(call["text"]), usage=call["usage"],
            )


@router.post("/chat/stream")
async def chat_stream(
    req:          ChatRequest,
    request:      Request,
    current_user: User         = Depends(get_current_user),
    db:           AsyncSession = Depends(get_db),
    _:            None         = limit(15, 60, "chat"),
):
    rid = request.state.request_id
    logger.info("[chat/stream] rid=%s user=%s", rid, current_user.username)

    await _check_cost_cap(current_user, db)
    # Live model catalog: refresh the in-process snapshot (15s-guarded,
    # no-op most calls) before resolving model_override/locked_model against it.
    await catalog_cache.ensure_fresh()
    # Refresh role overrides before the model is resolved.
    await role_state.ensure_fresh()

    conv, rotation_info = await _resolve_conversation(req, current_user, db)
    model_params = _extract_model_params(req)
    # A choice that can't answer now is kept: Auto answers this message and says so below.
    effective_model, choice_down = resolve_effective_model(req.model_override, conv.locked_model)
    if effective_model:
        await check_model_rate(effective_model, current_user.username)

    # The answer cache is checked later: only the built context shows whether memory changed.
    ctx = await _build_stream_context(req, conv, current_user, db, rid)
    last_session = ctx.get("last_session", "")

    if choice_down:
        ctx.setdefault("activity", []).append(chosen_down_event(choice_down))

    system_prompt = conv.system_prompt or None

    # Kept on the person's message: that a picture came with it, and later what was read in it.
    said: dict = {"picture": {"text": ""}} if req.image_b64 else {}
    if ctx.get("pictures_lost"):
        said["pictures_lost"] = True

    if req.compare:
        # Compare passes no picture on, so for these models it is one they don't have.
        sent = [{"asked": req.message, "text": ""}] if req.image_b64 else []
        common  = service.build_context_messages(
            ctx["memory_sheet"], ctx["project_summary"], ctx["retrieved"],
            ctx["history_summary"], ctx["history"],
            system_prompt, ctx["file_chunks"], ctx["file_names"], ctx["file_ids"],
            graph_context=ctx.get("graph_context", ""),
            graph_facts=ctx.get("graph_facts", ""),
            active_goals=ctx.get("active_goals", ""),
            conflicted_facts=ctx.get("conflicted_facts", frozenset()),
            last_session=last_session,
            pictures=ctx.get("pictures", []) + sent,
        )
        t_cmp = metrics.record_request_start()

        # An explicit compare_models selection (max 4, each strict-
        # resolved — 422 model_unavailable on a bad pick) overrides the default
        # 3-role comparison. Validated here (not in the pydantic schema) so a
        # bad id names itself in the error rather than a generic length/type msg.
        compare_ids = resolve_compare_models(req.compare_models)

        prompt_text = "\n".join(str(m.get("content") or "") for m in common) + req.message
        files_read  = _files_read(ctx, db.info.get("files_searched", set()))

        db.add(Message(conversation_id=conv.id, role="user", content=req.message, render_meta=said or None))
        conv.updated_at = datetime.now(timezone.utc)
        await db.commit()
        conv_id, user_id = conv.id, current_user.id  # read now: the rows can be gone once the reader leaves

        async def compare_generator():
            replies: dict[str, str]  = {}
            usage:   dict[str, dict] = {}
            cards:   list[dict]      = []
            problems: dict[str, str] = {}

            async def keep(finished: bool):
                if cards:
                    await _save_compare(conv_id, cards, replies, problems, finished, files_read)
                # Every model that answered counts toward spend, even if the page was closed half way.
                try:
                    await _record_compare_usage(user_id, prompt_text, replies, usage)
                except Exception:  # the answers are on screen already, so they stay
                    logger.exception("[chat/stream] compare spend not counted rid=%s", rid)

            kept = None
            try:
                async for event in service.compare_streams(req.message, common, model_params, rid, models=compare_ids):
                    if event["type"] == "usage":
                        usage[event["model"]] = event["usage"]
                        continue
                    if event["type"] == "compare_start":
                        cards = event["models"]
                    if event["type"] == "compare_error":
                        problems[event["model"]] = event["message"]
                    if event["type"] == "token":
                        replies[event["model"]] = replies.get(event["model"], "") + event["content"]
                    if event["type"] == "done":
                        # Saved before the page hears "done", so a reload right then finds it.
                        kept = _in_background(keep(True))
                        await asyncio.shield(kept)
                        event["conversation_id"] = str(conv_id)
                    yield f"data: {_json.dumps(event)}\n\n"
            except Exception:
                logger.exception("[chat/stream] compare failed rid=%s", rid)
                yield f"data: {_json.dumps({'type': 'error', 'message': 'Compare failed'})}\n\n"
            finally:
                metrics.record_request_end(start=t_cmp, model="compare", status="success")
                if kept is None:
                    await asyncio.shield(_in_background(keep(False)))

        return StreamingResponse(
            compare_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    user_msg = Message(conversation_id=conv.id, role="user", content=req.message, render_meta=said or None)
    db.add(user_msg)
    conv.updated_at = datetime.now(timezone.utc)
    await db.flush()
    conv_id_str = str(conv.id)
    user_id     = current_user.id   # read now: the row can be gone once the reader leaves
    t_start     = metrics.record_request_start()

    async def event_generator():
        status         = "success"
        model_used     = "unknown"
        cache_hit      = False
        fallback_used  = False
        accumulated    = []
        pending_question = ""
        tools_in_turn  = []
        tool_file_ids: set[str] = set()
        turn_recorded  = False
        model_calls: list[dict] = []
        cost_saved     = False   # the last call's cost is on the saved answer
        # Behind-the-scenes trace: seed with the context-build stages
        # (_build_stream_context), then append live status events from the
        # service layer. Persisted on the assistant message (done + abort).
        activity       = list(ctx.get("activity", []))

        async def _persist_abort(reason: str):
            # D/J2: a tool-loop/stream abort otherwise rolls back the whole
            # turn — the user message (flushed, not committed) and any partial
            # text vanish from history. Persist the user msg + a short assistant
            # note so failed turns stay visible. Commits the pending user_msg too.
            nonlocal turn_recorded
            if turn_recorded:
                return
            try:
                note = "".join(accumulated).strip() or f"⚠️ Turn aborted: {reason}"
                db.add(Message(
                    conversation_id=conv.id, role="assistant", content=note,
                    model=model_used if model_used != "unknown" else None,
                    activity_trace=activity or None,
                ))
                await db.commit()
                turn_recorded = True
            except Exception:
                await db.rollback()
                logger.warning("[chat/stream] abort-persist failed rid=%s", rid)

        # Emit rotation event if conversation was just archived
        if rotation_info:
            yield f"data: {_json.dumps({'type': 'rotated', **rotation_info})}\n\n"

        # Emit the context-build burst as ordered status events before the stream.
        for _st in activity:
            yield f"data: {_json.dumps({'type': 'status', **_st})}\n\n"

        try:
            async for event in service.generate_stream(
                req.message, ctx["history"], ctx["memory_sheet"], ctx["project_summary"],
                ctx["history_summary"], ctx["retrieved"], rid,
                model_override=effective_model,
                model_params=model_params, system_prompt=system_prompt,
                file_chunks=ctx["file_chunks"], file_names=ctx["file_names"],
                file_ids=ctx["file_ids"], conv_id=conv.id,
                user_id=current_user.id, db=db,
                image_b64=req.image_b64, image_mime_type=req.image_mime_type,
                graph_context=ctx.get("graph_context", ""),
                graph_facts=ctx.get("graph_facts", ""),
                active_goals=ctx.get("active_goals", ""),
                recent_insights=ctx.get("recent_insights", []),
                conflicted_facts=ctx.get("conflicted_facts", frozenset()),
                fact_saliences=ctx.get("fact_saliences", {}),
                last_session=last_session,
                intent=ctx.get("intent", "question"),
                query_emb=ctx.get("query_emb"),
                embed_status=ctx.get("embed_status", "ok"),
                model_calls=model_calls, pictures=ctx.get("pictures", []),
            ):
                if event["type"] == "picture_text":   # not for the page: saved with the message
                    user_msg.render_meta = {**said, "picture": {"text": event["text"]}}

                elif event["type"] == "token":
                    accumulated.append(event["content"])
                    yield f"data: {_json.dumps(event)}\n\n"

                elif event["type"] == "preamble_discard":
                    # tokens streamed live were pre-tool preamble — drop them so the
                    # persisted assistant message holds only the real final answer
                    accumulated.clear()
                    yield f"data: {_json.dumps(event)}\n\n"

                elif event["type"] == "status":
                    # behind-the-scenes pipeline step — append to the trace + forward
                    activity.append({k: v for k, v in event.items() if k != "type"})
                    yield f"data: {_json.dumps(event)}\n\n"

                elif event["type"] in ("tool_call", "tool_result", "ask_user", "confirm_write_memory", "confirm_calendar_write"):
                    if event["type"] == "tool_call":
                        tools_in_turn.append(event.get("name", ""))
                        if event.get("name") in ("read_file", "search_in_file"):
                            tool_file_ids.add(str((event.get("args") or {}).get("file_id", "")))
                    if event["type"] == "ask_user":
                        pending_question = event.get("question", "")
                    yield f"data: {_json.dumps(event)}\n\n"

                elif event["type"] == "done":
                    model_used    = event.get("model", "unknown")
                    cache_hit     = event.get("cache_hit", False)
                    fallback_used = event.get("fallback_used", False) or bool(choice_down)
                    event["fallback_used"] = fallback_used
                    full_response = "".join(accumulated)
                    # Compress tool-output regurgitation before persisting
                    persisted_content = compress_tool_dumps(full_response) or pending_question
                    drive_read    = event.get("drive_read", False)
                    drive_file_name = event.get("drive_file_name", "")
 
                    # Build provenance + grounding badge payload once, before the
                    # persist, so render_meta is stored on the message and reused
                    # for the done event (no double compute).
                    provenance  = _build_provenance(ctx)
                    files_read  = _files_read(ctx, tool_file_ids | db.info.get("files_searched", set()))
                    render_meta = _build_render_meta(ctx, provenance, files_read)

                    try:
                        pt, ct, tt, cost = _calculate_tokens_and_cost(event, ctx, req, full_response, model_used)

                        asst_msg = Message(
                            conversation_id=conv.id, role="assistant",
                            content=persisted_content, model=model_used,
                            prompt_tokens=pt, completion_tokens=ct,
                            total_tokens=tt, cost_usd=cost,
                            activity_trace=activity or None,
                            render_meta=render_meta,
                        )
                        db.add(asst_msg)
                        await db.commit()
                        turn_recorded = cost_saved = True
                        record_tokens(model_used, pt, ct, cost)

                        # Drive-read turns: write a REFERENCE, not the body, to avoid
                        # poisoning persistent memory with stale snapshots. The live
                        # tool is the only source of Drive content.
                        if drive_read:
                            _drive_ref = f"User viewed Drive file '{drive_file_name}' — content fetched live, not cached." if drive_file_name else "User viewed a Drive file — content fetched live, not cached."
                            asyncio.create_task(_embed_exchange(asst_msg.id, conv.id, req.message, _drive_ref))
                            from llm.graph_memory import extract_and_store as _graph_extract
                            asyncio.create_task(_graph_extract(current_user.id, req.message, _drive_ref))
                        else:
                            asyncio.create_task(_embed_exchange(asst_msg.id, conv.id, req.message, full_response))
                            from llm.graph_memory import extract_and_store as _graph_extract
                            asyncio.create_task(_graph_extract(current_user.id, req.message, full_response, files_read))

                        cnt       = await db.execute(select(func.count()).select_from(Message).where(Message.conversation_id == conv.id))
                        all_count = cnt.scalar_one()
                        # Over all chats: most people start a new one long before ten replies
                        asst_cnt  = await db.execute(select(func.count()).select_from(Message).join(Conversation, Message.conversation_id == Conversation.id).where(Conversation.user_id == current_user.id, Message.role == "assistant"))

                        if all_count == 2:
                            asyncio.create_task(_auto_title(conv.id, req.message))
                        asst_count = asst_cnt.scalar_one()

                        ctx_tokens = _estimate_tokens(
                            ctx["memory_sheet"], ctx["project_summary"], ctx["history_summary"],
                            *[m["content"] for m in ctx["history"]], req.message, full_response,
                        )
                        if not drive_read:
                            if ctx_tokens > 4000 or (all_count > 10 and all_count % 15 == 0):
                                asyncio.create_task(compress_history(conv.id))
                                asyncio.create_task(update_project_summary(current_user.id))
                            asyncio.create_task(update_memory(current_user.id, 3 if ctx_tokens > 3000 else 10))

                        # Enqueue background insight every 10 assistant messages
                        if asst_count % 10 == 0:
                            from core.arq_pool import get_arq_pool
                            pool = get_arq_pool()
                            if pool:
                                await pool.enqueue_job("generate_insight_job", current_user.id)

                        # Enqueue preference extraction every 50 assistant messages
                        from config import USE_REDIS
                        if USE_REDIS and asst_count > 0 and asst_count % 50 == 0:
                            try:
                                from core.redis_client import get_redis
                                redis = get_redis()
                                lock_key = f"pref_extract:running:{current_user.id}"
                                if not await redis.exists(lock_key):
                                    await redis.set(lock_key, "1", ex=300)
                                    pool = get_arq_pool()
                                    if pool:
                                        await pool.enqueue_job("extract_preferences_job", current_user.id)
                                    else:
                                        from llm.summarizer.preferences import extract_preferences
                                        async def _run_pref_inline(uid: int):
                                            from core.db import AsyncSessionLocal
                                            async with AsyncSessionLocal() as s:
                                                await extract_preferences(uid, s)
                                        asyncio.create_task(_run_pref_inline(current_user.id))
                            except Exception:
                                logger.warning("[preferences] Redis check skipped for user=%s", current_user.id)

                        # Enqueue behavior profile update every reply
                        from core.arq_pool import get_arq_pool
                        bpool = get_arq_pool()
                        if bpool:
                            await bpool.enqueue_job(
                                "update_behavior_profile_job",
                                current_user.id,
                                ctx.get("policy_used", "factual"),
                                req.message,
                                tools_in_turn,
                                model_used,
                            )

                        event["prompt_tokens"]     = pt
                        event["completion_tokens"] = ct
                        event["total_tokens"]      = tt
                        event["cost_usd"]          = round(cost, 8)

                    except Exception:
                        logger.exception("[chat/stream] db save failed rid=%s", rid)
                        await db.rollback()

                    # Proactive suggestion before closing stream
                    try:
                        suggestion = await _generate_proactive(req.message, full_response)
                        if suggestion:
                            yield f"data: {_json.dumps({'type': 'proactive', 'content': suggestion})}\n\n"
                    except Exception:
                        pass

                    # Reuse the provenance + render_meta built above for the persist.
                    event["provenance"]  = provenance
                    event["query_type"]   = render_meta["query_type"]
                    event["src_count"]    = render_meta["src_count"]
                    event["last_session"] = ctx.get("last_session", "")
                    # Reasoning-loop disclosure: grounding confidence +
                    # detected intent + the full pipeline trace, all on one event.
                    event["grounding"] = render_meta["grounding"]
                    event["intent"]    = ctx.get("intent", "question")
                    event["activity"]  = activity

                    event["conversation_id"] = conv_id_str
                    yield f"data: {_json.dumps(event)}\n\n"

                elif event["type"] == "error":
                    if accumulated:
                        status = "partial"
                        STREAM_INTERRUPTIONS.inc()
                    else:
                        status = "error"
                    if event.get("code") == "all_models_failed":
                        ALL_MODELS_FAILED.inc()
                    yield f"data: {_json.dumps(event)}\n\n"
                    await _persist_abort(event.get("message", "tool error"))

        except Exception:
            if accumulated:
                status = "partial"
                STREAM_INTERRUPTIONS.inc()
            else:
                status = "error"
            logger.exception("[chat/stream] failed rid=%s", rid)
            yield f"data: {_json.dumps({'type': 'error', 'message': 'Internal server error'})}\n\n"
            await _persist_abort("internal server error")

        finally:
            latency_ms = metrics.record_request_end(
                start=t_start, model=model_used, status=status,
                cache_hit=cache_hit, fallback_used=fallback_used,
            )
            REQUEST_LATENCY.observe(latency_ms / 1000)
            LATENCY.observe(latency_ms / 1000)
            REQUEST_COUNT.labels(status=status).inc()
            if status == "success" and model_used != "unknown":
                MODEL_USAGE.labels(model=model_used).inc()
                MODEL_LATENCY.labels(model=model_used).observe(latency_ms / 1000)

            # Counts a half-written answer too. Own session and task: the request's may be gone.
            uncounted = [c for c in (model_calls[:-1] if cost_saved else model_calls) if c["worked"]]
            if uncounted:
                await asyncio.shield(_in_background(_record_model_calls(user_id, uncounted)))

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
