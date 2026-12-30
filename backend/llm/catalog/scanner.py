"""Which NVIDIA models answer. Two checks:

  full   every chat model on the key, once a week (llm/catalog/schedule.py) or by Rescan
  small  only the models in use (llm/catalog/in_use.py), every few hours, because
         NVIDIA also retires models in the middle of a week

`run_scan()`:
  1. Full: GET /v1/models, chat candidates only (llm.catalog.labels.is_chat_candidate).
     Raw httpx, never through the per-model circuit breaker or Prometheus metrics:
     this is maintenance traffic.
  2. Ask each one. "live" needs readable text, not only HTTP 200 — see _probe_one.
     Calls start CATALOG_CHECK_GAP seconds apart, because live chat shares the key's limits.
     What failed in a way that may pass is asked once more at the end.
  3. Upsert one model_catalog row per model (llm.catalog.store). Full: mark any
     previously-seen id absent from this listing as delisted.
  4. Publish the refreshed snapshot (llm.catalog.cache.publish), record what was found,
     and tell the admins about a model in use that stopped (llm.catalog.stopped).

A check in which nothing answered says more about the connection than about the models.
It writes nothing, and the schedule tries again later.

No-ops in homeserver mode (there is no catalog there). One check at a time: a Redis NX
lock that each call renews, so a killed worker blocks the next check for minutes only.
POST /admin/models/rescan surfaces a held lock as 409.

Never holds a DB session across the network calls.
"""
import asyncio
import json
import logging
import time
from datetime import datetime, timezone

import httpx

import config
from core.db import AsyncSessionLocal
from llm.endpoint import _probe_url
from llm.catalog import cache as catalog_cache
from llm.catalog import picture_check, stopped
from llm.catalog.in_use import models_in_use, worth_another_look
from llm.catalog.labels import derive_label, is_chat_candidate
from llm.catalog.store import list_rows, mark_delisted, upsert_scan_result
from llm.catalog.verify import TTFB_FAIL_RATE_LIMITED, TTFB_FAIL_TIMEOUT, probe_ttfb, verify_model

logger = logging.getLogger("catalog.scanner")

_LOCK_KEY = "catalog:scan:lock"
_LOCK_TTL = 240     # longer than one call can take
_META_KEY = {"full": "catalog:check:full", "small": "catalog:check:small"}
_TRY_KEY  = "catalog:check:last_try"
_PAUSE_S  = 30      # after a "too many requests"

# Sentinel: "leave the row exactly as it is" (429 — a rate-limit response says
# nothing about whether the model is actually live).
_KEEP_PRIOR_STATUS = "__keep__"

_kept_here: dict[str, str] = {}  # stands in for Redis when USE_REDIS is off


class _Gate:
    """Takes the place of a semaphore: also spaces out the starts, and renews the lock."""

    def __init__(self):
        self._sem  = asyncio.Semaphore(max(1, config.CATALOG_PROBE_CONCURRENCY))
        self._turn = asyncio.Lock()
        self._next = 0.0

    def pause(self) -> None:
        self._next = max(self._next, time.monotonic() + _PAUSE_S)

    async def __aenter__(self):
        await self._sem.acquire()
        try:
            async with self._turn:
                while (wait := self._next - time.monotonic()) > 0:
                    await asyncio.sleep(wait)
                self._next = time.monotonic() + config.CATALOG_CHECK_GAP
            await _renew_lock()
        except BaseException:
            self._sem.release()
            raise

    async def __aexit__(self, *_):
        self._sem.release()
        return False


def _auth_headers() -> dict:
    """Mirrors llm/nim.py's `_auth_headers` for the NIM endpoint (no failover
    primary here — the catalog only ever describes the NIM catalog)."""
    headers = {"Content-Type": "application/json"}
    if config.NVIDIA_API_KEY:
        headers["Authorization"] = f"Bearer {config.NVIDIA_API_KEY}"
    return headers


