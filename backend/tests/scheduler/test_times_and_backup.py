"""Schedules run at the time the page shows, and a failed backup is not called a success."""
import asyncio
import gzip
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

pytest.importorskip("apscheduler")

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # noqa: E402
from pydantic import ValidationError  # noqa: E402

import services.scheduler_worker as sw  # noqa: E402
from api.scheduled_prompts import ScheduleCreate, SchedulePatch  # noqa: E402
from services.cron_times import CronTimes, next_time, usable  # noqa: E402



def _fake_session_local(rows):
    class DB:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def execute(self, _):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
    return DB


SUNDAY = datetime(2026, 12, 27, 3, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("cron, day", [
    ("0 9 * * 1", "Mon"), ("0 9 * * MON", "Mon"), ("0 0 * * 0", "Sun"), ("0 0 * * 7", "Sun"), ("0 9 * * 2-6", "Tue"),
])
def test_the_weekday_is_the_one_asked_for(cron, day):
    runs = CronTimes(cron).get_next_fire_time(None, SUNDAY)
    assert runs.strftime("%a") == day
    assert runs == next_time(cron, SUNDAY)


def test_each_time_comes_once():
    trigger = CronTimes("*/20 * * * *")
    first   = trigger.get_next_fire_time(None, SUNDAY)
    second  = trigger.get_next_fire_time(first, first + timedelta(seconds=1))
    assert (first.minute, second.minute) == (20, 40)


@pytest.mark.parametrize("cron, ok", [
    ("daily", True), ("weekly", True), ("5 4 * * *", True), ("@daily", True),
    ("* * * * * *", False), ("0 0 30 2 *", False), ("banana", False), ("0 25 * * *", False), ("   ", False),
])
def test_only_lines_that_come_round_are_accepted(cron, ok):
    if ok:
        assert usable(ScheduleCreate(name="n", prompt="p", schedule=cron).schedule)
        return
    for make in (lambda: ScheduleCreate(name="n", prompt="p", schedule=cron), lambda: SchedulePatch(schedule=cron)):
        with pytest.raises(ValidationError):
            make()


def test_a_changed_time_reaches_the_scheduler(monkeypatch):
    row = SimpleNamespace(id=uuid.uuid4(), cron_expr="0 9 * * 1")
    monkeypatch.setattr(sw, "AsyncSessionLocal", _fake_session_local([row]))
    s = AsyncIOScheduler(timezone="UTC")

    async def go():
        s.start(paused=True)
        await sw.sync_schedules(s)
        same = s.get_jobs()[0].trigger
        await sw.sync_schedules(s)
        assert s.get_jobs()[0].trigger is same  # untouched when nothing changed
        row.cron_expr = "0 10 * * 2"
        await sw.sync_schedules(s)
        assert [j.trigger.cron for j in s.get_jobs()] == ["0 10 * * 2"]
        s.shutdown(wait=False)
    asyncio.run(go())


@pytest.fixture
def dump(monkeypatch, tmp_path):
    """A stand-in for pg_dump. Returns the backup folder and a way to say what it does."""
    monkeypatch.setattr(sw, "__file__", str(tmp_path / "services" / "scheduler_worker.py"))
    monkeypatch.setattr(sw, "DATABASE_URL", "postgresql+asyncpg://u:p%40ss@db/shop")
    tool = tmp_path / "bin" / "pg_dump"
    tool.parent.mkdir()
    monkeypatch.setenv("PATH", f"{tool.parent}:{os.environ['PATH']}")

    def does(script):
        tool.write_text("#!/bin/sh\nwhile [ \"$1\" != -f ]; do shift; done\n" + script)
        tool.chmod(0o755)
    return tmp_path / "storage" / "backups", does


def test_a_failed_backup_leaves_no_file_and_keeps_the_old_ones(dump):
    folder, does = dump
    folder.mkdir(parents=True)
    old = folder / "shop_20200101_000000.sql.gz"
    old.write_bytes(b"x")
    os.utime(old, (0, 0))
    does('echo half > "$2"; echo "no such host" >&2; exit 1\n')
    assert asyncio.run(sw.run_backup()) is False
    assert list(folder.iterdir()) == [old]


def test_a_good_backup_is_kept_and_old_ones_go(dump):
    folder, does = dump
    folder.mkdir(parents=True)
    old = folder / "shop_20200101_000000.sql.gz"
    old.write_bytes(b"x")
    os.utime(old, (0, 0))
    does('echo "$PGPASSWORD" | gzip > "$2"\n')
    assert asyncio.run(sw.run_backup()) is True
    made = list(folder.iterdir())
    assert len(made) == 1 and gzip.decompress(made[0].read_bytes()) == b"p@ss\n"


@pytest.mark.parametrize("cron", ["R R * * *", "R(0-5) * * * *", "0,r 9 * * *", "H H * * *", "h/5 * * * *"])
def test_random_and_seeded_lines_are_refused(cron):
    assert not usable(cron)


def test_month_and_day_names_still_work():
    assert usable("0 9 * mar,apr thu,fri")


def test_a_line_that_breaks_later_ends_only_itself():
    t = CronTimes("0 9 * * *")
    t.cron = "banana"
    assert t.get_next_fire_time(None, datetime.now(timezone.utc)) is None
