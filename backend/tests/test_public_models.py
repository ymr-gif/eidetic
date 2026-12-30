"""What people see in the model list, and what happens when a model stops between two checks."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import config
import api.models_catalog as route
from llm.catalog import cache as catalog_cache, gone, public, role_state

NOW = datetime.now(timezone.utc)
SMALL, SMART = "nvidia/tiny-9b", "nvidia/big-120b"


def _entry(model_id, **over):
    return {"id": model_id, "label": "", "status": "live", "enabled": True, "fail_count": 0, "ttfb_ms": 600,
            "tool_ok": True, "reasoning": None, "latency_ms": 90, "context_window": None, "reasoning_leak": False,
            "last_live_at": NOW.isoformat(), "last_checked": NOW.isoformat(), **over}


@pytest.fixture(autouse=True)
def seed(monkeypatch):
    monkeypatch.setattr(config, "LLM_BACKEND", "nim")
    monkeypatch.setattr(config, "MODELS", {"llama": SMALL, "coder": SMALL, "reasoning": SMART})
    monkeypatch.setattr(catalog_cache, "ensure_fresh", AsyncMock())
    monkeypatch.setattr(role_state, "ensure_fresh", AsyncMock())
    monkeypatch.setattr(public, "get_scan_meta", AsyncMock(return_value={"ran_at": NOW.isoformat()}))
    monkeypatch.setattr(public, "is_scan_running", AsyncMock(return_value=False))
    catalog_cache._reset_for_tests()
    role_state._reset_for_tests()
    yield lambda *entries: catalog_cache._replace_snapshot({e["id"]: e for e in entries})
    catalog_cache._reset_for_tests()
    role_state._reset_for_tests()


def _list():
    body = asyncio.run(route.list_models(SimpleNamespace(id=7)))
    return {(r["role"] or r["id"]): r for r in body["models"]}, body["check"]


def test_answering_models_show_and_hidden_or_silent_ones_do_not(seed):
    old = (NOW - timedelta(days=30)).isoformat()
    seed(_entry(SMALL), _entry(SMART, status="gone"), _entry("poolside/open-1.0"),
         _entry("a/hidden", enabled=False), _entry("a/slow", status="timeout"),
         _entry("a/removed", status="delisted"), _entry("a/old", last_live_at=old))
    rows, check = _list()
    assert set(rows) == {"llama", "coder", "reasoning", "poolside/open-1.0"}
    assert rows["llama"]["online"] and not rows["reasoning"]["online"]
    # tiny (once, though it has two roles) and open answered; big, slow and old did not
    assert (check["answered"], check["not_answering"], check["running"]) == (2, 3, False)
    assert check["last_at"] == NOW.isoformat() and check["next_at"] > check["last_at"]


def test_a_row_says_what_the_model_is_like(seed):
    seed(_entry(SMALL, ttfb_ms=1500), _entry(SMART, ttfb_ms=5001, tool_ok=False), _entry("meta/llama-3.2-11b-vision-instruct", ttfb_ms=None, saw_picture=True),
         _entry("meta/llama-3.2-90b-vision-instruct"))
    rows, _ = _list()
    assert rows["llama"]["speed"] == "fast" and rows["llama"]["good_at"] == ["quick answers", "files and tools"]
    assert rows["reasoning"]["speed"] == "slow" and rows["reasoning"]["good_at"] == ["hard questions"]
    assert rows["llama"]["reads_pictures"] is None and rows["meta/llama-3.2-11b-vision-instruct"]["reads_pictures"] is True
    assert rows["meta/llama-3.2-90b-vision-instruct"]["reads_pictures"] is None  # its name alone says nothing
    assert rows["meta/llama-3.2-11b-vision-instruct"]["speed"] is None
    assert all(r["label"] and r["maker"] for r in rows.values())


def test_before_the_first_check_nothing_is_called_online(seed, monkeypatch):
    monkeypatch.setattr(public, "get_scan_meta", AsyncMock(return_value=None))
    rows, check = _list()
    assert set(rows) == {"llama", "coder", "reasoning"} and not any(r["online"] for r in rows.values())
    assert check["last_at"] is None and (check["answered"], check["not_answering"]) == (0, 2)


def test_a_home_server_has_no_checks(monkeypatch):
    monkeypatch.setattr(config, "LLM_BACKEND", "homeserver")
    rows, check = _list()
    assert all(r["online"] for r in rows.values()) and check["next_at"] is None


# ── a model that is gone, seen in a chat ─────────────────────────────────────

@pytest.fixture
def db(monkeypatch):
    import core.db
    from llm.catalog import stopped, store
    row = SimpleNamespace(id="a/x", status="live", http_status=200, fail_count=0, last_checked=None, updated_at=None)

    class _DB:
        commit = AsyncMock()
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    out = SimpleNamespace(row=row, told=AsyncMock(), publish=AsyncMock(), session=_DB)
    monkeypatch.setattr(core.db, "AsyncSessionLocal", _DB)
    monkeypatch.setattr(store, "get_row", AsyncMock(return_value=row))
    monkeypatch.setattr(stopped, "tell_admins", out.told)
    monkeypatch.setattr(catalog_cache, "publish", out.publish)
    return out


async def _note(model, status):
    gone.note_answer(model, status)
    await asyncio.gather(*gone._tasks)


@pytest.mark.parametrize("http_status, says", [(410, "gone"), (404, "not_found")])
def test_a_retired_model_is_taken_out_at_once(seed, db, http_status, says):
    seed(_entry("a/x"))
    asyncio.run(_note("a/x", http_status))
    assert (db.row.status, db.row.http_status, db.row.fail_count) == (says, http_status, 1)
    db.publish.assert_awaited_once()
    db.told.assert_awaited_once_with({"a/x"}, set())


@pytest.mark.parametrize("http_status, entry", [
    (429, {}), (500, {}), (400, {}), (410, {"status": "gone"}),
])
def test_other_refusals_and_known_ones_change_nothing(seed, db, http_status, entry):
    seed(_entry("a/x", **entry))
    asyncio.run(_note("a/x", http_status))
    asyncio.run(_note("a/unknown", 410))
    assert db.row.status == "live"
    db.told.assert_not_awaited()


def test_a_database_fault_does_not_reach_the_chat(seed, db, monkeypatch):
    seed(_entry("a/x"))
    db.session.commit = AsyncMock(side_effect=RuntimeError("down"))
    asyncio.run(_note("a/x", 410))
    db.told.assert_not_awaited()