async def _list_models() -> list[str]:
    import llm.client as llm_client
    if llm_client.client is None:
        return []
    url = _probe_url(config.NIM_URL)
    resp = await llm_client.client.get(url, headers=_auth_headers(), timeout=config.CATALOG_PROBE_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    return [row.get("id") for row in data.get("data", []) if row.get("id")]


async def _first_call(model_id: str, gate) -> dict:
    """One raw-httpx 1-token call: is there anything at this id at all."""
    import llm.client as llm_client
    base = {"id": model_id, "http_status": None, "reasoning": None, "ttfb_ms": None, "tool_ok": None,
            "reasoning_leak": None, "ttfb_fail_reason": None, "verified": False}
    async with gate:
        t0 = time.monotonic()
        try:
            resp = await llm_client.client.post(
                config.NIM_URL,
                headers=_auth_headers(),
                json={"model": model_id, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1},
                timeout=config.CATALOG_PROBE_TIMEOUT,
            )
        except Exception as e:
            timed_out = isinstance(e, httpx.TimeoutException)
            if not timed_out:
                logger.warning("[catalog.scanner] probe error model=%s err=%s", model_id, e)
            return {**base, "status": "timeout" if timed_out else "error",
                    "latency_ms": int((time.monotonic() - t0) * 1000)}

    base.update(http_status=resp.status_code, latency_ms=int((time.monotonic() - t0) * 1000))
    if resp.status_code != 200:
        status = {404: "not_found", 410: "gone", 429: _KEEP_PRIOR_STATUS}.get(resp.status_code, "error")
        return {**base, "status": status}
    try:
        message = resp.json()["choices"][0].get("message", {})
        content = message.get("content")
        base["reasoning"] = bool(message.get("reasoning_content") or message.get("reasoning")) \
            and not (isinstance(content, str) and content.strip())
    except Exception:
        pass
    return {**base, "status": "live"}


async def _probe_one(model_id: str, gate) -> dict:
    """_probe_words, and for a model that may read pictures, whether it answered about one.
    "saw_picture" is None when the check learned nothing."""
    result = await _probe_words(model_id, gate)
    if picture_check.worth_asking(model_id):
        if result["status"] == _KEEP_PRIOR_STATUS:
            saw = None
        else:
            saw = result["status"] == "live" and await picture_check.answers_about_a_picture(
                model_id, gate, _auth_headers())
        result = {**result, "saw_picture": saw}
    return result


async def _probe_words(model_id: str, gate) -> dict:
    """What `model_id` does now. "live" only if it also wrote readable text (probe_ttfb): a model
    that thinks through its whole budget, or opens the line and stays silent, is no use in a chat.
    Then the tool-call check. Each call passes `gate` by itself, never one inside another."""
    result = await _first_call(model_id, gate)
    if result["status"] == _KEEP_PRIOR_STATUS:
        gate.pause()
        result = await _first_call(model_id, gate)
    if result["status"] != "live":
        return result

    text = await probe_ttfb(model_id, gate)
    if text["fail_reason"] == TTFB_FAIL_RATE_LIMITED:
        gate.pause()
        text = await probe_ttfb(model_id, gate)
    if text["fail_reason"] == TTFB_FAIL_RATE_LIMITED:
        return {**result, "status": _KEEP_PRIOR_STATUS, "http_status": 429}
    result.update(verified=True, ttfb_ms=text["ttfb_ms"], ttfb_fail_reason=text["fail_reason"])
    if text["fail_reason"]:
        return {**result, "status": "timeout" if text["fail_reason"] == TTFB_FAIL_TIMEOUT else "error"}

    tools = await verify_model(model_id, gate)
    # A check that broke says nothing about tools: not known, rather than "cannot"
    return {**result, "tool_ok": None if tools["error"] else tools["tool_ok"], "reasoning_leak": tools["reasoning_leak"]}


def _may_pass(result: dict) -> bool:
    code = result["http_status"]
    return result["status"] == "timeout" or (result["status"] == "error" and (code in (None, 200) or code >= 500))


async def _probe_all(model_ids) -> list[dict]:
    gate = _Gate()
    results = {r["id"]: r for r in await asyncio.gather(*(_probe_one(m, gate) for m in model_ids))}
    again = [m for m, r in results.items() if _may_pass(r)]
    results.update({r["id"]: r for r in await asyncio.gather(*(_probe_one(m, gate) for m in again))})
    return list(results.values())


async def _acquire_lock() -> bool:
    if not config.USE_REDIS:
        return True
    from core.redis_client import get_redis
    return bool(await get_redis().set(_LOCK_KEY, "1", nx=True, ex=_LOCK_TTL))


async def _renew_lock() -> None:
    if not config.USE_REDIS:
        return
    try:
        from core.redis_client import get_redis
        await get_redis().expire(_LOCK_KEY, _LOCK_TTL)
    except Exception:
        logger.warning("[catalog.scanner] lock renewal failed", exc_info=True)


async def _release_lock() -> None:
    if not config.USE_REDIS:
        return
    try:
        from core.redis_client import get_redis
        await get_redis().delete(_LOCK_KEY)
    except Exception:
        logger.warning("[catalog.scanner] lock release failed", exc_info=True)


async def _keep(key: str, value: dict) -> None:
    if not config.USE_REDIS:
        _kept_here[key] = json.dumps(value)
        return
    try:
        from core.redis_client import get_redis
        await get_redis().set(key, json.dumps(value))
    except Exception:
        logger.warning("[catalog.scanner] could not save %s", key, exc_info=True)


async def _kept(key: str) -> dict | None:
    try:
        if not config.USE_REDIS:
            raw = _kept_here.get(key)
        else:
            from core.redis_client import get_redis
            raw = await get_redis().get(key)
        return json.loads(raw) if raw else None
    except Exception:
        return None


async def _what_to_ask(kind: str) -> list[str]:
    if kind == "full":
        return sorted(m for m in set(await _list_models()) if is_chat_candidate(m))
    async with AsyncSessionLocal() as db:
        return sorted(await models_in_use(db) | worth_another_look(await list_rows(db)))


async def _write(kind: str, results: list[dict]) -> dict | None:
    """Save what was found. None: nothing answered, so nothing was written."""
    async with AsyncSessionLocal() as db:
        before = {r.id: r.status for r in await list_rows(db)}
        if not any(r["status"] == "live" for r in results):
            broken = "live" in before.values() if kind == "full" else any(_may_pass(r) for r in results)
            if broken or not results:
                return None
        in_use = await models_in_use(db)
        counts: dict[str, int] = {}
        failing: dict[str, bool] = {}  # in use and not answering -> sure of it
        for result in results:
            model_id, status = result["id"], result["status"]
            if status == _KEEP_PRIOR_STATUS:
                counts["kept_429"] = counts.get("kept_429", 0) + 1
                if model_id in before:
                    continue
                status = "error"
            else:
                counts[status] = counts.get(status, 0) + 1
            row = await upsert_scan_result(
                db, model_id, label=derive_label(model_id),
                **{k: v for k, v in result.items() if k not in ("id", "status", "saw_picture")}, status=status,
            )
            if status != "live" and model_id in in_use:
                failing[model_id] = status in ("gone", "not_found") or row.fail_count > 1
        delisted = await mark_delisted(db, {r["id"] for r in results}) if kind == "full" else 0
        pictures = {r["id"]: r["saw_picture"] for r in results if "saw_picture" in r}
        if pictures:
            await picture_check.save(db, pictures, {r["id"] for r in results} if kind == "full" else None)
        await db.commit()
    return {"counts": counts, "delisted": delisted, "failing": failing,
            "answering": {r["id"] for r in results if r["status"] == "live"}}


async def run_scan(trigger: str = "cron", kind: str = "full") -> dict:
    """Run one check. `trigger`: 'cron' | 'manual'. Returns a summary dict, or
    `{"skipped": "homeserver" | "already_running"}`, or `{"failed": "list" | "nothing_answered"}`
    when the check was no good and nothing was written."""
    if config.LLM_BACKEND == "homeserver":
        return {"skipped": "homeserver"}

    if not await _acquire_lock():
        return {"skipped": "already_running"}

    started = time.monotonic()
    try:
        await _keep(_TRY_KEY, {"kind": kind, "at": datetime.now(timezone.utc).isoformat()})
        try:
            model_ids = await _what_to_ask(kind)
        except httpx.HTTPError as e:
            logger.error("[catalog.scanner] could not get the list of models: %s", type(e).__name__)
            return {"failed": "list", "kind": kind}

        found = await _write(kind, await _probe_all(model_ids))
        if found is None:
            logger.error("[catalog.scanner] %s check: none of %d models answered, nothing changed", kind, len(model_ids))
            return {"failed": "nothing_answered", "kind": kind}

        await catalog_cache.publish()

        meta = {
            "kind": kind,
            "trigger": trigger,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "scanned": len(model_ids),
            "delisted": found["delisted"],
            "ran_at": datetime.now(timezone.utc).isoformat(),
            "stopped": sorted(found["failing"]),
            **found["counts"],
        }
        if kind == "small":
            meta["search_ok"] = await stopped.search_model_answers()
        await _keep(_META_KEY[kind], meta)
        await stopped.tell_admins({m for m, sure in found["failing"].items() if sure},
                                  found["answering"], search_ok=meta.get("search_ok"))

        logger.info("[catalog.scanner] check complete %s", meta)
        return meta
    finally:
        await _release_lock()


async def get_scan_meta(kind: str = "full") -> dict | None:
    """What the last good check of this kind found."""
    return await _kept(_META_KEY[kind])


async def last_try() -> dict | None:
    """`{"kind", "at"}` of the last check that started, good or not."""
    return await _kept(_TRY_KEY)


async def is_scan_running() -> bool:
    if not config.USE_REDIS:
        return False
    try:
        from core.redis_client import get_redis
        return bool(await get_redis().exists(_LOCK_KEY))
    except Exception:
        return False
