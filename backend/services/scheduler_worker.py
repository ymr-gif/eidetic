"""Standalone scheduler worker — runs APScheduler jobs for ScheduledPrompt rows."""
import asyncio
import logging
import os
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import HTTPException
from sqlalchemy import select

import config
import llm.client as llm_client
from config import BACKUP_SCHEDULE, DATABASE_URL, DIGEST_ENABLED, DIGEST_SCHEDULE, REDIS_URL, REQUEST_TIMEOUT
from core.arq_pool import init_arq_pool
from llm.catalog import cache as catalog_cache, role_state
from llm.catalog.promotion import effective_role_model
from core.db import AsyncSessionLocal, init_db
from core.logger import setup_logging
from core.neo4j_client import close_neo4j, init_neo4j
from llm.graph_memory import forget_missing_files
from llm.nim import call as nim_call
from llm.model_extras import apply_request_extras
from llm.service.chain import auto_chain, with_pick
from models import File as FileModel, ScheduledPrompt, ScheduledPromptRun, User, UserGoal, UserInsight, UserMemory, UserMemoryVersion
from services.cron_times import CronTimes, next_time
from services.processor import process_file_async
from services.re_embed import fill_missing_embeddings
from storage.storage_manager import StorageManager

setup_logging()
logger = logging.getLogger("scheduler")

_storage = StorageManager()


def _next_or_none(cron: str) -> datetime | None:
    try:
        return next_time(cron)
    except Exception:  # an old row that never comes round must not keep its run open
        return None


async def execute_scheduled_prompt(
    schedule_id: uuid.UUID,
    run_id:      uuid.UUID,
) -> None:
    """Run a single scheduled prompt and persist the result as a File."""
    async with AsyncSessionLocal() as db:
        s   = await db.get(ScheduledPrompt, schedule_id)
        run = await db.get(ScheduledPromptRun, run_id)
        if not s or not run:
            return

        try:
            from api.chat.helpers import _check_cost_cap
            from api.chat.model_resolve import _resolve_model
            from api.chat.usage_ledger import SCHEDULED_ENDPOINT, record_stateless_usage

            owner = await db.get(User, s.user_id)
            if owner is None or not owner.is_active:
                raise RuntimeError("Account is switched off")
            try:
                await _check_cost_cap(owner, db)
            except HTTPException as e:
                raise RuntimeError(e.detail) from None

            await catalog_cache.ensure_fresh()
            await role_state.ensure_fresh()
            chain  = with_pick(_resolve_model(s.model_override), auto_chain(effective_role_model("llama")))
            for model in chain:  # the next one when a model doesn't answer
                result = await nim_call(
                    model        = model,
                    messages     = [{"role": "user", "content": s.prompt}],
                    request_id   = str(run_id),
                    model_params = apply_request_extras(model, None),
                )
                content = result.get("content") or ""
                if result.get("ok"):  # an empty answer costs too
                    await record_stateless_usage(
                        db, s.user_id, endpoint=SCHEDULED_ENDPOINT, model=model,
                        prompt_text=s.prompt, response_text=content, usage=result.get("usage"),
                    )
                if content.strip():
                    break
                logger.warning("[scheduler] %s gave no answer: %s", model, result.get("error") or "empty")
            else:
                raise RuntimeError(result.get("error") or "The model gave an empty answer")

            ts       = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            filename = f"{s.name}_{ts}.txt".replace(" ", "_")

            storage_path, size_bytes, sha256 = await _storage.save_text(content, filename)

            file_record = FileModel(
                user_id      = s.user_id,
                filename     = filename,
                mime_type    = "text/plain",
                size_bytes   = size_bytes,
                storage_path = storage_path,
                upload_status= "uploaded",
                sha256_hash  = sha256,
            )
            db.add(file_record)
            await db.flush()

            asyncio.create_task(process_file_async(file_record.id, storage_path, "text/plain"))

            run.status         = "success"
            run.completed_at   = datetime.now(timezone.utc)
            run.output_file_id = file_record.id
            s.last_run_at      = run.completed_at
            s.next_run_at      = _next_or_none(s.cron_expr)
            await db.commit()
            logger.info("[scheduler] run=%s schedule=%s status=success file=%s", run_id, schedule_id, file_record.id)

            from core.arq_pool import get_arq_pool
            pool = get_arq_pool()
            if pool:
                await pool.enqueue_job(
                    "send_scheduled_completion_job",
                    s.user_id,
                    subject=f"Scheduled Prompt Complete: {s.name}",
                    body=f"Your scheduled prompt '{s.name}' completed and saved as {filename}.",
                    url=None,
                )

        except Exception as e:
            logger.exception("[scheduler] run=%s schedule=%s failed", run_id, schedule_id)
            run.status       = "error"
            run.error        = str(e)[:2000]
            run.completed_at = datetime.now(timezone.utc)
            s.next_run_at    = _next_or_none(s.cron_expr)
            await db.commit()


