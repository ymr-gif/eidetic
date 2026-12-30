"""Compare mode, scheduled prompts, webhooks, /v1 and deleted chats count toward
the account's spending limit. Unit tier: mocked DB, no model calls."""
import os
import sys
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import config
from api import compat, scheduled_prompts, webhooks
from api.chat import helpers, stream, usage_ledger
from api.conversations import crud
from llm.service import compare
from models import Conversation, Message, ScheduledPrompt, ScheduledPromptRun, User, WebhookEvent
from services import arq_worker, scheduler_worker

MODEL = config.MODELS["llama"]
OVER = AsyncMock(side_effect=HTTPException(status_code=402, detail="Cost cap reached"))


class _Session:
    """Stands in for AsyncSessionLocal(): returns one prepared session."""
    def __init__(self, db): self.db = db
    def __call__(self): return self
    async def __aenter__(self): return self.db
    async def __aexit__(self, *a): return False


def _db(**by_type):
    db = MagicMock()
    db.get = AsyncMock(side_effect=lambda cls, _id: by_type.get(cls.__name__))
    for name in ("commit", "flush", "rollback", "refresh", "delete", "execute"):
        setattr(db, name, AsyncMock())
    return db


def _user():
    return User(id=7, username="demo_ab12cd34", is_active=True, webhook_token=uuid.uuid4())


# ── compare mode ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_compare_reports_usage_and_only_sends_text_as_tokens(monkeypatch):
    async def fake_stream(model, msgs, rid, params):
        yield "hello"
        yield {"__usage__": {"prompt_tokens": 3, "completion_tokens": 4}}
    monkeypatch.setattr(compare, "call_stream", fake_stream)
    events = [e async for e in compare.compare_streams("q", [], None, "r", models=[MODEL])]
    assert [e["content"] for e in events if e["type"] == "token"] == ["hello"]
    assert [e["usage"] for e in events if e["type"] == "usage"] == [{"prompt_tokens": 3, "completion_tokens": 4}]


@pytest.mark.asyncio
async def test_each_compared_model_is_recorded(monkeypatch):
    record = AsyncMock()
    monkeypatch.setattr(stream, "record_stateless_usage", record)
    monkeypatch.setattr(stream, "AsyncSessionLocal", _Session(_db()))
    await stream._record_compare_usage(7, "q", {"a": "text"}, {"a": {"prompt_tokens": 1}, "b": {"prompt_tokens": 2}})
    assert {c.kwargs["model"] for c in record.await_args_list} == {"a", "b"}


# ── deleted chats ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cost_of_a_deleted_chat_moves_to_the_ledger(monkeypatch):
    last = datetime(2026, 12, 1, tzinfo=timezone.utc)
    conv = Conversation(id=uuid.uuid4(), user_id=7, title="private title")
    ledger = Conversation(id=uuid.uuid4(), user_id=7, title=usage_ledger.LEDGER_TITLE, is_archived=True)
    db = _db(Conversation=conv)
    db.execute.return_value = MagicMock(all=lambda: [(MODEL, 10, 20, 30, 0.35, last)])
    monkeypatch.setattr(usage_ledger, "_ledger_conversation", AsyncMock(return_value=ledger))
    order = []
    db.add.side_effect = lambda m: order.append(m)
    db.delete.side_effect = lambda c: order.append("deleted")

    await crud.delete_conversation(str(conv.id), db, _user())

    row = order[0]
    assert isinstance(row, Message) and order[1] == "deleted"
    assert (row.conversation_id, row.cost_usd, row.created_at, row.role) == (ledger.id, 0.35, last, "assistant")
    assert "private" not in row.content


@pytest.mark.asyncio
async def test_the_ledger_itself_can_not_be_deleted():
    ledger = Conversation(id=uuid.uuid4(), user_id=7, title=usage_ledger.LEDGER_TITLE, is_archived=True)
    db = _db(Conversation=ledger)
    with pytest.raises(HTTPException) as e:
        await crud.delete_conversation(str(ledger.id), db, _user())
    assert e.value.status_code == 409
    db.delete.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("archived, title, status", [
    (True, "mine", 409),                       # the record itself
    (False, usage_ledger.LEDGER_TITLE, 422),   # a chat that wants its name
    (False, f"  {usage_ledger.LEDGER_TITLE} ", 422),
])
async def test_no_chat_can_pose_as_the_ledger(archived, title, status):
    conv = Conversation(id=uuid.uuid4(), user_id=7, is_archived=archived,
                        title=usage_ledger.LEDGER_TITLE if archived else "clay")
    before = conv.title
    with pytest.raises(HTTPException) as e:
        await crud.patch_conversation(str(conv.id), crud.ConversationPatch(title=title), _db(Conversation=conv), _user())
    assert e.value.status_code == status and conv.title == before


@pytest.mark.asyncio
async def test_a_chat_that_only_has_the_name_is_not_used_as_the_ledger():
    from sqlalchemy.dialects import postgresql
    db = _db()
    db.execute.return_value = MagicMock(scalars=lambda: MagicMock(first=lambda: None))
    ledger = await usage_ledger._ledger_conversation(db, 7)
    assert usage_ledger.is_ledger(ledger)
    assert "is_archived IS true" in str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert not usage_ledger.is_ledger(Conversation(title=usage_ledger.LEDGER_TITLE))


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, counted", [
    ({"ok": True, "content": "NONE", "usage": {"prompt_tokens": 9}}, 1),
    ({"ok": False, "error": "failed", "content": None}, 0),
])
async def test_an_insight_is_counted_also_when_it_says_nothing(monkeypatch, answer, counted):
    import core.db
    from llm import agency
    record = AsyncMock()
    monkeypatch.setattr(usage_ledger, "record_stateless_usage", record)
    monkeypatch.setattr(core.db, "AsyncSessionLocal", _Session(_db()))
    monkeypatch.setattr(agency, "call", AsyncMock(return_value=answer))
    assert await agency.generate_user_insight(7, "", "", hint="kiln") is None
    assert record.await_count == counted
    if counted:
        assert record.await_args.kwargs["endpoint"] == usage_ledger.SCHEDULED_ENDPOINT
        assert record.await_args.kwargs["usage"] == {"prompt_tokens": 9}


