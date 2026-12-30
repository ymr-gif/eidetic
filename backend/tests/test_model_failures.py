"""What one failing model does to a chat turn: unit tier, no network."""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import httpx
import pytest

import config
import llm.client as llm_client
from llm import circuit_breaker as breaker
from llm import nim
from llm.service import stream
from llm.service.chain import CUT_OFF


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for state in (breaker._failures, breaker._open, breaker._open_time):
        state.clear()

    async def no_wait(_attempt):
        return None

    monkeypatch.setattr(nim, "_back_off", no_wait)
    monkeypatch.setattr(nim, "MAX_RETRIES", 2)
    monkeypatch.setattr(llm_client, "semaphore", asyncio.Semaphore(5))
    yield
    for state in (breaker._failures, breaker._open, breaker._open_time):
        state.clear()


def _line(text):
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}, "finish_reason": None}]}) + "\n\n"


class _Body(httpx.AsyncByteStream):
    def __init__(self, parts):
        self.parts = parts

    async def __aiter__(self):
        for part in self.parts:
            if isinstance(part, Exception):
                raise part
            yield part.encode()


def _serve(monkeypatch, answer):
    """answer(model, nth call) -> httpx.Response, or an error to raise."""
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["model"])
        result = answer(asked[-1], len(asked))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(llm_client, "client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return asked


def _ok(*parts):
    return httpx.Response(200, stream=_Body([*parts, "data: [DONE]\n\n"]))


def _stream(model="m", messages=()):
    async def go():
        got = []
        try:
            async for chunk in nim.call_stream(model, list(messages), "rid"):
                got.append(chunk)
        except Exception as e:  # noqa: BLE001
            return got, e
        return got, None
    return asyncio.run(go())


def test_a_cut_answer_is_not_asked_for_again(monkeypatch):
    asked = _serve(monkeypatch, lambda *_: httpx.Response(200, stream=_Body([_line("Half an "), httpx.ReadError("gone")])))
    got, error = _stream()
    assert got == ["Half an "] and isinstance(error, httpx.ReadError)
    assert len(asked) == 1


def test_a_silent_model_gets_one_wait(monkeypatch):
    asked = _serve(monkeypatch, lambda *_: httpx.ReadTimeout("silent"))
    _, error = _stream()
    assert isinstance(error, httpx.ReadTimeout) and len(asked) == 1


def test_a_lost_connection_is_tried_again(monkeypatch):
    asked = _serve(monkeypatch, lambda _m, n: httpx.ConnectError("down") if n < 3 else _ok(_line("Hello")))
    assert _stream() == (["Hello"], None) and len(asked) == 3


def test_busy_is_tried_again_only_when_it_was_said_quickly(monkeypatch):
    asked = _serve(monkeypatch, lambda *_: httpx.Response(503))
    _stream()
    assert len(asked) == 3
    monkeypatch.setattr(nim, "_QUICK_S", 0)
    asked = _serve(monkeypatch, lambda *_: httpx.Response(503))
    _stream()
    assert len(asked) == 1


def test_a_refused_request_does_not_close_the_model(monkeypatch):
    _serve(monkeypatch, lambda *_: httpx.Response(400))
    for _ in range(6):
        _stream()
    assert not breaker.is_open("m")
    _serve(monkeypatch, lambda *_: httpx.Response(410))
    for _ in range(5):
        _stream()
    assert breaker.is_open("m")


def test_failed_pictures_do_not_close_the_model_for_text(monkeypatch):
    picture = [{"role": "user", "content": [{"type": "text", "text": "What is this?"},
                                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}]}]
    asked = _serve(monkeypatch, lambda *_: httpx.Response(503))
    for _ in range(5):
        _stream(messages=picture)
    tried = len(asked)
    assert str(_stream(messages=picture)[1]) == "circuit_open" and len(asked) == tried
    _serve(monkeypatch, lambda *_: _ok(_line("Hello")))
    assert _stream(messages=[{"role": "user", "content": "hi"}]) == (["Hello"], None)


def test_background_calls_count_once_and_an_empty_answer_not_at_all(monkeypatch):
    asked = _serve(monkeypatch, lambda *_: httpx.ReadTimeout("slow"))
    assert asyncio.run(nim.call("m", [], "rid"))["ok"] is False
    assert len(asked) == 3 and breaker._failures["m"] == 1

    _serve(monkeypatch, lambda *_: httpx.Response(200, json={"choices": [{"message": {"content": ""}}]}))
    assert asyncio.run(nim.call("m", [], "rid"))["error"] == "bad_format"
    assert breaker._failures["m"] == 1


def test_a_busy_model_is_asked_again_by_background_calls(monkeypatch):
    good = httpx.Response(200, json={"choices": [{"message": {"content": "Hi"}}]})
    asked = _serve(monkeypatch, lambda _m, n: httpx.Response(429) if n == 1 else good)
    assert asyncio.run(nim.call("m", [], "rid"))["content"] == "Hi" and len(asked) == 2


def test_after_a_restart_the_wait_carries_on(monkeypatch):
    class _Redis:
        async def ttl(self, key):
            return {"cb:open:a": 12}.get(key, -2)

    import core.redis_client as redis_client
    monkeypatch.setattr(redis_client, "get_redis", lambda: _Redis())
    monkeypatch.setattr(config, "USE_REDIS", True)
    monkeypatch.setattr(config, "MODELS", {"llama": "a", "coder": "b"})
    asyncio.run(breaker.restore_circuit_state())
    assert breaker.is_open("a") and not breaker.is_open("b")
    assert breaker._COOLDOWN - (time.time() - breaker._open_time["a"]) == pytest.approx(12, abs=1)


@pytest.fixture
def turn(monkeypatch):
    monkeypatch.setattr(config, "MODELS", {"llama": "small", "coder": "code", "reasoning": "smart"})
    monkeypatch.setattr(config, "FALLBACK_ORDER", ["reasoning", "coder", "llama"])

    def run(*cut):
        async def call_stream(model, *_a):
            if model in cut:
                yield f"half from {model}"
                raise httpx.ReadError("gone")
            yield f"whole from {model}"

        async def nothing(*_a, **_k):
            return None

        monkeypatch.setattr(stream, "call_stream", call_stream)
        monkeypatch.setattr(stream, "get_cached_response", nothing)
        monkeypatch.setattr(stream, "set_cached_response", nothing)
        monkeypatch.setattr(stream, "TOOL_REGISTRY", {})

        async def go():
            return [e async for e in stream.generate_stream("hi", [], "", "", "", [], "rid", model_override="smart")]

        events, text = asyncio.run(go()), ""
        for e in events:
            text = "" if e["type"] == "preamble_discard" else text + e.get("content", "")
        return text, events[-1]

    return run


def test_the_next_model_writes_the_whole_answer(turn):
    text, last = turn("smart")
    assert text == "whole from small" and last["model"] == "small" and last["fallback_used"]


def test_the_half_answer_stays_when_no_model_is_left(turn):
    text, last = turn("smart", "code", "small")
    assert text == "half from code" and last == {"type": "error", "message": CUT_OFF}


def test_a_hanging_model_does_not_hold_up_the_sorting_of_a_question(monkeypatch):
    from llm import router

    async def hangs(*_a, **_k):
        await asyncio.sleep(30)

    monkeypatch.setattr(nim, "call", hangs)
    monkeypatch.setattr(router, "_INTENT_WAIT_S", 0.05)
    t = time.monotonic()
    assert asyncio.run(router.classify_intent_hybrid("Name one fruit.")) == "question"
    assert time.monotonic() - t < 2
