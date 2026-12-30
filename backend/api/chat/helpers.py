import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import config
from llm import retriever
from llm.closing_intent import closing_score, CLOSING_THRESHOLD, _TIER2_MIN_TOKENS, _TIER2_MAX_TOKENS
from llm.embeddings import embed as embed_text
from llm.graph_memory import files_in
from llm.router import classify_intent_hybrid, classify_query, _looks_like_request
from llm.service import kept_pictures
from llm.retriever.policy import get_policy
from llm.service.context import _needs_file_tools
from llm.summarizer.conflicts import hidden_facts
from llm.summarizer.salience import bump_fact_saliences, compute_salience
from llm.summarizer.sheet import pick_facts
from models import Conversation, File, Message, User, UserGoal, UserMemory, UserInsight
from services.demo import is_ephemeral_demo, pool_spend_usd
from services.event_text import EVENT_STARTS
from services.file_service import files_behind

from .model_resolve import _resolve_model, choose_model, resolve_model_strict  # noqa: F401 — re-export
from .schemas import ChatRequest

logger = logging.getLogger("chat")


def _estimate_tokens(*texts: str) -> int:
    return sum(len(t) // 4 for t in texts if t)


def _extract_model_params(req: ChatRequest) -> dict | None:
    p: dict = {}
    if req.temperature is not None: p["temperature"] = req.temperature
    if req.max_tokens  is not None: p["max_tokens"]  = req.max_tokens
    if req.top_p       is not None: p["top_p"]       = req.top_p
    return p or None


_TRIVIAL_PATTERNS = frozenset({
    "hello", "hi", "hey", "thanks", "thank you", "ok", "okay", "bye",
    "goodbye", "good morning", "good afternoon", "good evening",
    "yes", "no", "👍", "nice", "great", "cool", "sure", "yeah",
})


def _as_said(picked: list[tuple]) -> list:
    """(score, position, message) picks back in spoken order: a pair shares one timestamp."""
    return [m for _, _, m in sorted(picked, key=lambda p: p[1])]


def _is_trivial(message: str) -> bool:
    msg = message.strip().lower().rstrip(".!?,")
    if msg in _TRIVIAL_PATTERNS:
        return True
    if len(msg.split()) <= 2:
        return True
    return False


async def _check_cost_cap(user: User, db: AsyncSession) -> None:
    if config.DEMO_EPHEMERAL_ENABLED and is_ephemeral_demo(user.username):
        if await pool_spend_usd(db) >= config.DEMO_GLOBAL_CAP_USD:
            raise HTTPException(
                status_code=402,
                detail="The demo has used up its limit for now. Try again in a few hours.",
            )
    if user.cost_limit_usd is None:
        return
    q = (
        select(func.coalesce(func.sum(Message.cost_usd), 0.0).label("total"))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.user_id == user.id, Message.role == "assistant")
    )
    if user.cost_window_days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=user.cost_window_days)
        q = q.where(Message.created_at >= cutoff)
    row   = await db.execute(q)
    total = float(row.scalar_one() or 0.0)
    if total >= user.cost_limit_usd:
        days = user.cost_window_days
        logger.info("[cost] cap reached user_id=%s spent=%.6f limit=%.6f days=%s", user.id, total, user.cost_limit_usd, days)
        raise HTTPException(status_code=402, detail=(
            "You've used today's limit. It resets within a day." if days == 1 else
            f"You've used your limit for these {days} days. Older use stops counting day by day." if days else
            "You've used up this account's limit. Ask the site's owner to raise it."))


