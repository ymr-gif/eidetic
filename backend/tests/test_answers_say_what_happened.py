"""Doors for other programs and small routes: a failure says so, and nothing is lost quietly."""
import importlib
import json
import types
import uuid

import pytest
from fastapi import HTTPException

from api import compat, goals, integrations
from api.conversations import crud
from api.memory import MemoryUpdate

chat_router = importlib.import_module("api.chat.router")  # the package has a "router" object too

ME = types.SimpleNamespace(id=1, username="me", cost_limit_usd=None)


class Db:
    """Hands out what it was given, by id."""
    def __init__(self, *rows):
        self.rows, self.saved = {r.id: r for r in rows}, 0

    async def get(self, _model, key):
        return self.rows.get(key)

    async def commit(self):
        self.saved += 1


@pytest.fixture
def open_doors(monkeypatch):
    async def nothing(*a, **k):
        return None
    for mod in (compat, chat_router):
        monkeypatch.setattr(mod, "_check_cost_cap", nothing)
        monkeypatch.setattr(mod, "record_stateless_usage", nothing)
        monkeypatch.setattr(mod, "check_model_rate", nothing)
        monkeypatch.setattr(mod.catalog_cache, "ensure_fresh", nothing)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
    monkeypatch.setattr(compat, "AsyncSessionLocal", Session)
    monkeypatch.setattr(chat_router.observability, "publish_request_event", nothing)


def _model(*pieces):
    async def call_stream(*a, **k):
        for p in pieces:
            if isinstance(p, Exception):
                raise p
            yield p
    return call_stream


async def _ask_v1(**more):
    body = compat.CompletionRequest(messages=[{"role": "user", "content": "hi"}], **more)
    return await compat.chat_completions(body, ME, None)


async def _lines(response):
    raw = "".join([c if isinstance(c, str) else c.decode() async for c in response.body_iterator])
    return [l[6:] if l[6:] == "[DONE]" else json.loads(l[6:]) for l in raw.split("\n\n") if l]


# ── /v1 ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("pieces", [(), (RuntimeError("circuit_open"),), ({"__usage__": {}},)])
async def test_v1_stream_with_no_answer_is_an_error_status(open_doors, monkeypatch, pieces):
    monkeypatch.setattr(compat.nim, "call_stream", _model(*pieces))
    with pytest.raises(HTTPException) as e:
        await _ask_v1(stream=True)
    assert e.value.status_code == 502 and e.value.detail == compat.NO_ANSWER


async def test_v1_stream_whole_answer(open_doors, monkeypatch):
    monkeypatch.setattr(compat.nim, "call_stream", _model("Bl", "ue"))
    out = await _lines(await _ask_v1(stream=True))
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in out[:-1]) == "Blue"
    assert out[-2]["choices"][0]["finish_reason"] == "stop" and out[-1] == "[DONE]"


async def test_v1_stream_cut_off_does_not_end_as_finished(open_doors, monkeypatch):
    monkeypatch.setattr(compat.nim, "call_stream", _model("Bl", RuntimeError("gone")))
    out = await _lines(await _ask_v1(stream=True))
    assert out[-2]["error"]["message"] == compat.CUT_OFF
    assert not any(c.get("choices", [{}])[0].get("finish_reason") for c in out[:-1])


def test_v1_does_not_answer_in_another_models_name():
    with pytest.raises(HTTPException) as e:
        compat._resolve_model("someone/unknown-model")
    assert e.value.status_code == 404
    assert compat._resolve_model("gpt-4.1") == compat.MODELS["llama"]
    assert compat._resolve_model("reasoning") == compat.MODELS["reasoning"]


def test_v1_needs_a_message():
    with pytest.raises(ValueError):
        compat.CompletionRequest(messages=[])


# ── /chat ─────────────────────────────────────────────────────────────────────

async def _ask_chat(monkeypatch, answer, **more):
    async def generate_response(*a, **k):
        return answer
    monkeypatch.setattr(chat_router.service, "generate_response", generate_response)
    req = types.SimpleNamespace(state=types.SimpleNamespace(request_id="r"))
    return await chat_router.chat(chat_router.ChatRequest(message="hi", **more), req, ME, None)


async def test_chat_is_not_a_success_when_no_model_answered(open_doors, monkeypatch):
    r = await _ask_chat(monkeypatch, {"response": "None answered.", "model": "none"})
    body = json.loads(r.body)
    assert r.status_code == 503 and body["success"] is False
    assert body["error"] == {"type": "all_models_failed", "message": "None answered."}


async def test_chat_says_when_the_picked_model_was_not_used(open_doors, monkeypatch):
    good = {"response": "Blue", "model": "m", "cache_hit": True}
    r = await _ask_chat(monkeypatch, good, model_override="banana")
    assert r["success"] and r["meta"]["note"].startswith("Banana is no longer offered")
    assert "note" not in (await _ask_chat(monkeypatch, good))["meta"]


# ── goals ─────────────────────────────────────────────────────────────────────

