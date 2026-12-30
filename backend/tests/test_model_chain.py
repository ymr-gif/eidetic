"""Every kind of chat turn has a backup model, and a swap is never silent."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import pytest

import config
from llm.catalog import cache as catalog_cache
from llm.service import chain, stream

TOOL = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]


@pytest.fixture
def turn(monkeypatch):
    """Run one turn. `dead` models give nothing. Returns (events, calls, saved answers)."""
    monkeypatch.setattr(config, "MODELS", {"llama": "small", "coder": "code", "reasoning": "smart"})

    def run(*dead, tools=None, **kw):
        kw.setdefault("user_id", 1)  # answers are only saved for a known account
        calls, saved = [], []

        async def call_stream(model, messages, rid, params=None, given=None):
            calls.append((model, bool(given)))
            if model in dead:
                raise RuntimeError("circuit_open")
            yield f"from {model}"

        async def save(message, payload, **_):
            saved.append(payload["model"])

        async def nothing(*_a, **_k):
            return None

        async def route(*_a):
            return "small", None

        monkeypatch.setattr(stream, "call_stream", call_stream)
        monkeypatch.setattr(stream, "get_cached_response", nothing)
        monkeypatch.setattr(stream, "set_cached_response", save)
        monkeypatch.setattr(stream, "route", route)
        monkeypatch.setattr(stream, "TOOL_REGISTRY", {})
        monkeypatch.setattr(stream, "select_tool_schemas", lambda *_a: tools or [])

        async def go():
            return [e async for e in stream.generate_stream("hi there", [], "", "", "", [], "rid", **kw)]

        return asyncio.run(go()), calls, saved

    return run


def _done(events):
    return next(e for e in events if e["type"] == "done")


def test_file_chat_has_a_backup(turn):
    events, calls, saved = turn("smart", file_ids=["f"])
    assert [m for m, _ in calls] == ["smart", "code"]
    assert _done(events)["model"] == "code" and _done(events)["fallback_used"]
    assert any("smart isn't answering" in e.get("detail", "") for e in events)


def test_the_small_model_answers_without_tools_when_the_others_fail(turn):
    _, calls, _ = turn("smart", "code", file_ids=["f"], tools=TOOL)
    assert calls == [("smart", True), ("code", True), ("small", False)]


def test_a_backup_answer_is_not_saved(turn):
    assert turn("smart", model_override="smart")[2] == []
    assert turn(model_override="smart")[2] == ["smart"]


def test_all_failed_reads_like_a_sentence(turn):
    events, _, _ = turn("small", "code", "smart")
    assert events[-1] == {"type": "error", "code": "all_models_failed", "message": chain.ALL_FAILED}


def test_no_model_is_tried_twice(monkeypatch):
    monkeypatch.setattr(config, "MODELS", {"llama": "a", "coder": "a", "reasoning": "b"})
    assert chain.model_chain("b") == ["b", "a"]
    assert chain.model_chain("x") == ["x", "b", "a"]
    assert chain.order_for_tools(["b", "a"]) == (["b", "a"], None)  # also the coder: keeps tools


def test_small_model_is_last_and_without_tools(monkeypatch):
    monkeypatch.setattr(config, "MODELS", {"llama": "small", "coder": "code", "reasoning": "smart"})
    assert chain.order_for_tools(["small", "smart", "code"]) == (["smart", "code", "small"], "small")
    assert chain.order_for_tools(["small", "smart", "code"], picked="small") == (["small", "smart", "code"], None)


# ── models that are checked ───────────────────────────────────────────────────

ROLES = {"llama": "small", "coder": "code", "reasoning": "smart"}


@pytest.fixture
def checked(monkeypatch):
    """checked("x", status="gone") puts a model in the list as the check left it."""
    monkeypatch.setattr(config, "MODELS", ROLES)
    monkeypatch.setattr(config, "MODEL_VISION", "eyes")
    catalog_cache._reset_for_tests()

    def add(name, **said):
        catalog_cache._snapshot[name] = {
            "id": name, "label": name, "status": "live", "enabled": True, "ttfb_ms": 500,
            "ttfb_fail_reason": None, "tool_ok": True, "reasoning_leak": False, "last_live_at": None, **said}
    yield add
    catalog_cache._reset_for_tests()


def test_without_a_check_auto_uses_the_roles(checked):
    assert chain.auto_chain("small") == ["small", "smart", "code"]


def test_auto_leaves_out_a_model_that_did_not_answer(checked):
    checked("smart", status="gone")
    assert chain.auto_chain("smart") == ["code", "small"]
    assert "smart" in chain.left_out_event("smart", ["code", "small"])["detail"]
    assert chain.left_out_event("small", ["small", "smart", "code"]) is None


def test_auto_has_checked_models_behind_the_roles(checked):
    checked("v/big-120b", ttfb_ms=2000)
    checked("v/mid-35b", ttfb_ms=400)
    checked("v/tiny-8b", ttfb_ms=200)
    assert chain.auto_chain("smart")[3:] == ["v/big-120b", "v/mid-35b"]
    assert chain.auto_chain("small")[3:] == ["v/tiny-8b", "v/mid-35b"]


@pytest.mark.parametrize("why", [{"enabled": False}, {"status": "timeout"}, {"ttfb_ms": 12_000}, {"ttfb_ms": None},
                                 {"reasoning_leak": True}, {"ttfb_fail_reason": "reasoning_only"}])
def test_models_auto_never_takes_by_itself(checked, why):
    checked("v/x-70b", **why)
    assert "v/x-70b" not in chain.auto_chain("smart")


def test_files_only_go_to_backups_that_can_use_tools(checked):
    checked("v/x-70b", tool_ok=False)
    assert "v/x-70b" in chain.auto_chain("smart")
    assert "v/x-70b" not in chain.auto_chain("smart", needs_tools=True)


def test_when_every_check_failed_the_roles_are_tried_anyway(checked):
    for name in ROLES.values():
        checked(name, status="timeout")
    assert chain.auto_chain("small") == ["small", "smart", "code"]


def test_the_switch_turns_it_off(checked, monkeypatch):
    checked("smart", status="gone")
    checked("v/x-70b")
    monkeypatch.setattr(config, "AUTO_USE_CHECKED_MODELS", False)
    assert chain.auto_chain("smart") == ["smart", "code", "small"]


def test_pictures_go_to_models_that_read_them(checked):
    assert chain.picture_chain() == ["eyes"]
    checked("eyes", status="delisted")
    assert chain.picture_chain() == ["eyes"]
    checked("v/omni-30b", ttfb_ms=300)
    checked("v/see-vl", ttfb_ms=900)
    checked("v/text-only")
    assert chain.picture_chain() == ["v/omni-30b", "v/see-vl"]
    assert chain.picture_chain("v/see-vl") == ["v/see-vl", "v/omni-30b"]
    assert chain.picture_chain("v/text-only") == ["v/omni-30b", "v/see-vl"]


def test_a_picked_model_that_fails_is_said_once_and_auto_answers(turn, checked):
    checked("v/pick")
    events, calls, saved = turn("v/pick", model_override="v/pick")
    said = [e for e in events if e.get("code") == "chosen_model_down"]
    assert len(said) == 1 and said[0]["model"] == "v/pick" and "Your choice is kept" in said[0]["detail"]
    assert _done(events)["model"] == "small" and saved == []
    assert [m for m, _ in calls] == ["v/pick", "small"]


def test_a_picked_model_without_tools_is_not_given_any(turn, checked):
    checked("v/pick", tool_ok=False)
    assert turn(model_override="v/pick", tools=TOOL)[1] == [("v/pick", False)]


def test_the_backup_for_the_big_model_keeps_its_tools(turn, checked):
    checked("smart", status="gone")
    events, calls, _ = turn(file_ids=["f"], tools=TOOL)
    assert calls == [("code", True)]
    assert _done(events)["fallback_used"] is False
    assert any("Left out" in e.get("detail", "") for e in events)


def test_the_plain_chat_route_uses_the_same_order(checked, monkeypatch):
    checked("small", status="gone")
    checked("v/tiny-8b", ttfb_ms=200)
    tried = []

    async def call(model, *_a, **_k):
        tried.append(model)
        return {"content": "hi" if model == "v/tiny-8b" else None}

    async def nothing(*_a, **_k):
        return None
    monkeypatch.setattr(stream, "call", call)
    monkeypatch.setattr(stream, "get_cached_response", nothing)
    result = asyncio.run(stream.generate_response("hi there", "rid", 1))
    assert tried == ["smart", "code", "v/tiny-8b"] and result["model"] == "v/tiny-8b"
