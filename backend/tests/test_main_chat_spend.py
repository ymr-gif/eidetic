"""Main chat: answers count toward the spending limit, also when stopped, broken
off, using tools, or left half way. Unit tier: fake model and DB."""
import asyncio
import os
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import config
from api.chat import stream as chat
from api.chat.schemas import ChatRequest
from llm.service import stream as svc
from models import Conversation, Message, User

USAGE = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
TOOL  = {"__tool_calls__": [{"id": "c1", "type": "function", "function": {"name": "made_up_tool", "arguments": "{}"}}]}


async def _nothing(*_a, **_k):
    return None


class _OwnSession:
    async def __aenter__(self): return MagicMock()
    async def __aexit__(self, *a): return False


@pytest.fixture
def ask(monkeypatch):
    """Start one chat turn. Each round is what the model gives for one call.
    Returns (page stream, messages saved on the chat, rows written to the usage record)."""
    async def start(*rounds, db_fails=False):
        left, saved, ledger = iter(rounds), [], []

        async def call_stream(*_a):
            for piece in next(left):
                if isinstance(piece, Exception):
                    raise piece
                yield piece

        async def record(_db, user_id, **kw):
            await asyncio.sleep(0)   # a real write takes a moment
            ledger.append((user_id, kw["model"], kw["response_text"], kw["usage"]))

        conv = Conversation(id=uuid.uuid4(), user_id=7, title="clay")
        db = MagicMock(info={})
        db.add.side_effect = saved.append
        for name in ("commit", "flush", "rollback", "execute"):
            setattr(db, name, AsyncMock())
        db.execute.return_value = MagicMock(scalar_one=lambda: 3)
        db.scalar = AsyncMock(return_value=None)   # no connected services
        if db_fails:
            db.commit.side_effect = RuntimeError("database is gone")

        ctx = {"history": [], "memory_sheet": "", "project_summary": "", "history_summary": "",
               "retrieved": [], "file_chunks": [], "file_names": [], "file_ids": []}
        patches = {
            chat: {"_check_cost_cap": _nothing, "check_model_rate": _nothing, "record_stateless_usage": record,
                   "AsyncSessionLocal": _OwnSession, "_resolve_conversation": AsyncMock(return_value=(conv, None)),
                   "_build_stream_context": AsyncMock(return_value=ctx), "_embed_exchange": _nothing,
                   "_auto_title": _nothing, "_generate_proactive": _nothing, "update_memory": _nothing,
                   "resolve_effective_model": lambda *_a: ("small", None)},
            svc: {"call_stream": call_stream, "execute_tool": AsyncMock(return_value="found it"),
                  "get_cached_response": _nothing, "set_cached_response": _nothing,
                  "check_promotion_for_failed_model": _nothing, "with_pick": lambda *_a: ["small"]},
        }
        for module, names in patches.items():
            for name, value in names.items():
                monkeypatch.setattr(module, name, value)
        monkeypatch.setattr(chat.catalog_cache, "ensure_fresh", _nothing)
        monkeypatch.setattr(chat.role_state, "ensure_fresh", _nothing)
        import core.arq_pool
        import llm.graph_memory
        monkeypatch.setattr(core.arq_pool, "get_arq_pool", lambda: None)
        monkeypatch.setattr(llm.graph_memory, "extract_and_store", _nothing)

        response = await chat.chat_stream(
            ChatRequest(message="tell me about clay"), SimpleNamespace(state=SimpleNamespace(request_id="r")),
            User(id=7, username="demo_ab12cd34", is_active=True), db, None)
        return response.body_iterator, saved, ledger
    return start


async def _read_all(page):
    return "".join([piece async for piece in page])


def _answers(saved):
    return [m for m in saved if isinstance(m, Message) and m.role == "assistant"]


@pytest.mark.asyncio
async def test_a_finished_answer_is_counted_once(ask):
    page, saved, ledger = await ask(["hello", {"__usage__": USAGE}])
    assert '"done"' in await _read_all(page)
    assert _answers(saved)[0].total_tokens == 150
    assert ledger == []


@pytest.mark.asyncio
async def test_steps_before_the_last_are_counted(ask):
    page, saved, ledger = await ask([TOOL, {"__usage__": USAGE}], ["hello", {"__usage__": USAGE}])
    await _read_all(page)
    assert _answers(saved)[0].total_tokens == 150
    assert ledger == [(7, "small", "", USAGE)]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["closed", "cancelled"])
async def test_an_answer_the_reader_left_is_counted(ask, how):
    page, _, ledger = await ask(["half an ", "answer", {"__usage__": USAGE}])

    async def read_until_text():
        async for piece in page:
            if "half an " in piece:
                if how == "closed":
                    return
                await asyncio.sleep(60)

    task = asyncio.create_task(read_until_text())
    await asyncio.sleep(0.05)
    if how == "cancelled":
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await page.aclose()
    await asyncio.gather(*chat._saving)
    assert ledger == [(7, "small", "half an ", None)]


@pytest.mark.asyncio
async def test_a_reader_leaving_while_the_model_writes_is_counted(ask, monkeypatch):
    page, _, ledger = await ask([])

    async def slow(*_a):
        yield "half"
        await asyncio.sleep(60)
    monkeypatch.setattr(svc, "call_stream", slow)

    task = asyncio.create_task(_read_all(page))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.gather(*chat._saving)
    assert ledger == [(7, "small", "half", None)]


@pytest.mark.asyncio
async def test_a_reader_leaving_before_the_first_word_is_counted(ask, monkeypatch):
    page, _, ledger = await ask([])

    async def thinking(*_a):
        await asyncio.sleep(60)
        yield "never"
    monkeypatch.setattr(svc, "call_stream", thinking)

    task = asyncio.create_task(_read_all(page))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.gather(*chat._saving)
    assert ledger == [(7, "small", "", None)]


@pytest.mark.asyncio
async def test_an_answer_stopped_for_its_length_is_counted(ask, monkeypatch):
    monkeypatch.setattr(config, "STREAM_MAX_TURN_TOKENS", 10)
    page, _, ledger = await ask(["x" * 400, "more"])
    assert svc.TOO_LONG in await _read_all(page)
    assert ledger == [(7, "small", "x" * 400, None)]


@pytest.mark.asyncio
async def test_an_answer_that_broke_off_is_counted(ask):
    page, _, ledger = await ask(["half", RuntimeError("line dropped")])
    await _read_all(page)
    assert ledger == [(7, "small", "half", None)]


@pytest.mark.asyncio
async def test_a_model_that_gave_nothing_costs_nothing(ask):
    page, _, ledger = await ask([RuntimeError("circuit_open")])
    await _read_all(page)
    assert ledger == []


@pytest.mark.asyncio
async def test_an_answer_that_could_not_be_saved_is_counted(ask):
    page, _, ledger = await ask(["hello", {"__usage__": USAGE}], db_fails=True)
    await _read_all(page)
    assert ledger == [(7, "small", "hello", USAGE)]


def test_pictures_are_left_out_of_the_guess():
    assert svc._text_of([{"content": "a"}, {"content": [{"type": "text", "text": "b"}, {"type": "image_url", "image_url": {"url": "x" * 999}}]},
                         {"content": None}]) == "a\nb\n"