async def test_every_linked_chat_is_kept_and_only_own_chats_link(monkeypatch):
    monkeypatch.setattr(goals, "_row", lambda g: g.linked_conversation_ids)
    first  = [str(uuid.uuid4())]
    goal   = types.SimpleNamespace(id=uuid.uuid4(), user_id=1, linked_conversation_ids=first)
    mine   = types.SimpleNamespace(id=uuid.uuid4(), user_id=1)
    theirs = types.SimpleNamespace(id=uuid.uuid4(), user_id=2)
    db = Db(goal, mine, theirs)
    assert await goals.link_conversation(str(goal.id), str(mine.id), db, ME) == [first[0], str(mine.id)]
    assert len(first) == 1 and db.saved == 1  # the old list is untouched, so the change is noticed
    for other in (theirs.id, uuid.uuid4()):
        with pytest.raises(HTTPException) as e:
            await goals.link_conversation(str(goal.id), str(other), db, ME)
        assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        await goals.list_goals("banana", db, ME)
    assert e.value.status_code == 422


# ── memory, export, calendar ──────────────────────────────────────────────────

def test_a_memory_export_with_no_summary_can_be_imported():
    assert MemoryUpdate(content="x", project_summary=None).project_summary is None


async def test_unknown_export_format_is_refused():
    with pytest.raises(HTTPException) as e:
        await crud.export_conversation(str(uuid.uuid4()), "banana", Db(), ME)
    assert e.value.status_code == 422


@pytest.mark.parametrize("title,plain", [
    ("Kiln notes", "Kiln notes.md"), ("窯の温度", "conversation.md"), ('a"b\r\nX: y', "abX: y.md"), (None, "conversation.md")])
def test_any_title_makes_a_safe_download_name(title, plain):
    h = crud._download_as(title, "md")["Content-Disposition"]
    h.encode("latin-1")
    assert f'filename="{plain}"' in h and "\r" not in h and "\n" not in h


@pytest.mark.parametrize("answer,ok", [
    ("Created event: Tea (id=1)", True), ("Google Calendar not connected. Please connect via the Integrations panel.", False)])
async def test_calendar_says_when_nothing_was_made(monkeypatch, answer, ok):
    import llm.tools.calendar as cal

    async def made(*a, **k):
        return answer
    monkeypatch.setattr(cal, "_calendar_create_event", made)
    body = integrations.CalendarExecuteBody(op="create", args={"summary": "Tea", "start": "a", "end": "b"})
    if ok:
        assert (await integrations.calendar_execute(body, ME, None))["ok"]
        return
    with pytest.raises(HTTPException) as e:
        await integrations.calendar_execute(body, ME, None)
    assert e.value.status_code == 400 and e.value.detail == answer


async def test_calendar_names_what_is_missing():
    body = integrations.CalendarExecuteBody(op="create", args={"summary": "Tea"})
    with pytest.raises(HTTPException) as e:
        await integrations.calendar_execute(body, ME, None)
    assert e.value.detail == "Missing: start, end."


# ── response times ────────────────────────────────────────────────────────────

def test_average_response_time_is_counted():
    from observability import metrics_api
    from observability.prom_metrics import MODEL_LATENCY, REQUEST_LATENCY
    before = metrics_api.latency()["total_requests"]
    REQUEST_LATENCY.observe(2)
    assert metrics_api.latency()["total_requests"] == before + 1
    assert metrics_api.latency()["avg_request_latency_ms"] > 0
    MODEL_LATENCY.labels(model="t").observe(1)
    MODEL_LATENCY.labels(model="t").observe(3)
    assert metrics_api._model_latency_stats("t") == {"avg_latency_ms": 2000.0, "observations": 2}


# ── /v1: every use counts ─────────────────────────────────────────────────────

@pytest.fixture
def counted(open_doors, monkeypatch):
    rows = []

    async def record(_db, user_id, **k):
        rows.append(k)
    monkeypatch.setattr(compat, "record_stateless_usage", record)
    return rows


async def test_v1_usage_counts_even_without_text(counted, monkeypatch):
    monkeypatch.setattr(compat.nim, "call_stream", _model({"__usage__": {"completion_tokens": 900}}))
    with pytest.raises(HTTPException):
        await _ask_v1(stream=True)
    assert [r["usage"] for r in counted] == [{"completion_tokens": 900}]


async def test_v1_usage_before_the_text_is_kept(counted, monkeypatch):
    monkeypatch.setattr(compat.nim, "call_stream", _model({"__usage__": {"completion_tokens": 7}}, "Blue"))
    await _lines(await _ask_v1(stream=True))
    assert [(r["usage"], r["response_text"]) for r in counted] == [({"completion_tokens": 7}, "Blue")]


async def test_v1_reader_leaving_half_way_still_counts(counted, monkeypatch):
    monkeypatch.setattr(compat.nim, "call_stream", _model("One ", "two ", "three"))
    answer = (await _ask_v1(stream=True)).body_iterator
    for _ in range(3):
        await answer.__anext__()
    await answer.aclose()
    assert [r["response_text"] for r in counted] == ["One two "]


async def test_v1_keeps_to_the_model_limit(counted, monkeypatch):
    async def busy(model, username):
        raise HTTPException(status_code=429, detail=f"{username} {model}")
    monkeypatch.setattr(compat, "check_model_rate", busy)
    with pytest.raises(HTTPException) as e:
        await _ask_v1(model="gpt-4o")
    assert e.value.status_code == 429 and e.value.detail == f"me {compat.MODELS['reasoning']}"
