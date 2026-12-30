"""Saved answers stay with the account that asked.
Unit tier: the fake model answers with its context, so a mix-up shows in the reply."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import json

import pytest

import cache.cache as answer_cache
import cache.memory as store
from cache.keys import make_key
from llm.service import stream as svc_stream

ALICE, BOB = 1, 2
QUESTION = "What should I do this weekend?"


@pytest.fixture(autouse=True)
def _local_store(monkeypatch):
    monkeypatch.setattr(answer_cache, "USE_REDIS", False)
    store._store.clear()
    yield
    store._store.clear()


@pytest.fixture
def model(monkeypatch):
    """Fake model: echoes every message it was sent. `calls` counts real calls."""
    state = {"calls": 0, "tool_first": False}

    async def _stream(model, messages, request_id, model_params=None, tools=None, **kw):
        state["calls"] += 1
        if state["tool_first"] and state["calls"] % 2 == 1:
            yield {"__tool_calls__": [{
                "id": "c1", "type": "function",
                "function": {"name": "web_search", "arguments": json.dumps({"query": "x"})},
            }]}
            return
        yield f"#{state['calls']} " + " ".join(str(m.get("content")) for m in messages)

    async def _call(model, messages, request_id, **kw):
        state["calls"] += 1
        return {"content": f"#{state['calls']}"}

    async def _tool(*a, **kw):
        return "tool output"

    monkeypatch.setattr(svc_stream, "call_stream", _stream)
    monkeypatch.setattr(svc_stream, "call", _call)
    monkeypatch.setattr(svc_stream, "execute_tool", _tool)
    return state


async def _ask(user_id, message=QUESTION, **kw):
    args = dict(
        message=message, history=[], memory_sheet="", project_summary="",
        history_summary="", retrieved_chunks=[], request_id="rid",
        model_override="test-model", db=None, user_id=user_id,
    )
    args.update(kw)
    text, hit = "", None
    async for ev in svc_stream.generate_stream(**args):
        if ev["type"] == "token":
            text += ev["content"]
        elif ev["type"] == "done":
            hit = ev["cache_hit"]
    assert hit is not None, "the turn did not finish"
    return text, hit


async def test_two_accounts_same_question_get_their_own_answer(model):
    a, _ = await _ask(ALICE, memory_sheet="FACT-ALICE")
    b, hit = await _ask(BOB, memory_sheet="FACT-BOB")
    assert "FACT-ALICE" in a
    assert hit is False
    assert "FACT-BOB" in b and "FACT-ALICE" not in b


async def test_account_without_memory_does_not_get_anothers_answer(model):
    await _ask(ALICE, memory_sheet="FACT-ALICE")
    b, hit = await _ask(BOB)
    assert hit is False and "FACT-ALICE" not in b


async def test_plain_answers_are_not_shared_between_accounts(model):
    await _ask(ALICE)
    assert (await _ask(BOB))[1] is False


async def test_same_account_same_plain_question_is_served_from_cache(model):
    first, _ = await _ask(ALICE)
    second, hit = await _ask(ALICE)
    assert hit is True and second == first and model["calls"] == 1


async def test_changed_memory_is_used_straight_away(model):
    await _ask(ALICE, memory_sheet="FACT-OLD")
    text, hit = await _ask(ALICE, memory_sheet="FACT-NEW")
    assert hit is False and "FACT-NEW" in text and "FACT-OLD" not in text


async def test_first_memory_replaces_an_already_saved_plain_answer(model):
    await _ask(ALICE)
    text, hit = await _ask(ALICE, memory_sheet="FACT-NEW")
    assert hit is False and "FACT-NEW" in text


@pytest.mark.parametrize("context", [
    {"memory_sheet": "x"}, {"project_summary": "x"}, {"history_summary": "x"},
    {"graph_context": "x"}, {"graph_facts": "x"}, {"active_goals": "x"},
    {"recent_insights": ["x"]}, {"last_session": "x"},
    {"history": [{"role": "user", "content": str(i)} for i in range(5)]},
], ids=lambda c: next(iter(c)))
async def test_answers_built_from_personal_context_are_not_saved(model, context):
    await _ask(ALICE, **context)
    assert store.size() == 0


async def test_answers_built_from_tool_output_are_not_saved(model):
    model["tool_first"] = True
    await _ask(ALICE)
    assert model["calls"] == 2
    assert store.size() == 0


async def test_no_account_means_no_saved_answer(model):
    await _ask(None)
    assert store.size() == 0


async def test_plain_chat_endpoint_answers_are_per_account(model):
    a  = await svc_stream.generate_response(QUESTION, "rid", ALICE, model_override="test-model")
    b  = await svc_stream.generate_response(QUESTION, "rid", BOB, model_override="test-model")
    a2 = await svc_stream.generate_response(QUESTION, "rid", ALICE, model_override="test-model")
    assert b["cache_hit"] is False and b["response"] != a["response"]
    assert a2["cache_hit"] is True and a2["response"] == a["response"]


def test_key_names_its_owner_and_old_keys_cannot_match():
    key = make_key(QUESTION, user_id=ALICE)
    assert key.startswith(f"answer:v4:u{ALICE}:")     # the account is part of the key
    assert key != make_key(QUESTION, user_id=BOB)
    with pytest.raises(ValueError):
        make_key(QUESTION, user_id=None)


def test_saved_answers_are_only_looked_up_once_the_context_is_known():
    # A lookup in the endpoint runs before memory is loaded and would serve stale answers.
    import api.chat.stream as endpoint
    assert not hasattr(endpoint, "get_cached_response")


def test_a_saved_answer_costs_nothing():
    from api.chat.background import _calculate_tokens_and_cost
    assert _calculate_tokens_and_cost({"cache_hit": True}, {}, None, "text", "m") == (0, 0, 0, 0.0)