async def _fire(schedule_id: uuid.UUID) -> None:
    """APScheduler callback — creates a run record then delegates to execute_."""
    async with AsyncSessionLocal() as db:
        s = await db.get(ScheduledPrompt, schedule_id)
        if not s or not s.is_active:
            return
        run = ScheduledPromptRun(
            scheduled_prompt_id = schedule_id,
            started_at          = datetime.now(timezone.utc),
            status              = "running",
        )
        db.add(run)
        await db.commit()
        run_id = run.id

    await execute_scheduled_prompt(schedule_id, run_id)


async def sync_schedules(scheduler: AsyncIOScheduler) -> None:
    """Load all active schedules from DB, add/remove APScheduler jobs to match.

    Also runs the auto-promotion revert check, which does nothing when the feature is off and
    never raises."""
    from llm.catalog.promotion import check_reverts
    await check_reverts()

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ScheduledPrompt).where(ScheduledPrompt.is_active == True)
        )
        schedules = result.scalars().all()

    active_ids = {str(s.id) for s in schedules}
    existing   = {job.id: job for job in scheduler.get_jobs()}

    # Remove stale jobs — but never the internal __*__ jobs (sync/compact/
    # backup). They are not ScheduledPrompt rows, so they are
    # not in active_ids; without this guard sync would delete itself + the rest.
    for job_id in existing.keys() - active_ids:
        if job_id.startswith("__") and job_id.endswith("__"):
            continue
        scheduler.remove_job(job_id)
        logger.info("[scheduler] removed job %s", job_id)

    # Add new jobs, and set the new time of changed ones
    for s in schedules:
        sid = str(s.id)
        if sid not in existing or existing[sid].trigger.cron != s.cron_expr:
            try:
                trigger = CronTimes(s.cron_expr)
                scheduler.add_job(
                    _fire,
                    trigger = trigger,
                    id      = sid,
                    args    = [s.id],
                    replace_existing = True,
                )
                logger.info("[scheduler] scheduled job %s cron=%s", sid, s.cron_expr)
            except Exception as e:
                logger.warning("[scheduler] invalid cron for %s: %s", sid, e)
                if sid in existing:
                    scheduler.remove_job(sid)

    logger.debug("[scheduler] synced — active=%d scheduled=%d", len(schedules), len(scheduler.get_jobs()))


async def run_memory_compaction() -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(UserMemory).where(UserMemory.content.isnot(None)))
        rows = result.scalars().all()

    from core.arq_pool import get_arq_pool
    pool = get_arq_pool()
    if not pool:
        logger.warning("[scheduler] compaction skipped — no arq pool")
        return

    count = 0
    for row in rows:
        if len(row.content.split()) >= 100:
            await pool.enqueue_job("compact_memory_job", row.user_id)
            count += 1

    logger.info("[scheduler] compaction queued for %d users", count)


async def run_integration_sync() -> None:
    from core.arq_pool import get_arq_pool

    pool = get_arq_pool()
    if not pool:
        logger.warning("[scheduler] integration sync skipped — no arq pool")
        return

    from models import ExternalSource
    from sqlalchemy import select

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ExternalSource).where(ExternalSource.status == "active")
        )
        sources = result.scalars().all()

    count = 0
    for src in sources:
        await pool.enqueue_job("sync_external_source_job", source_id=str(src.id))
        count += 1

    logger.info("[scheduler] integration sync queued for %d sources", count)