# ── scheduled prompts ────────────────────────────────────────────────────────

def _schedule():
    s = ScheduledPrompt(id=uuid.uuid4(), user_id=7, name="s", prompt="p", cron_expr="0 0 * * *")
    return s, ScheduledPromptRun(id=uuid.uuid4(), scheduled_prompt_id=s.id, status="running")


@pytest.mark.asyncio
async def test_scheduled_prompt_does_not_run_over_the_limit(monkeypatch):
    s, run = _schedule()
    model = AsyncMock()
    monkeypatch.setattr(scheduler_worker, "AsyncSessionLocal", _Session(_db(ScheduledPrompt=s, ScheduledPromptRun=run, User=_user())))
    monkeypatch.setattr(scheduler_worker, "nim_call", model)
    monkeypatch.setattr(helpers, "_check_cost_cap", OVER)
    await scheduler_worker.execute_scheduled_prompt(s.id, run.id)
    model.assert_not_awaited()
    assert (run.status, run.error) == ("error", "Cost cap reached")


@pytest.mark.asyncio
async def test_scheduled_prompt_is_recorded(monkeypatch):
    s, run = _schedule()
    record = AsyncMock()
    monkeypatch.setattr(scheduler_worker, "AsyncSessionLocal", _Session(_db(ScheduledPrompt=s, ScheduledPromptRun=run, User=_user())))
    monkeypatch.setattr(scheduler_worker, "nim_call", AsyncMock(return_value={"ok": True, "content": "hi", "usage": {"prompt_tokens": 5}}))
    monkeypatch.setattr(scheduler_worker, "process_file_async", AsyncMock())
    monkeypatch.setattr(scheduler_worker._storage, "save_text", AsyncMock(return_value=("/x", 2, "h")))
    monkeypatch.setattr(helpers, "_check_cost_cap", AsyncMock())
    monkeypatch.setattr(usage_ledger, "record_stateless_usage", record)
    await scheduler_worker.execute_scheduled_prompt(s.id, run.id)
    assert run.status == "success"
    assert record.await_args.args[1] == 7 and record.await_args.kwargs["usage"] == {"prompt_tokens": 5}


@pytest.mark.asyncio
async def test_run_now_is_refused_over_the_limit(monkeypatch):
    s, _ = _schedule()
    db = _db(ScheduledPrompt=s)
    monkeypatch.setattr(scheduled_prompts, "_check_cost_cap", OVER, raising=False)
    monkeypatch.setattr(scheduler_worker, "execute_scheduled_prompt", AsyncMock())
    with pytest.raises(HTTPException) as e:
        await scheduled_prompts.trigger_run(str(s.id), db, _user())
    assert e.value.status_code == 402
    db.add.assert_not_called()


# ── webhooks ─────────────────────────────────────────────────────────────────

def _webhook_db():
    db = _db()
    db.execute.return_value = MagicMock(scalar_one_or_none=_user)
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("payload,hits,status", [({"m": "A" * 50_000}, 1, 413), ({"m": "a"}, 31, 429)])
async def test_webhook_refuses_big_and_too_many_events(monkeypatch, payload, hits, status):
    monkeypatch.setattr("rate_limiter.window.hit", AsyncMock(return_value=hits))
    monkeypatch.setattr(webhooks, "get_arq_pool", lambda: AsyncMock())
    db = _webhook_db()
    with pytest.raises(HTTPException) as e:
        await webhooks.receive_webhook(uuid.uuid4(), webhooks.WebhookPayload(event_type="reminder", payload=payload), db)
    assert e.value.status_code == status
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_webhook_job_does_not_call_the_model_over_the_limit(monkeypatch):
    import llm.agency
    row = WebhookEvent(id=uuid.uuid4(), user_id=7, event_type="reminder", payload={"message": "m"}, status="pending")
    model = AsyncMock(return_value=None)
    monkeypatch.setattr(arq_worker, "AsyncSessionLocal", _Session(_db(WebhookEvent=row, User=_user())))
    monkeypatch.setattr(llm.agency, "generate_user_insight", model)
    monkeypatch.setattr(helpers, "_check_cost_cap", OVER)
    await arq_worker.process_webhook_job({}, event_id=str(row.id))
    model.assert_not_awaited()
    assert row.status == "processed"


# ── /v1 ──────────────────────────────────────────────────────────────────────

def test_v1_shares_the_chat_request_limit():
    route = next(r for r in compat.router.routes if r.path == "/v1/chat/completions")
    assert any(d.call.__qualname__.startswith("rate_limiter.") for d in route.dependant.dependencies)


@pytest.mark.asyncio
async def test_scheduled_runs_do_not_keep_a_demo_account_alive():
    """Their rows are spending, not a sign that the visitor is still there."""
    from sqlalchemy.dialects import postgresql

    from services import demo

    db = AsyncMock()
    db.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    await demo.reap_idle_demos(db)
    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert usage_ledger.LEDGER_TITLE in sql and f"[{usage_ledger.SCHEDULED_ENDPOINT}]" in sql