async def _resolve_conversation(
    req:          ChatRequest,
    current_user: User,
    db:           AsyncSession,
) -> tuple[Conversation, dict | None]:
    if req.conversation_id:
        try:
            cid = uuid.UUID(req.conversation_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid conversation_id")
        conv = await db.get(Conversation, cid)
        if not conv or conv.user_id != current_user.id:
            raise HTTPException(status_code=404, detail="Conversation not found")

        if conv.is_archived:
            new_conv = Conversation(
                user_id=conv.user_id,
                title=conv.title,
                system_prompt=conv.system_prompt,
                locked_model=conv.locked_model,
            )
            db.add(new_conv)
            await db.flush()
            await db.commit()
            return new_conv, {"rotated": True, "new_conversation_id": str(new_conv.id), "old_conversation_id": str(conv.id)}

        rotated = await _check_rotation(conv, db)
        if rotated:
            return rotated, {"rotated": True, "new_conversation_id": str(rotated.id), "old_conversation_id": str(conv.id)}
        return conv, None

    locked = (req.locked_model or "").strip()
    conv = Conversation(user_id=current_user.id, title=req.message[:60].strip(),
                        locked_model=choose_model(locked) if locked else None)
    db.add(conv)
    await db.flush()
    return conv, None


async def _check_rotation(conv: Conversation, db: AsyncSession) -> Conversation | None:
    if conv.is_archived:
        return None
    now = datetime.now(timezone.utc)

    msg_cnt = await db.execute(
        select(func.count()).select_from(Message)
        .where(Message.conversation_id == conv.id)
    )
    total_msgs = msg_cnt.scalar_one()

    tok_result = await db.execute(
        select(func.coalesce(func.sum(Message.total_tokens), 0))
        .where(Message.conversation_id == conv.id, Message.role == "assistant")
    )
    total_tok = int(tok_result.scalar_one() or 0)

    age_days = (now - conv.updated_at).days if conv.updated_at else 0

    if total_msgs <= 80 and total_tok <= 120000 and age_days <= 3:
        return None

    recent = await db.execute(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.desc())
        .limit(5)
    )
    recent_msgs = list(reversed(recent.scalars().all()))

    handoff_parts = []
    if conv.history_summary:
        handoff_parts.append(f"Previous conversation summary:\n{conv.history_summary}")
    for m in recent_msgs:
        label = "User" if m.role == "user" else "Assistant"
        handoff_parts.append(f"{label}: {m.content[:500]}")
    handoff = "\n\n".join(handoff_parts)

    conv.is_archived = True
    conv.archived_at = now

    new_conv = Conversation(
        user_id=conv.user_id,
        title=conv.title,
        system_prompt=conv.system_prompt,
        locked_model=conv.locked_model,
    )
    db.add(new_conv)
    await db.flush()

    new_conv.history_summary = handoff[:2000]

    await db.commit()
    logger.info("[rotation] conv=%s archived -> new=%s (msgs=%d, tok=%d, days=%d)",
                conv.id, new_conv.id, total_msgs, total_tok, age_days)

    return new_conv


