""" "Remember that ..." always ends in the confirm card: unit tier, no model, no database."""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import pytest

import config
from llm.service import stream
from llm.service.context import _needs_memory_tool
from llm.service.remember import NOT_SAVED_YET, fact_to_remember


@pytest.mark.parametrize("message, fact, whole", [
    ("Remember that my glaze supplier is Fernglow.", "My glaze supplier is Fernglow.", True),
    ("remember: my kiln is gas", "My kiln is gas", True),
    ("Please remember I prefer metric units", "I prefer metric units", True),
    ("Can you memorize this: the door code is 4417", "The door code is 4417", True),
    ("Remember this: I have two kilns. One is gas.", "I have two kilns. One is gas.", True),
    ("Remember this exact note: tag-12 is my marker.", "Tag-12 is my marker.", True),
    ("Save to memory: I open at nine", "I open at nine", True),
    ("Add to your memory that I open at nine", "I open at nine", True),
    ("Save my opening hours, nine to five, to memory.", "My opening hours, nine to five,", True),
    ("My supplier is Fernglow, remember that.", "My supplier is Fernglow", True),
    ("My supplier is Fernglow. Remember that.", "My supplier is Fernglow.", True),
    ("Don’t forget that I’m vegetarian", "I'm vegetarian", True),
    ("Remember that my cat is Rex. Now write a poem about clay.", "My cat is Rex.", False),
    ("What is slip? Also, remember I use stoneware.", "I use stoneware.", False),
])
def test_the_fact_in_an_order(message, fact, whole):
    assert fact_to_remember(message) == (fact, whole)
    assert _needs_memory_tool(message)


@pytest.mark.parametrize("message", [
    "Do you remember my kiln?", "What do you remember about me?", "Remember when we talked about glaze?",
    "remember what I said yesterday", "Can you remember my name?", "Remember that.", "I remember my first pot",
    "How do I save a file to disk?", "write a story about memory", "hello", "",
])
def test_no_order(message):
    assert fact_to_remember(message) is None


@pytest.mark.parametrize("message", [
    "save" + " " * 1990 + "x", "a" + "," * 1990 + "x", "a" + ",;" * 990 + "x", "save " + "a to " * 395,
    "save " + "to memory " * 190 + "x", "hey " * 490 + "x", "x, remember that " * 110 + "y", "remember. " * 199,
])
def test_long_odd_messages_are_read_at_once(message):
    # Read on the server's one main thread: a slow pattern would hold up everyone.
    started = time.perf_counter()
    _needs_memory_tool(message)
    fact_to_remember(message)
    assert time.perf_counter() - started < 0.1


def test_asking_what_is_known_is_not_an_order():
    assert not _needs_memory_tool("Do you remember my kiln?")
    assert _needs_memory_tool("Please remember, my kiln is gas")


class _Db:
    async def scalar(self, *_a):
        return None

    def add(self, _row):
        pass

    async def flush(self):
        pass

    def begin_nested(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


@pytest.fixture
def turn(monkeypatch):
    monkeypatch.setattr(config, "MODELS", {"llama": "small", "coder": "code", "reasoning": "smart"})
    cache = {"read": 0, "write": 0}

    def run(message, chunks, **kw):
        kw.setdefault("user_id", 1)  # answers are only saved for a known account
        rounds = iter(chunks if isinstance(chunks[0], list) else [chunks])

        async def call_stream(*_a):
            for chunk in next(rounds):
                yield chunk

        async def read(*_a, **_k):
            cache["read"] += 1

        async def write(*_a, **_k):
            cache["write"] += 1

        async def route(*_a):
            return "small", None

        async def latches(_active, latched, *_a, **_k):
            return latched

        monkeypatch.setattr(stream, "call_stream", call_stream)
        monkeypatch.setattr(stream, "get_cached_response", read)
        monkeypatch.setattr(stream, "set_cached_response", write)
        monkeypatch.setattr(stream, "route", route)
        monkeypatch.setattr(stream, "_resolve_connector_latches", latches)

        async def go():
            return [e async for e in stream.generate_stream(message, [], "", "", "", [], "rid", db=_Db(), **kw)]

        return asyncio.run(go()), cache

    return run


def _shown(events):
    text = ""
    for e in events:
        if e["type"] == "token":
            text += e["content"]
        elif e["type"] == "preamble_discard":
            text = ""
    return text


def _cards(events):
    return [e["fact"] for e in events if e["type"] == "confirm_write_memory"]


@pytest.mark.parametrize("picked", [None, "small", "code"])
def test_a_text_answer_still_shows_the_card_and_never_says_saved(turn, picked):
    events, cache = turn("Remember that my supplier is Fernglow.", ["Saved: ", "your supplier is Fernglow."], model_override=picked)
    assert _cards(events) == ["My supplier is Fernglow."]
    assert _shown(events) == NOT_SAVED_YET
    assert events[-1]["type"] == "done"
    assert cache == {"read": 0, "write": 0}


def test_the_rest_of_the_answer_stays(turn):
    events, _ = turn("Remember I use stoneware. What is slip?", ["Slip is runny clay."])
    assert _shown(events) == f"Slip is runny clay.\n\n{NOT_SAVED_YET}"
    assert _cards(events) == ["I use stoneware."]


def test_one_card_when_the_model_calls_the_tool(turn):
    call = {"__tool_calls__": [{"id": "1", "function": {"name": "write_memory", "arguments": '{"fact": "Supplier: Fernglow"}'}}]}
    events, _ = turn("Remember that my supplier is Fernglow.", [call])
    assert _cards(events) == ["Supplier: Fernglow"]
    assert _shown(events) == NOT_SAVED_YET


def test_the_rest_is_answered_after_the_tool_call(turn):
    call = {"__tool_calls__": [{"id": "1", "function": {"name": "write_memory", "arguments": '{"fact": "Uses stoneware"}'}}]}
    events, _ = turn("Remember I use stoneware. What is slip?", [[call], ["Slip is runny clay."]])
    assert _cards(events) == ["Uses stoneware"]
    assert _shown(events) == f"Slip is runny clay.\n\n{NOT_SAVED_YET}"


def test_other_answers_are_left_alone(turn):
    events, cache = turn("What is slip?", ["Slip is runny clay."])
    assert _cards(events) == [] and _shown(events) == "Slip is runny clay."
    assert cache == {"read": 1, "write": 1}
