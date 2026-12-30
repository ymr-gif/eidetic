"""Auto-promotion: move a role to a checked catalog model while its own is down, and back.

Off unless MODEL_AUTO_PROMOTE_ENABLED. effective_role_model() does no I/O: chats call it."""
import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone

import config
from llm import circuit_breaker
from llm.catalog import cache as catalog_cache
from llm.catalog import role_state
from llm.catalog import role_store
from llm.catalog import store
from llm.catalog.verify import probe_ttfb, verify_model
from observability import metrics

logger = logging.getLogger("catalog.promotion")

# When each base model was first seen back. Per process: a restart only restarts the wait.
_recovering_since: dict[str, float] = {}

# One refresh at a time. A Redis error lets it run: two at once only waste calls.
_REFRESH_LOCK_KEY = "catalog:refresh:lock"
_REFRESH_LOCK_TTL = 60


def _enabled() -> bool:
    return config.MODEL_AUTO_PROMOTE_ENABLED and config.LLM_BACKEND != "homeserver"


def effective_role_model(role: str) -> str:
    """The model id that serves `role` now. No I/O: call role_state.ensure_fresh() first
    for a fresh view."""
    base = config.MODELS[role]
    if not _enabled():
        return base
    override = role_state.get(role)
    if override and override.get("model_id"):
        return override["model_id"]
    return base


async def _write_system_audit(db, action: str, detail: dict) -> None:
    """`admin_id` cannot be null, so this goes under the first admin, marked actor=system.
    A missing admin or a failed write must not block the override."""
    try:
        from sqlalchemy import select
        from models import AdminAuditLog, User
        admin_id = (
            await db.execute(select(User.id).where(User.role == "admin").order_by(User.id).limit(1))
        ).scalar_one_or_none()
        if admin_id is None:
            logger.warning("[promotion] no admin user found — skipping audit row for %s", action)
            return
        db.add(AdminAuditLog(
            id=uuid.uuid4(), admin_id=admin_id, action=action,
            detail={**detail, "actor": "system"},
        ))
    except Exception:
        logger.warning("[promotion] audit write failed for action=%s", action, exc_info=True)


async def _acquire_refresh_lock() -> bool:
    if not config.USE_REDIS:
        return True
    try:
        from core.redis_client import get_redis
        return bool(await get_redis().set(_REFRESH_LOCK_KEY, "1", nx=True, ex=_REFRESH_LOCK_TTL))
    except Exception:
        logger.warning("[promotion] refresh lock acquire failed — proceeding without coordination", exc_info=True)
        return True  # a second refresh only wastes calls


async def _release_refresh_lock() -> None:
    if not config.USE_REDIS:
        return
    try:
        from core.redis_client import get_redis
        await get_redis().delete(_REFRESH_LOCK_KEY)
    except Exception:
        logger.warning("[promotion] refresh lock release failed", exc_info=True)


async def _refresh_stale_candidates(db, role: str, exclude_ids: set[str]) -> bool:
    """Re-check a few enabled models when none was checked recently enough to be promoted.
    True if at least one row was saved as live."""
    if not await _acquire_refresh_lock():
        logger.info("[promotion] role=%s refresh skipped — lock held elsewhere", role)
        return False
    try:
        stale = await role_store.list_refresh_candidates(
            db, exclude_ids=exclude_ids, limit=config.AUTO_PROMOTE_REFRESH_MAX,
        )
        if not stale:
            return False

        sem = asyncio.Semaphore(max(1, config.AUTO_PROMOTE_REFRESH_MAX))

        async def _refresh_one(row):
            ttfb_result = await probe_ttfb(row.id, sem)
            verify_result = await verify_model(row.id, sem)
            return row, ttfb_result, verify_result

        results = await asyncio.gather(*(_refresh_one(r) for r in stale))

        reconfirmed_count = 0
        for row, ttfb_result, verify_result in results:
            if verify_result.get("error") is not None:
                # The check broke: keep the row as it was.
                continue
            await store.upsert_scan_result(
                db, row.id, status="live", http_status=200, latency_ms=row.latency_ms,
                label=row.label,
                ttfb_ms=ttfb_result["ttfb_ms"], tool_ok=verify_result["tool_ok"],
                reasoning_leak=verify_result["reasoning_leak"],
                ttfb_fail_reason=ttfb_result["fail_reason"], verified=True,
            )
            reconfirmed_count += 1
        logger.info("[promotion] role=%s on-demand refresh: %d/%d row(s) reconfirmed live",
                    role, reconfirmed_count, len(stale))
        return reconfirmed_count > 0
    finally:
        await _release_refresh_lock()


