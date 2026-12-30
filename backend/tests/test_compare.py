"""Compare mode: only text is shown as text, and a model that fails says so."""
import asyncio

import pytest

from llm.service import compare

pytestmark = pytest.mark.unit


def _models(monkeypatch, plan, stopped=None):
    async def call_stream(model, *_):
        try:
            for step in plan[model]:
                if isinstance(step, Exception):
                    raise step
                await asyncio.sleep(0)
                yield step
        finally:
            if stopped is not None:
                stopped.append(model)
    monkeypatch.setattr(compare, "call_stream", call_stream)
    monkeypatch.setattr(compare, "MODELS", {"llama": "a", "coder": "a", "reasoning": "b"})


def _run(models=None):
    async def go():
        return [e async for e in compare.compare_streams("hi", [], None, "r", models)]
    return asyncio.run(go())


def _of(events, model, kind):
    return [e for e in events if e.get("model") == model and e["type"] == kind]


def test_token_counts_are_not_text(monkeypatch):
    _models(monkeypatch, {"a": ["Yel", "low.", {"__usage__": {"total_tokens": 5}}], "b": ["Blue."]})
    events = _run()
    assert "".join(e["content"] for e in _of(events, "a", "token")) == "Yellow."
    assert _of(events, "a", "usage")[0]["usage"] == {"total_tokens": 5}
    assert not [e for e in events if e["type"] == "compare_error"]
    assert events[-1]["type"] == "done"


def test_a_model_used_for_two_roles_runs_once(monkeypatch):
    _models(monkeypatch, {"a": ["x"], "b": ["y"]})
    assert [m["id"] for m in _run()[0]["models"]] == ["a", "b"]
    assert [m["id"] for m in _run(["b", "b"])[0]["models"]] == ["b"]


@pytest.mark.parametrize("steps, message", [
    ([RuntimeError("410 secret detail")], compare.NO_ANSWER),
    ([], compare.NO_ANSWER),
    (["\n"], compare.NO_ANSWER),
    (["Half an ans", RuntimeError("cut")], compare.STOPPED),
    (["Half an ans", {"__budget_exceeded__": True, "elapsed": 9}], compare.STOPPED),
])
def test_a_model_that_fails_says_so_and_the_other_goes_on(monkeypatch, steps, message):
    _models(monkeypatch, {"a": steps, "b": ["Blue."]})
    events = _run()
    assert [e["message"] for e in _of(events, "a", "compare_error")] == [message]
    assert _of(events, "b", "token") and not _of(events, "b", "compare_error")
    assert events[-1]["type"] == "done"


def test_models_stop_when_the_reader_leaves(monkeypatch):
    stopped = []
    _models(monkeypatch, {"a": ["x"] * 10**6, "b": ["y"] * 10**6}, stopped)

    async def go():
        stream = compare.compare_streams("hi", [], None, "r")
        await anext(stream)
        await anext(stream)
        await stream.aclose()
    asyncio.run(go())
    assert sorted(stopped) == ["a", "b"]