async def run_digest() -> None:
    if not DIGEST_ENABLED:
        return

    from services.digest import build_digest
    from services.email import send_email

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.is_active == True))
        users = result.scalars().all()

    sent = 0
    skipped = 0
    for user in users:
        try:
            async with AsyncSessionLocal() as db:
                from models.notification import UserNotificationPreferences
                prefs = await db.get(UserNotificationPreferences, user.id)
                if prefs and not prefs.email_digest:
                    skipped += 1
                    continue

                digest = await build_digest(user.id, db)
                if not digest:
                    skipped += 1
                    continue

                db.add(UserInsight(user_id=user.id, content=digest))

                if user.email:
                    try:
                        await send_email(
                            to=user.email,
                            subject="Your Weekly Digest",
                            body=digest,
                        )
                    except Exception:
                        logger.warning("[digest] email failed user=%s", user.id)

                await db.commit()
                sent += 1
        except Exception:
            logger.exception("[digest] failed user=%s", user.id)
            skipped += 1

    logger.info("[digest] sent=%d skipped=%d", sent, skipped)


async def run_demo_reap() -> None:
    """Purge idle demo_* accounts. No-ops (checked at call time, not at job
    registration) unless config.DEMO_EPHEMERAL_ENABLED — so the feature stays
    reachable live via /admin/env/reload without a scheduler restart."""
    if not config.DEMO_EPHEMERAL_ENABLED:
        return
    from services.demo import reap_idle_demos
    async with AsyncSessionLocal() as db:
        count = await reap_idle_demos(db)
    logger.info("[scheduler] demo reap — purged %d idle account(s)", count)


async def run_catalog_scan(trigger: str = "cron") -> None:
    """Start a check of the models when one is due (llm/catalog/schedule.py): the weekly one of
    all of them, or the small one of those in use."""
    if config.LLM_BACKEND == "homeserver":
        return
    from llm.catalog.schedule import due_now
    kind = await due_now()
    if not kind:
        return
    from core.arq_pool import get_arq_pool
    pool = get_arq_pool()
    if pool:
        # The fixed id keeps a waiting or running one from being queued twice
        await pool.enqueue_job("scan_model_catalog_job", trigger=trigger, kind=kind, _job_id=f"catalog-check-{kind}")
        return
    from llm.catalog.scanner import run_scan
    await run_scan(trigger=trigger, kind=kind)