async def _log_candidate_exclusions(db, role: str, exclude_ids: set[str]) -> None:
    """Log why models did not qualify. Never raises."""
    try:
        diagnostics = await role_store.diagnose_candidates(
            db, exclude_ids=exclude_ids,
            max_ttfb_ms=config.AUTO_PROMOTE_MAX_TTFB_MS,
            max_stale_min=config.AUTO_PROMOTE_MAX_STALE_MIN,
        )
        for model_id, reason in diagnostics:
            logger.info("[promotion] role=%s candidate excluded id=%s reason=%s", role, model_id, reason)
    except Exception:
        logger.warning("[promotion] role=%s candidate-exclusion diagnostics failed", role, exc_info=True)


async def consider_promotion(role: str) -> dict | None:
    """Promote `role` if its model has been down long enough. Returns the change, or None.
    Never raises: it runs in the background of a failing chat turn."""
    if not _enabled() or role not in config.MODELS:
        return None

    try:
        await role_state.ensure_fresh()
        current = effective_role_model(role)

        from core.db import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            existing = await role_store.get_role_override(db, role)
            if existing and existing.pinned:
                return None
            if existing and existing.promoted_at:
                elapsed_min = (datetime.now(timezone.utc) - existing.promoted_at).total_seconds() / 60
                if elapsed_min < config.AUTO_PROMOTE_COOLDOWN_MIN:
                    return None

            if not circuit_breaker.is_open(current):
                return None
            since = circuit_breaker.unhealthy_since(current)
            if since is None or (time.time() - since) < config.AUTO_PROMOTE_MIN_DOWN_SEC:
                return None

            exclude_ids = {current, config.MODEL_EMBEDDING}
            for other_role in config.MODELS:
                if other_role != role:
                    exclude_ids.add(effective_role_model(other_role))

            candidates = await role_store.list_promotion_candidates(
                db, exclude_ids=exclude_ids,
                max_ttfb_ms=config.AUTO_PROMOTE_MAX_TTFB_MS,
                max_stale_min=config.AUTO_PROMOTE_MAX_STALE_MIN,
            )
            if not candidates and await _refresh_stale_candidates(db, role, exclude_ids):
                # Commit now, or these checks are rolled back when nothing qualifies.
                await db.commit()
                await catalog_cache.publish()  # so other workers see the new rows
                candidates = await role_store.list_promotion_candidates(
                    db, exclude_ids=exclude_ids,
                    max_ttfb_ms=config.AUTO_PROMOTE_MAX_TTFB_MS,
                    max_stale_min=config.AUTO_PROMOTE_MAX_STALE_MIN,
                )
            if not candidates:
                logger.warning("[promotion] role=%s down since=%s — no eligible candidate, staying on %s",
                               role, since, current)
                await _log_candidate_exclusions(db, role, exclude_ids)
                metrics.record_auto_promotion(role, "no_candidate")
                return None

            winner = candidates[0]
            await role_store.set_role_override(
                db, role, model_id=winner.id, pinned=False, reason="auto",
                base_model_id=config.MODELS[role],
            )
            await _write_system_audit(db, "model_catalog.auto_promoted", {
                "role": role, "from": current, "to": winner.id, "ttfb_ms": winner.ttfb_ms,
            })
            await db.commit()

        await role_state.publish()
        metrics.record_auto_promotion(role, "promote")
        logger.warning("[promotion] role=%s promoted %s -> %s (ttfb_ms=%s)", role, current, winner.id, winner.ttfb_ms)
        return {"role": role, "from": current, "to": winner.id}
    except Exception:
        logger.warning("[promotion] consider_promotion failed role=%s", role, exc_info=True)
        return None


