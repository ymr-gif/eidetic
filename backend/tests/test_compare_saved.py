"""A Compare chat is saved, so it can be opened again."""
import asyncio
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from api.chat import stream as chat
from api.chat.schemas import ChatRequest
from api.conversations import crud
from llm.service.compare import NO_ANSWER
from models import Conversation, Message, User

pytestmark = pytest.mark.unit

USER  = User(id=7, username="demo_ab12cd34", is_active=True)
CARDS = [{"id": "x/a", "label": "A"}, {"id": "x/b", "label": "B"}]
START = {"type": "compare_start", "models": CARDS}
DONE  = {"type": "done", "compare": True, "model": "compare"}


def _token(model, text):
    return {"type": "token", "model": model, "content": text}


@pytest.fixture
def compare(monkeypatch):
    """compare(*events) -> (the page's stream, everything saved, spend that was counted)"""
    async def start(*events, save_fails=False, count_fails=False, **found):
        saved, counted = [], []
        conv = Conversation(id=uuid.uuid4(), user_id=7, title="t")

        def session(fails=False):
            db = MagicMock(info={})
            db.add.side_effect = saved.append
            db.commit = AsyncMock(side_effect=RuntimeError("the chat was deleted") if fails else None)
            return db

        class _OwnSession:
            async def __aenter__(self): return session(save_fails)
            async def __aexit__(self, *a): return False

        async def compare_streams(*_a, **_k):
            for event in events:
                await asyncio.sleep(0)
                yield dict(event)

        async def record(_uid, _prompt, replies, _usage):
            if count_fails:
                raise RuntimeError("no ledger")
            counted.append(dict(replies))

        nothing = AsyncMock(return_value=None)
        ctx = {"history": [], "memory_sheet": "", "project_summary": "", "history_summary": "",
               "retrieved": [], "file_chunks": [], "file_names": [], "file_ids": [], **found}
        for name, value in {
            "_check_cost_cap": nothing, "AsyncSessionLocal": _OwnSession, "_record_compare_usage": record,
            "_resolve_conversation": AsyncMock(return_value=(conv, None)),
            "_build_stream_context": AsyncMock(return_value=ctx),
            "resolve_effective_model": lambda *_a: (None, None),
            "resolve_compare_models": lambda *_a: ["x/a", "x/b"],
        }.items():
            monkeypatch.setattr(chat, name, value)
        monkeypatch.setattr(chat.service, "compare_streams", compare_streams)
        monkeypatch.setattr(chat.catalog_cache, "ensure_fresh", nothing)
        monkeypatch.setattr(chat.role_state, "ensure_fresh", nothing)

        response = await chat.chat_stream(
            ChatRequest(message="which one?", compare=True),
            SimpleNamespace(state=SimpleNamespace(request_id="r")), USER, session(), None)
        return response.body_iterator, saved, counted
    return start


async def _read_all(page):
    return [json.loads(piece[6:]) async for piece in page]


@pytest.mark.asyncio
async def test_question_and_answers_are_saved(compare):
    page, saved, counted = await compare(START, _token("x/a", "Yel"), _token("x/b", "Blue"), _token("x/a", "low"), DONE)
    assert [m.role for m in saved] == ["user"]   # the question first, in a write of its own
    events = await _read_all(page)
    assert events[-1]["conversation_id"] == str(saved[0].conversation_id)
    question, answer = saved
    assert (question.content, answer.role, answer.conversation_id) == ("which one?", "assistant", question.conversation_id)
    assert answer.content == "**A:**\n\nYellow\n\n**B:**\n\nBlue"
    assert answer.render_meta["compare"] == [
        {"id": "x/a", "label": "A", "text": "Yellow", "error": ""},
        {"id": "x/b", "label": "B", "text": "Blue", "error": ""}]
    assert answer.cost_usd is None and counted == [{"x/a": "Yellow", "x/b": "Blue"}]   # counted once, in the ledger


@pytest.mark.asyncio
async def test_a_model_that_failed_is_saved_with_its_reason(compare):
    page, saved, _ = await compare(
        START, _token("x/a", "Yellow"), {"type": "compare_error", "model": "x/b", "message": NO_ANSWER}, DONE)
    await _read_all(page)
    assert [c["error"] for c in saved[1].render_meta["compare"]] == ["", NO_ANSWER]


@pytest.mark.asyncio
async def test_what_was_written_is_saved_when_the_reader_leaves(compare):
    page, saved, counted = await compare(START, _token("x/a", "Yel"), _token("x/a", "low"), DONE)
    await anext(page)
    await anext(page)
    await page.aclose()
    cards = saved[1].render_meta["compare"]
    assert [c["text"] for c in cards] == ["Yel", ""]
    assert {c["error"] for c in cards} == {chat.LEFT_EARLY}
    assert counted == [{"x/a": "Yel"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", ["save_fails", "count_fails"])
async def test_the_answers_stay_on_screen_when_a_write_fails(compare, fails):
    page, _, _ = await compare(START, _token("x/a", "Yellow"), DONE, **{fails: True})
    assert [e["type"] for e in await _read_all(page)] == ["compare_start", "token", "done"]


@pytest.mark.asyncio
async def test_an_opened_chat_gets_the_cards_back():
    conv = Conversation(id=uuid.uuid4(), user_id=7, title="t")
    rows = [Message(role="user", content="q"),
            chat._compare_message(conv.id, CARDS, {"x/a": "Yellow"}, {})]
    db = MagicMock(get=AsyncMock(return_value=conv))
    db.execute = AsyncMock(return_value=MagicMock(scalars=lambda: MagicMock(all=lambda: rows)))
    question, answer = await crud.get_messages(str(conv.id), db, USER)
    assert question["compare"] is None
    assert [(c["label"], c["text"], c["error"]) for c in answer["compare"]] == [("A", "Yellow", ""), ("B", "", NO_ANSWER)]
    # a question and its answer can share one time: the question must come first
    assert "messages.role DESC" in str(db.execute.await_args.args[0])


@pytest.mark.asyncio
async def test_the_files_behind_the_answers_are_kept(compare):
    """A deleted file takes along what was remembered from it, so each answer names its files."""
    direct, earlier = str(uuid.uuid4()), str(uuid.uuid4())
    page, saved, _ = await compare(START, _token("x/a", "from the file"), DONE,
                                   file_chunks=[{"source_id": direct, "content": "text"}], inherited_files={earlier})
    async for _ in page:
        pass
    assert saved[-1].render_meta["files_read"] == sorted([direct, earlier])


@pytest.mark.asyncio
async def test_no_files_no_list(compare):
    page, saved, _ = await compare(START, _token("x/a", "hi"), DONE)
    async for _ in page:
        pass
    assert "files_read" not in saved[-1].render_meta
