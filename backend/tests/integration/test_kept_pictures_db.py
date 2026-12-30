"""A picture's words belong to one chat of one account, and leave with it.
Marker: infra (real Postgres from DATABASE_URL; removes what it makes)."""
import asyncio
import io
import json
import os
import secrets
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from api.chat.helpers import _resolve_conversation
from api.chat.schemas import ChatRequest
from api.conversations.crud import delete_conversation, export_conversation, get_messages
from api.export import _build_zip
from llm.pictures import NOTE
from llm.service import kept_pictures as kept
from models import Conversation, Message, User
from services import demo

pytestmark = pytest.mark.infra

CODE = "heron-" + secrets.token_hex(8)      # new each run: other rows in the database never match
SECRET = f"Canoe $11 per hour, code word {CODE}"


def _run(test):
    async def go():
        engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=NullPool,
                                     connect_args={"statement_cache_size": 0})
        try:
            async with AsyncSession(engine, expire_on_commit=False) as db:
                made: list[int] = []
                try:
                    await test(db, made)
                finally:
                    await db.rollback()
                    for user_id in made:
                        await db.execute(text("DELETE FROM users WHERE id = :i"), {"i": user_id})
                    await db.commit()
        finally:
            await engine.dispose()
    loop = asyncio.new_event_loop()     # asyncio.run would leave later tests without a loop
    try:
        loop.run_until_complete(go())
    finally:
        loop.close()


async def _user(db, made, prefix="kept_"):
    user = User(username=prefix + secrets.token_hex(6), hashed_password="x", role="user", is_active=True)
    db.add(user)
    await db.commit()
    made.append(user.id)
    return user


async def _chat(db, user, *turns):
    """Each turn: (question, its render_meta, answer, the answer's activity_trace)."""
    conv = Conversation(user_id=user.id, title="boats")
    db.add(conv)
    await db.flush()
    at = datetime.now(timezone.utc) - timedelta(hours=1)
    for n, (question, meta, answer, trace) in enumerate(turns):
        when = at + timedelta(seconds=n)        # a question and its answer share one time
        db.add(Message(conversation_id=conv.id, role="user", content=question, render_meta=meta, created_at=when))
        db.add(Message(conversation_id=conv.id, role="assistant", content=answer,
                       activity_trace=trace, created_at=when))
    await db.commit()
    return conv


def _sent(words=SECRET):
    return ("what is this?", {"picture": {"text": words}}, NOTE + "\n\nA price list.", [{"stage": "ocr"}])


def test_each_picture_is_found_once_in_order():
    async def test(db, made):
        user = await _user(db, made)
        conv = await _chat(
            db, user,
            ("old, read here", None, NOTE + "\n\nPrices.", None),
            ("old, seen by NVIDIA", None, "A dog.",
             [{"stage": "route", "detail": "Routing → model (vision)", "level": "info"}]),
            ("plain", None, "Sure, (vision) is a word.", [{"stage": "route", "detail": "Routing → small"}]),
            _sent(),
            ("plain again", None, "Yes.", None),
            ("unreadable", {"picture": {"text": ""}}, "I couldn't read it.", None),
        )
        assert await kept.load(db, conv.id) == [
            {"asked": "", "text": ""}, {"asked": "", "text": ""},
            {"asked": "what is this?", "text": SECRET}, {"asked": "unreadable", "text": ""}]
        assert await kept.load(db, (await _chat(db, user, ("hi", None, "Hello.", None))).id) == []
        after = await _chat(db, user, ("next", {"pictures_lost": True}, "Send it again.", None))
        assert await kept.load(db, after.id) == [{"asked": "", "text": ""}]
    _run(test)


def test_another_account_cannot_reach_the_words():
    async def test(db, made):
        owner, other = await _user(db, made), await _user(db, made)
        conv = await _chat(db, owner, _sent())
        with pytest.raises(HTTPException) as stopped:
            await _resolve_conversation(ChatRequest(message="what?", conversation_id=str(conv.id)), other, db)
        assert stopped.value.status_code == 404
        with pytest.raises(HTTPException):
            await get_messages(str(conv.id), db=db, current_user=other)
    _run(test)


def test_the_words_are_in_no_export_and_no_message_list():
    async def test(db, made):
        user = await _user(db, made)
        conv = await _chat(db, user, _sent())
        listed = await get_messages(str(conv.id), db=db, current_user=user)
        assert SECRET not in json.dumps(listed, default=str)
        for fmt in ("json", "md"):
            out = await export_conversation(str(conv.id), format=fmt, db=db, current_user=user)
            body = getattr(out, "body", b"")
            if not body:
                body = b"".join([p if isinstance(p, bytes) else p.encode() async for p in out.body_iterator])
            assert b"A price list." in body and CODE.encode() not in body
        with zipfile.ZipFile(io.BytesIO((await _build_zip(user.id, db)).getvalue())) as z:
            everything = b"".join(z.read(n) for n in z.namelist())
        assert b"A price list." in everything and CODE.encode() not in everything
    _run(test)


async def _rows_with_the_words(db):
    return (await db.execute(text(
        "SELECT count(*) FROM messages WHERE render_meta::text LIKE :w"), {"w": f"%{CODE}%"})).scalar_one()


def test_deleting_the_chat_removes_the_words():
    async def test(db, made):
        user = await _user(db, made)
        conv = await _chat(db, user, _sent())
        assert await _rows_with_the_words(db) == 1
        await delete_conversation(str(conv.id), db=db, current_user=user)
        assert await _rows_with_the_words(db) == 0
    _run(test)


@pytest.mark.parametrize("how", ["demo clean-up", "account deleted"])
def test_removing_the_account_removes_the_words(how):
    async def test(db, made):
        user = await _user(db, made, prefix=demo.DEMO_USERNAME_PREFIX)
        await _chat(db, user, _sent())
        assert await _rows_with_the_words(db) == 1
        if how == "demo clean-up":
            await demo._purge_demo_user(db, user.id)
        else:
            await db.execute(text("DELETE FROM users WHERE id = :i"), {"i": user.id})
            await db.commit()
        assert await _rows_with_the_words(db) == 0
    _run(test)