async def consider_revert(role: str) -> dict | None:
    """Undo an automatic override when the base model is back or the setting changed.
    Never raises."""
    if not _enabled() or not config.AUTO_PROMOTE_AUTO_REVERT or role not in config.MODELS:
        return None

    try:
        from core.db import AsyncSessionLocal
        outcome: dict | None = None  # used after the session closes

        async with AsyncSessionLocal() as db:
            override = await role_store.get_role_override(db, role)
            if override is None or override.model_id == override.base_model_id:
                _recovering_since.pop(role, None)
                return None

            current_base = config.MODELS[role]

            if current_base != override.base_model_id:
                # A changed base model in the settings replaces an automatic choice,
                # and the old base may never come back.
                if override.pinned:
                    # A pinned choice stays until an admin changes it.
                    _recovering_since.pop(role, None)
                    return None
                old_model, old_base = override.model_id, override.base_model_id
                await role_store.clear_role_override(db, role)
                await _write_system_audit(db, "model_catalog.override_released_base_changed", {
                    "role": role, "released_model": old_model,
                    "old_base": old_base, "new_base": current_base,
                })
                await db.commit()
                outcome = {"kind": "released", "released": old_model,
                           "old_base": old_base, "new_base": current_base}
            else:
                if override.pinned:
                    _recovering_since.pop(role, None)
                    return None

                await catalog_cache.ensure_fresh()
                if not catalog_cache.is_available(current_base):
                    _recovering_since.pop(role, None)
                    return None

                now = time.monotonic()
                started = _recovering_since.setdefault(role, now)
                if (now - started) < config.AUTO_PROMOTE_RECOVER_MIN * 60:
                    return None

                promoted_from = override.model_id
                await role_store.clear_role_override(db, role)
                await _write_system_audit(db, "model_catalog.auto_reverted", {
                    "role": role, "from": promoted_from, "to": current_base,
                })
                await db.commit()
                outcome = {"kind": "reverted", "from": promoted_from, "to": current_base}

        _recovering_since.pop(role, None)
        await role_state.publish()
        if outcome["kind"] == "released":
            metrics.record_auto_promotion(role, "released_base_changed")
            logger.warning(
                "[promotion] role=%s .env base changed (%s -> %s) — releasing auto override %s",
                role, outcome["old_base"], outcome["new_base"], outcome["released"],
            )
            return {"role": role, "released": outcome["released"],
                    "old_base": outcome["old_base"], "new_base": outcome["new_base"]}
        metrics.record_auto_promotion(role, "revert")
        logger.warning("[promotion] role=%s auto-reverted %s -> %s", role, outcome["from"], outcome["to"])
        return {"role": role, "from": outcome["from"], "to": outcome["to"]}
    except Exception:
        logger.warning("[promotion] consider_revert failed role=%s", role, exc_info=True)
        return None


async def check_promotion_for_failed_model(model_id: str) -> None:
    """Try promotion for every role served by `model_id` (roles can share one).
    Never raises."""
    if not _enabled():
        return
    for role in config.MODELS:
        if effective_role_model(role) == model_id:
            await consider_promotion(role)


async def check_reverts() -> None:
    """Run consider_revert for each role, from the scheduler's 5-minute sync. Never raises."""
    if not _enabled():
        return
    for role in config.MODELS:
        try:
            await consider_revert(role)
        except Exception:
            # One role's failure must not skip the rest.
            logger.warning("[promotion] check_reverts: role=%s raised unexpectedly", role, exc_info=True)


async def set_manual_override(db, role: str, model_id: str, *, reason: str = "manual") -> dict:
    """An admin's choice, always pinned. The caller has checked that `model_id` exists."""
    await role_store.set_role_override(
        db, role, model_id=model_id, pinned=True, reason=reason, base_model_id=config.MODELS[role],
    )
    return {"role": role, "model_id": model_id, "pinned": True}


async def set_role_pin(db, role: str, pinned: bool) -> dict:
    """Change only the pin. Pinning a role with no override pins its base model."""
    existing = await role_store.get_role_override(db, role)
    if existing is not None:
        existing.pinned = pinned
        return {"role": role, "model_id": existing.model_id, "pinned": pinned}
    if pinned:
        base = config.MODELS[role]
        await role_store.set_role_override(
            db, role, model_id=base, pinned=True, reason="manual_pin_base", base_model_id=base,
        )
        return {"role": role, "model_id": base, "pinned": True}
    return {"role": role, "model_id": config.MODELS[role], "pinned": False}


async def clear_manual_override(db, role: str) -> None:
    """Remove the override: back to the base model, open to auto-promotion again."""
    await role_store.clear_role_override(db, role)


def promotion_status_events(fallback_chain: list[str]) -> list[dict]:
    """A status line for each auto-promoted model in this turn's chain, so a swap is never
    silent. No I/O: safe inside the SSE generator."""
    if not _enabled():
        return []
    events = []
    for role, base in config.MODELS.items():
        override = role_state.get(role)
        if not override or override.get("reason") != "auto":
            continue
        effective_id = override.get("model_id")
        if not effective_id or effective_id == base or effective_id not in fallback_chain:
            continue
        entry = catalog_cache.get_entry(effective_id) or {}
        from llm.catalog.labels import derive_label
        label = entry.get("label") or derive_label(effective_id)
        events.append({
            "type": "status", "stage": "route", "level": "info",
            "detail": f"{role} is temporarily served by {label} (auto — {base} unavailable)",
        })
    return events
