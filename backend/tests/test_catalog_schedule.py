"""When a model check is due, also after the server was off."""
from datetime import datetime, timedelta, timezone

import pytest

import config
from llm.catalog import schedule

# Sunday 04:00 in Manila is Saturday 20:00 UTC
SLOT = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)
H = timedelta(hours=1)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(config, "CATALOG_CHECK_DAY", "sun")
    monkeypatch.setattr(config, "CATALOG_CHECK_HOUR", 4)
    monkeypatch.setattr(config, "CATALOG_CHECK_TZ", "Asia/Manila")
    monkeypatch.setattr(config, "CATALOG_SMALL_CHECK_HOURS", 6)


def _due(now, full=None, small=None, tried=None, tried_kind=None):
    return schedule.due(now, full=full, small=small, tried=tried, tried_kind=tried_kind)


def test_first_start_ever():
    assert _due(SLOT) == "full"


def test_weekly_at_the_set_hour():
    done = SLOT - timedelta(days=7) + H
    assert _due(SLOT - H / 60, full=done, small=SLOT - H) is None
    assert _due(SLOT, full=done, small=SLOT - H) == "full"


def test_missed_with_the_computer_off_is_made_up():
    assert _due(SLOT + timedelta(days=3), full=SLOT - timedelta(days=7) + H) == "full"
    assert _due(SLOT + timedelta(days=30), full=SLOT + H) == "full"


def test_a_late_one_does_not_move_the_next():
    late = SLOT + timedelta(days=5)
    assert _due(SLOT + timedelta(days=7), full=late, small=SLOT + timedelta(days=7) - H) == "full"


def test_small_checks_in_between():
    full = SLOT + H / 6
    assert _due(full + 5 * H, full=full) is None
    assert _due(full + 6 * H, full=full) == "small"
    assert _due(full + 7 * H, full=full, small=full + 6 * H) is None


def test_small_check_can_be_off(monkeypatch):
    monkeypatch.setattr(config, "CATALOG_SMALL_CHECK_HOURS", 0)
    assert _due(SLOT + 50 * H, full=SLOT + H) is None


def test_a_failed_one_waits_an_hour():
    old = SLOT - timedelta(days=7) + H
    assert _due(SLOT + H / 2, full=old, tried=SLOT, tried_kind="full") is None
    assert _due(SLOT + H, full=old, tried=SLOT, tried_kind="full") == "full"
    # a good small check just before does not hold up the full one
    assert _due(SLOT, full=old, small=SLOT - H / 7, tried=SLOT - H / 6, tried_kind="small") == "full"


def test_next():
    assert schedule.next_full_check(SLOT + H, SLOT + 2 * H) == SLOT + timedelta(days=7)
    assert schedule.next_full_check(None, SLOT) == SLOT


@pytest.mark.parametrize("name,value", [
    ("CATALOG_CHECK_DAY", "someday"), ("CATALOG_CHECK_HOUR", 24)])
def test_unusable_settings_fall_back(monkeypatch, name, value):
    monkeypatch.setattr(config, name, value)
    assert schedule._latest_slot(SLOT + H) == SLOT


def test_unknown_zone_is_utc(monkeypatch):
    monkeypatch.setattr(config, "CATALOG_CHECK_TZ", "Mars/Base")
    assert schedule._latest_slot(datetime(2026, 12, 27, 5, tzinfo=timezone.utc)).hour == 4