async def run_backup() -> bool:
    """pg_dump the database directly to a gzip in the shared backups volume.

    Runs inside the scheduler container (no docker CLI available), so it dumps the
    Postgres host over the network with the in-image `pg_dump` (postgresql-client-16).
    Credentials come from DATABASE_URL; the dump targets the **direct** Postgres host
    (`POSTGRES_BACKUP_HOST`, default `postgres`) — pgBouncer's transaction pooling can't
    serve pg_dump.
    """
    from urllib.parse import unquote, urlparse

    parsed = urlparse(DATABASE_URL.replace("+asyncpg", ""))
    user   = unquote(parsed.username or "") or os.getenv("POSTGRES_USER", "scylla")
    pw     = unquote(parsed.password or "") or os.getenv("POSTGRES_PASSWORD", "scylla")
    dbname = (parsed.path or "/nimrouter").lstrip("/")
    host   = os.getenv("POSTGRES_BACKUP_HOST", "postgres")
    port   = os.getenv("POSTGRES_BACKUP_PORT", "5432")
    keep_days = int(os.getenv("BACKUP_KEEP_DAYS", "7"))

    backup_dir = Path(__file__).resolve().parent.parent / "storage" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    out  = backup_dir / f"{dbname}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.sql.gz"
    part = out.with_suffix(".part")  # only a finished dump gets the real name

    logger.info("[backup] starting — %s", out)
    try:
        # pg_dump compresses by itself: behind a pipe to gzip its failure would go unseen
        proc = await asyncio.create_subprocess_exec(
            "pg_dump", "-h", host, "-p", port, "-U", user, "--compress=6", "-f", str(part), dbname,
            env={**os.environ, "PGPASSWORD": pw}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            logger.error("[backup] FAILED (rc=%s), no backup was made — %s",
                         proc.returncode, stderr.decode(errors="replace").strip()[:300])
            return False
        part.replace(out)
        logger.info("[backup] success — %s (%d bytes)", out.name, out.stat().st_size)
        # prune dumps older than keep_days
        cutoff = datetime.now(timezone.utc).timestamp() - keep_days * 86400
        pruned = 0
        for f in backup_dir.glob(f"{dbname}_*.sql.gz"):
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
                pruned += 1
        logger.info("[backup] pruned %d old backup(s)", pruned)
        return True
    except Exception:
        logger.exception("[backup] FAILED, no backup was made")
        return False
    finally:
        part.unlink(missing_ok=True)


async def main() -> None:
    logger.info("[scheduler] starting up")
    await init_db()
    await init_neo4j()
    # Without this the ARQ pool is None, so run_memory_compaction and
    # run_integration_sync silently skip ("no arq pool") and never enqueue work.
    await init_arq_pool(REDIS_URL)
    logger.info("[scheduler] arq pool ready")

    llm_client.client = httpx.AsyncClient(timeout=REQUEST_TIMEOUT)
    logger.info("[scheduler] http client ready")

    scheduler = AsyncIOScheduler(timezone="UTC")
    await sync_schedules(scheduler)

    # Pass coroutine functions directly — AsyncIOScheduler awaits them on its own
    # event loop. A `lambda: asyncio.create_task(...)` wrapper runs in the executor
    # thread with no running loop → RuntimeError("no running event loop").

    # Every minute, or a schedule made a few minutes before its time would miss it
    scheduler.add_job(
        sync_schedules,
        "interval",
        minutes = 1,
        args    = [scheduler],
        id      = "__sync__",
    )

    # Files and chats saved while the search model was down
    scheduler.add_job(fill_missing_embeddings, "interval", minutes=10, id="__fill_embeddings__")

    # What the graph still knows from deleted files, if it was down when they were deleted
    scheduler.add_job(forget_missing_files, "interval", minutes=10, id="__forget_files__")

    # Daily memory compaction at 3 AM UTC
    scheduler.add_job(
        run_memory_compaction,
        CronTimes("0 3 * * *"),
        id = "__compact_memory__",
    )

    # Scheduled backup via BACKUP_SCHEDULE env (default: 2 AM UTC)
    try:
        scheduler.add_job(
            run_backup,
            CronTimes(BACKUP_SCHEDULE),
            id = "__backup__",
        )
        logger.info("[scheduler] backup scheduled cron=%s", BACKUP_SCHEDULE)
    except Exception as e:
        logger.warning("[scheduler] invalid backup schedule %s: %s", BACKUP_SCHEDULE, e)

    # Demo-account reaper — interval read once at startup; the enable/disable
    # check inside run_demo_reap() is live via config.DEMO_EPHEMERAL_ENABLED.
    scheduler.add_job(
        run_demo_reap,
        "interval",
        minutes = config.DEMO_REAP_INTERVAL_MIN,
        id      = "__demo_reap__",
    )
    logger.info("[scheduler] demo reap scheduled every %d min (enabled=%s)",
                config.DEMO_REAP_INTERVAL_MIN, config.DEMO_EPHEMERAL_ENABLED)

    # External integrations sync every 6 hours
    scheduler.add_job(
        run_integration_sync,
        CronTimes("0 */6 * * *"),
        id = "__integration_sync__",
    )
    logger.info("[scheduler] integration sync scheduled every 6h")

    # Looks often, checks rarely: also makes up a check missed while the computer was off.
    # The first look is a minute after the start, when live chat has settled.
    scheduler.add_job(
        run_catalog_scan,
        "interval",
        minutes       = 10,
        next_run_time = datetime.now(timezone.utc) + timedelta(minutes=1),
        id            = "__catalog_scan__",
    )
    logger.info("[scheduler] model check weekly (%s %02d:00 %s), models in use every %dh",
                config.CATALOG_CHECK_DAY, config.CATALOG_CHECK_HOUR, config.CATALOG_CHECK_TZ,
                config.CATALOG_SMALL_CHECK_HOURS)

    if DIGEST_ENABLED:
        try:
            scheduler.add_job(
                run_digest,
                CronTimes(DIGEST_SCHEDULE),
                id = "__digest__",
            )
            logger.info("[scheduler] digest scheduled cron=%s", DIGEST_SCHEDULE)
        except Exception as e:
            logger.warning("[scheduler] invalid digest schedule %s: %s", DIGEST_SCHEDULE, e)

    scheduler.start()
    logger.info("[scheduler] running")

    try:
        while True:
            await asyncio.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        logger.info("[scheduler] shutting down")
        scheduler.shutdown(wait=False)
        if llm_client.client:
            await llm_client.client.aclose()
        await close_neo4j()


if __name__ == "__main__":
    asyncio.run(main())
