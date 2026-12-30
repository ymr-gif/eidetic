"""One reading of cron lines for the page and the scheduler: APScheduler counts weekdays from
Monday = 0, cron and croniter from Sunday = 0."""
import logging
import re
from datetime import datetime, timezone

from apscheduler.triggers.base import BaseTrigger
from croniter import croniter

logger = logging.getLogger("scheduler")

# croniter also reads "R" (a random time, new at every look) and "H" (needs a seed). Neither is a plan.
_NOT_FIXED = re.compile(r"(?:^|[\s,])[rh]", re.I)


def next_time(cron: str, after: datetime | None = None) -> datetime:
    return croniter(cron, after or datetime.now(timezone.utc)).get_next(datetime)


def usable(cron: str) -> bool:
    """Minutes are the smallest step, and there must be a next time (not February 30)."""
    if len(cron.split()) != (1 if cron.startswith("@") else 5) or _NOT_FIXED.search(cron) or not croniter.is_valid(cron):
        return False
    try:
        next_time(cron)
        return True
    except Exception:
        return False


class CronTimes(BaseTrigger):
    """In UTC."""
    __slots__ = ("cron",)

    def __init__(self, cron: str):
        if not usable(cron):
            raise ValueError(f"not a usable cron line: {cron!r}")
        self.cron = cron

    def get_next_fire_time(self, previous_fire_time, now):
        try:
            return next_time(self.cron, (previous_fire_time or now).astimezone(timezone.utc))
        except Exception as e:  # ends this one schedule, not everyone's
            logger.error("[scheduler] no next time for %r: %s", self.cron, e)
            return None

    def __str__(self):
        return f"cron[{self.cron}]"