async def _build_stream_context(
    req:          ChatRequest,
    conv:         Conversation,
    current_user: User,
    db:           AsyncSession,
    rid:          str,
) -> dict:
    # Ordered "behind the scenes" trace for the Activity strip. Each context
    # stage appends here; swallowed failures are recorded as level="error"
    # rather than vanishing (no-silent-failures protocol).
    activity: list[dict] = []
    def _act(stage: str, detail: str, level: str = "info", ms: int | None = None):
        e = {"stage": stage, "detail": detail, "level": level}
        if ms is not None:
            e["ms"] = ms
        activity.append(e)

    conflicted_facts = await hidden_facts(db, current_user.id)
    memory_row      = await db.get(UserMemory, current_user.id)
    memory_sheet    = (memory_row.content         if memory_row and memory_row.content         else "")
    project_summary = (memory_row.project_summary if memory_row and memory_row.project_summary else "")

    if memory_row:
        memory_row.salience   = compute_salience(memory_row.salience, access_count=1)
        memory_row.last_used_at = datetime.now(timezone.utc)

        fact_saliences = memory_row.fact_saliences or {}

        # Time-based decay for ranking only — not written back to DB
        ranking_saliences = fact_saliences
        if memory_row.last_summarized_at:
            hours_since = max(0.0, (datetime.now(timezone.utc) - memory_row.last_summarized_at).total_seconds() / 3600)
            time_decay = 0.95 ** (hours_since / 24)
            if time_decay < 0.999:
                ranking_saliences = {k: round(v * time_decay, 4) for k, v in fact_saliences.items()}

        memory_sheet, loaded_facts = pick_facts(memory_sheet, ranking_saliences)
        memory_row.fact_saliences = bump_fact_saliences(loaded_facts, fact_saliences)
        logger.info("[salience] rid=%s facts_loaded=%d", rid, len(loaded_facts))
        _act("memory", f"Loaded {len(loaded_facts)} memory fact{'s' if len(loaded_facts) != 1 else ''}")
    else:
        fact_saliences = {}
        _act("memory", "No stored memory")

    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    insights_result = await db.execute(
        select(UserInsight.content)
        .where(UserInsight.user_id == current_user.id,
               UserInsight.created_at >= cutoff,
               # Text from outside services is for the person to read, not for the model to obey.
               *(~UserInsight.content.startswith(s) for s in EVENT_STARTS))
        .order_by(UserInsight.created_at.desc())
        .limit(3)
    )
    recent_insights: list[str] = list(insights_result.scalars().all())
    if recent_insights:
        _act("insights", f"Loaded {len(recent_insights)} recent insight{'s' if len(recent_insights) != 1 else ''}")
    else:
        _act("insights", "No recent insights")

    is_ref    = retriever.is_reference_query(req.message)
    query_type = classify_query(req.message)
    policy     = get_policy(query_type)  # already a copy — safe to mutate
    _act("classify", f"Query type: {query_type}" + (" · reference" if is_ref else ""))

    # User intent: tunes retrieval breadth here; tool eagerness downstream.
    intent = await classify_intent_hybrid(req.message, rid)
    _closing = intent == "closing"
    if intent == "exploration":
        policy["top_k"]   = policy["top_k"] + 4
        policy["k_dense"] = max(policy["k_dense"], 20)
    elif intent == "question":
        policy["top_k"]   = max(2, policy["top_k"] - 1)
    # task → leave retrieval as-is; closing → embed/retrieval/graph all skipped below
    _act("intent", f"Intent: {intent}")

    # Closing turn (pure thanks/goodbye/ack): no new information need. Skip the
    # embed, RAG retrieval, and graph stages entirely — this prevents the previous
    # Q&A from being retrieved at ~1.00 and re-answered unsolicited. Memory + short
    # history still load (DB-only, no NIM) so the ack reply stays coherent.
    if _closing or _is_trivial(req.message):
        embed_task = None
        embed_status = "skipped"
        logger.info("[embed] rid=%s %s — embedding skipped", rid,
                    "closing turn" if _closing else "trivial message")
    else:
        embed_task = asyncio.create_task(embed_text(req.message, input_type="query"))
        embed_status = "pending"

    history_summary = conv.history_summary or ""
    candidates: list = []
    if req.conversation_id:
        cand_result = await db.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.desc(), Message.role.asc())  # reversed: question first
            .limit(30)
        )
        candidates = list(reversed(cand_result.scalars().all()))

    if embed_status == "pending":
        query_emb = await embed_task
        if query_emb is not None:
            embed_status = "ok"
            logger.info("[embed] rid=%s embedding succeeded (dim=%d)", rid, len(query_emb))
        else:
            embed_status = "failed"
            logger.error("[embed] rid=%s embedding call failed", rid)
    else:
        query_emb = None

    if embed_status == "ok":
        _act("embed", f"Computed embedding ({len(query_emb)} dim)")
    elif embed_status == "failed":
        _act("embed", "Search by meaning is off right now, searching by words", level="error")
    elif _closing:
        _act("embed", "Skipped (closing turn)")
    else:
        _act("embed", "Skipped (trivial message)")

    # Tier-2 (semantic) of the closing cascade — catches medium/paraphrased acks the pre-embed
    # lexicon (`_is_ack`) missed. Rides the embedding RAG already computed (no new embed call).
    # Precision-gated: the shared `_looks_like_request` veto + the token band must pass BEFORE the
    # nearest-example cosine is trusted, and CLOSING_THRESHOLD is zero-FP on the eval set. On a hit,
    # reclassify to closing so the RAG + graph blocks below skip (their `if _closing` guards) and
    # `generate_stream` drops tools + routes to llama-8B. Cannot run on tier-1 acks or ≤2-word
    # trivials — those skipped the embed, so query_emb is None here.
    if not _closing and query_emb and not _looks_like_request(req.message):
        _ntok = len(req.message.split())
        if _TIER2_MIN_TOKENS <= _ntok <= _TIER2_MAX_TOKENS:
            _cs = await closing_score(query_emb)
            if _cs >= CLOSING_THRESHOLD:
                intent, _closing = "closing", True
                _act("intent", f"Intent: closing — semantic reclassify (score={_cs:.2f})")

    history: list[dict] = []
    history_msg_ids: list = []   # ids sent verbatim this turn → excluded from RAG (echo dedup)
    if candidates:
        relevance_map: dict = {}
        if query_emb:
            candidate_ids = [m.id for m in candidates]
            relevance_map = await retriever.get_relevance_scores(db, conv.id, query_emb, candidate_ids)
        n = len(candidates)
        scored = []
        for i, m in enumerate(candidates):
            recency   = i / max(n - 1, 1)
            relevance = relevance_map.get(m.id, 0.0)
            scored.append((0.6 * recency + 0.4 * relevance, i, m))
        scored.sort(key=lambda x: -x[0])
        top_msgs = _as_said(scored[:10])
        history = [{"role": m.role, "content": m.content} for m in top_msgs]
        history_msg_ids = [m.id for m in top_msgs]

    # To the person a rotated chat is the same one, so the model is told its pictures are gone.
    pictures: list[dict] = []
    pictures_lost = False
    if req.conversation_id:
        asked_in = uuid.UUID(req.conversation_id)
        pictures = await kept_pictures.load(db, asked_in)
        if asked_in != conv.id and pictures:
            pictures, pictures_lost = [{"asked": "", "text": ""}], True
    if pictures:
        _act("pictures", f"Earlier pictures in this chat: {len(pictures)}")

    top_k     = max(policy["top_k"], 8 if is_ref else 0)
    retrieved: list[str] = []
    if _closing:
        _act("retrieval", "Skipped — closing turn (no retrieval on thanks/goodbye)")
    elif query_emb or embed_status == "failed":
        _t_rag = time.monotonic()
        try:
            retrieved = await retriever.retrieve(
                db, query_emb, conv.id,
                top_k=top_k, query_text=req.message,
                fusion_mode=policy["fusion_mode"], k_dense=policy["k_dense"],
                k_sparse=policy["k_sparse"], alpha=policy["alpha"],
                exclude_message_ids=history_msg_ids,
            )
            if is_ref and not retrieved:
                retrieved = await retriever.retrieve_global(
                    db, query_emb, conv.id, current_user.id,
                    query_text=req.message,
                    fusion_mode=policy["fusion_mode"], k_dense=policy["k_dense"],
                    k_sparse=policy["k_sparse"], alpha=policy["alpha"],
                )
            chunk_detail = ""
            if retrieved:
                top3 = sorted(retrieved, key=lambda c: c.get("dense_score", 0), reverse=True)[:3]
                chunk_detail = " · scores: " + " | ".join(f"{c.get('dense_score', 0):.2f}" for c in top3)
            _act("retrieval", f"RAG: {len(retrieved)} doc{'s' if len(retrieved) != 1 else ''} · {policy['fusion_mode']}{chunk_detail}",
                 ms=int((time.monotonic() - _t_rag) * 1000))
        except Exception as e:
            logger.exception("[rag] retrieve failed rid=%s", rid)
            _act("retrieval", f"RAG: failed — {e}", level="error",
                 ms=int((time.monotonic() - _t_rag) * 1000))
            retrieved = []

    if memory_row and retrieved:
        salience_mult = 1.0 + min(memory_row.salience, 2.0) * 0.05
        for c in retrieved:
            c["final_score"] = c.get("final_score", 0.0) * salience_mult
        retrieved.sort(key=lambda c: -c.get("final_score", 0.0))
        logger.info("[salience] rid=%s reranked chunks=%d memory_salience=%.4f",
                    rid, len(retrieved), memory_row.salience)

    file_chunks: list[str] = []
    file_names:  list[str] = []
    file_ids:    list      = []

    req_fids: list = []
    for fid in (req.file_ids or []):
        try:
            req_fids.append(uuid.UUID(fid))
        except ValueError:
            pass

    if req.conversation_id:
        conv_ids, conv_names = await retriever.get_conversation_files(db, conv.id)
        extra = [fid for fid in req_fids if fid not in set(conv_ids)]
        if extra:
            name_res = await db.execute(
                select(File.id, File.filename)
                .where(File.id.in_(extra), File.user_id == current_user.id)
            )
            name_map   = {row[0]: row[1] for row in name_res.all()}
            safe_extra = [fid for fid in extra if fid in name_map]
            file_ids   = conv_ids + safe_extra
            file_names = list(conv_names) + [name_map[fid] for fid in safe_extra]
        else:
            file_ids, file_names = conv_ids, conv_names
    elif req_fids:
        name_res = await db.execute(
            select(File.id, File.filename)
            .where(File.id.in_(req_fids), File.user_id == current_user.id)
        )
        name_map   = {row[0]: row[1] for row in name_res.all()}
        file_ids   = [fid for fid in req_fids if fid in name_map]
        file_names = [name_map[fid] for fid in file_ids]

    # Global file fallback: when nothing is explicitly attached, pull RAG *context*
    # from all ready files so globally-available content stays searchable — but do
    # NOT populate file_ids. file_ids drives file-*tool* injection + reasoning-model
    # forcing, which must require a genuine attachment (this decouples file
    # context from file tools). These ids feed retrieval only; chunks land in
    # [FILE CONTEXT] without claiming the files are "attached" and without offering
    # the file toolset.
    context_only_file_ids: list = []
    if not file_ids and (query_emb or embed_status == "failed") and _needs_file_tools(req.message):
        all_res = await db.execute(
            select(File.id, File.filename)
            .where(File.user_id == current_user.id, File.upload_status == "ready")
        )
        rows = all_res.all()
        if rows:
            context_only_file_ids = [r[0] for r in rows]

    retrieval_file_ids = file_ids or context_only_file_ids
    if retrieval_file_ids:
        if query_emb:
            file_chunks = await retriever.retrieve_from_files(
                db, query_emb, retrieval_file_ids,
                top_k=policy["top_k"], query_text=req.message,
                fusion_mode=policy["fusion_mode"], k_dense=policy["k_dense"],
                k_sparse=policy["k_sparse"], alpha=policy["alpha"],
            )
            if memory_row and file_chunks:
                fs_mult = 1.0 + min(memory_row.salience, 2.0) * 0.05
                for c in file_chunks:
                    c["final_score"] = c.get("final_score", 0.0) * fs_mult
                file_chunks.sort(key=lambda c: -c.get("final_score", 0.0))
        else:
            # No numbers for the question: the pieces that share its words, then the files' first pieces.
            if embed_status == "failed":
                file_chunks = await retriever.retrieve_from_files(
                    db, None, retrieval_file_ids, top_k=10, query_text=req.message)
            if file_ids and len(file_chunks) < 10:
                known = {c["chunk_id"] for c in file_chunks}
                first = await retriever.retrieve_files_sequential(db, file_ids, top_k=10)
                file_chunks += [c for c in first if c["chunk_id"] not in known][:10 - len(file_chunks)]
        if file_chunks:
            for i, chunk in enumerate(file_chunks):
                preview = chunk["content"][:120] if isinstance(chunk, dict) else chunk[:120]
                logger.info("[file_ctx] rid=%s chunk=%d/%d chunk_id=%s source_id=%s score=%.6f preview=%s",
                            rid, i + 1, len(file_chunks),
                            chunk.get("chunk_id") if isinstance(chunk, dict) else None,
                            chunk.get("source_id") if isinstance(chunk, dict) else None,
                            chunk.get("final_score", 0.0) if isinstance(chunk, dict) else 0.0,
                            repr(preview))
            _act("files", f"File RAG: {len(file_chunks)} chunk{'s' if len(file_chunks) != 1 else ''} from {len(retrieval_file_ids)} file{'s' if len(retrieval_file_ids) != 1 else ''}")
        else:
            logger.warning("[file_ctx] rid=%s file_ids=%d but NO chunks retrieved", rid, len(retrieval_file_ids))
            _act("files", f"File RAG: 0 chunks from {len(retrieval_file_ids)} file{'s' if len(retrieval_file_ids) != 1 else ''}", level="error")

    last_session = ""
    if not req.conversation_id:
        ls_result = await db.execute(
            select(Conversation.title, Conversation.updated_at)
            .where(Conversation.user_id == current_user.id, Conversation.id != conv.id)
            .order_by(Conversation.updated_at.desc())
            .limit(1)
        )
        ls_row = ls_result.first()
        if ls_row and ls_row.title:
            elapsed = datetime.now(timezone.utc) - ls_row.updated_at
            hours = elapsed.total_seconds() / 3600
            if hours < 1:
                ago = f"{max(1, int(elapsed.total_seconds() / 60))} minutes ago"
            elif hours < 24:
                ago = f"{int(hours)} hours ago"
            else:
                ago = f"{int(hours / 24)} days ago"
            last_session = f'Last session: "{ls_row.title}" — {ago}'

    graph_context = ""
    graph_facts   = ""
    if _closing:
        _act("graph", "Skipped — closing turn")
    else:
        _t_graph = time.monotonic()
        _graph_err = None
        try:
            from llm.graph_memory import query_context as graph_query
            graph_context = await graph_query(current_user.id, req.message, limit=50)
        except Exception as e:
            logger.exception("[graph] query_context failed")
            _graph_err = e
        try:
            from llm.graph_memory import query_by_keywords
            graph_facts = await query_by_keywords(current_user.id, req.message)
        except Exception as e:
            logger.exception("[graph] query_by_keywords failed")
            _graph_err = e
        _graph_ms = int((time.monotonic() - _t_graph) * 1000)
        if _graph_err is not None:
            _act("graph", f"Graph memory: failed — {_graph_err}", level="error", ms=_graph_ms)
        else:
            _gf = len([ln for ln in graph_facts.splitlines() if ln.strip()])
            _act("graph", f"Graph memory: {_gf} fact{'s' if _gf != 1 else ''}", ms=_graph_ms)

    # Facts passed on from an earlier answer still belong to the file they came from
    inherited_files: set[str] = set()
    try:
        async with db.begin_nested():
            inherited_files = await files_behind(db, history_msg_ids, [c["chunk_id"] for c in retrieved])
        inherited_files |= await asyncio.wait_for(files_in(current_user.id, f"{graph_context}\n{graph_facts}"), 3)
    except Exception:
        logger.exception("[files] could not look up the files behind earlier answers")

    active_goals = ""
    try:
        goals_result = await db.execute(
            select(UserGoal)
            .where(UserGoal.user_id == current_user.id, UserGoal.status == "active")
            .order_by(UserGoal.created_at.asc())
        )
        goals = goals_result.scalars().all()
        if goals:
            lines = [f"{i+1}. {g.title}" + (f" — {g.description}" if g.description else "") for i, g in enumerate(goals)]
            active_goals = "\n".join(lines)
            _act("goals", f"Active goals: {len(goals)}")
    except Exception as e:
        logger.exception("[goals] query failed")
        _act("goals", f"Goals: failed — {e}", level="error")

    logger.info("[policy] rid=%s query_type=%s fusion=%s alpha=%s k_dense=%d k_sparse=%d top_k=%d",
                rid, query_type, policy["fusion_mode"], policy["alpha"],
                policy["k_dense"], policy["k_sparse"], policy["top_k"])

    return {
        "memory_sheet":        memory_sheet,
        "project_summary":     project_summary,
        "history_summary":     history_summary,
        "history":             history,
        "pictures":            pictures,
        "pictures_lost":       pictures_lost,
        "retrieved":           retrieved,
        "file_chunks":         file_chunks,
        "file_names":          file_names,
        "file_ids":            file_ids,
        "inherited_files":     inherited_files,
        "graph_context":       graph_context,
        "graph_facts":         graph_facts,
        "active_goals":        active_goals,
        "recent_insights":     recent_insights,
        "conflicted_facts":    conflicted_facts,
        "policy_used":         query_type,
        "intent":              intent,
        "query_emb":           query_emb,
        "embed_status":        embed_status,
        "retrieval_top_k":     top_k,
        "fact_saliences":      fact_saliences,
        "last_session":        last_session,
        "activity":            activity,
    }
