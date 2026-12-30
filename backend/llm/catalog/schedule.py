"""When the model checks are due.

Asked every few minutes by the scheduler, not a fixed cron time: a check missed while the
computer was off is due at the next start."""
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import config

logger = logging.getLogger("catalog.schedule")

_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_RETRY_AFTER = timedelta(hours=1)  # after a check that was no good


def _slot() -> tuple[int, int, ZoneInfo]:
    day, hour = str(config.CATALOG_CHECK_DAY).strip().lower()[:3], config.CATALOG_CHECK_HOUR
    try:
        zone = ZoneInfo(config.CATALOG_CHECK_TZ)
    except Exception:
        logger.warning("[catalog.schedule] unknown CATALOG_CHECK_TZ %r, using UTC", config.CATALOG_CHECK_TZ)
        zone = ZoneInfo("UTC")
    if day not in _DAYS or not 0 <= hour <= 23:
        logger.warning("[catalog.schedule] CATALOG_CHECK_DAY %r or CATALOG_CHECK_HOUR %r is not usable, using sun 4", day, hour)
        day, hour = "sun", 4
    return _DAYS.index(day), hour, zone


def _latest_slot(now: datetime) -> datetime:
    day, hour, zone = _slot()
    here = now.astimezone(zone)
    at = here.replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(days=(here.weekday() - day) % 7)
    return at if at <= here else at - timedelta(days=7)


def next_full_check(last_good: datetime | None, now: datetime | None = None) -> datetime:
    """Now, when one is due already."""
    now = now or datetime.now(timezone.utc)
    slot = _latest_slot(now)
    if last_good is None or last_good < slot:
        return now
    return (slot + timedelta(days=7)).astimezone(timezone.utc)


def due(now: datetime, *, full: datetime | None, small: datetime | None,
        tried: datetime | None, tried_kind: str | None) -> str | None:
    """'full', 'small' or None. `full` and `small`: the last good one of each. `tried`: the last start."""
    good = {"full": full, "small": small}.get(tried_kind)
    if tried and now - tried < _RETRY_AFTER and (good is None or good < tried):
        return None  # it failed, or is still running
    if full is None or full < _latest_slot(now):
        return "full"
    every = config.CATALOG_SMALL_CHECK_HOURS
    # full counts too: it asked the models in use as well
    if every > 0 and now - max(full, small or full) >= timedelta(hours=every):
        return "small"
    return None


def _at(meta: dict | None, key: str) -> datetime | None:
    try:
        return datetime.fromisoformat(meta[key])
    except (TypeError, KeyError, ValueError):
        return None


def next_at(last_full: dict | None) -> str | None:
    """When the next full check starts, for show. A home server has none."""
    return None if config.LLM_BACKEND == "homeserver" else next_full_check(_at(last_full, "ran_at")).isoformat()


async def due_now() -> str | None:
    from llm.catalog.scanner import get_scan_meta, last_try
    tried = await last_try()
    return due(datetime.now(timezone.utc),
               full=_at(await get_scan_meta("full"), "ran_at"), small=_at(await get_scan_meta("small"), "ran_at"),
               tried=_at(tried, "at"), tried_kind=(tried or {}).get("kind"))
