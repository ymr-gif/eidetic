"""Who may share a prompt template with everyone, and what it may hold."""
import os
import sys
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import config
from api import templates
from auth.router import me

NOW = datetime.now(timezone.utc)


def _user(name):
    return SimpleNamespace(id=7, username=name, role="user")


def _db(row=None):
    db = AsyncMock()

    def add(t):
        t.id, t.created_at, t.updated_at = uuid.uuid4(), NOW, NOW

    db.add = MagicMock(side_effect=add)
    db.get.return_value = row
    return db


def _saved(shared=False):
    return SimpleNamespace(id=uuid.uuid4(), user_id=7, name="n", description=None, content="c",
                           is_shared=shared, created_at=NOW, updated_at=NOW)


async def _create(name, **kw):
    db = _db()
    body = templates.TemplateCreate(**{"name": "n", "content": "Be brief.", **kw})
    return await templates.create_template(body, db, _user(name)), db


async def _update(name, row, **kw):
    db = _db(row)
    return await templates.update_template(str(row.id), templates.TemplateUpdate(**kw), db, _user(name)), db


@pytest.mark.parametrize("name", ["demo_ab12cd34", config.DEMO_SEED_USERNAME])
async def test_demo_account_cannot_share_a_new_template(name):
    with pytest.raises(HTTPException) as e:
        await _create(name, is_shared=True)
    assert e.value.status_code == 403


async def test_demo_account_cannot_share_later():
    with pytest.raises(HTTPException) as e:
        await _update("demo_ab12cd34", _saved(), is_shared=True)
    assert e.value.status_code == 403


async def test_demo_account_keeps_private_templates_and_can_unshare():
    out, db = await _create("demo_ab12cd34")
    assert out["is_shared"] is False
    db.commit.assert_awaited()
    out, _ = await _update("demo_ab12cd34", _saved(shared=True), is_shared=False)
    assert out["is_shared"] is False


async def test_normal_account_can_still_share():
    out, _ = await _create("someone", is_shared=True, content="Line one\n\tLine two")
    assert out["is_shared"] is True


@pytest.mark.parametrize("text", [
    "\U0001f469\u200d\U0001f4bb", "\u2764\ufe0f\u200d\U0001f525", "Step 1\ufe0f\u20e3",
    "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", "caf\u00e9 \u65e5\u672c\u8a9e \ud55c\uad6d\uc5b4",
])
async def test_emoji_and_other_languages_are_fine(text):
    out, _ = await _create("someone", is_shared=True, content=text)
    assert out["is_shared"] is True


@pytest.mark.parametrize("ch", [
    "\u200b", "\u202e", "\x07", "\U000e0041", "\u00ad", "\u2062", "\u3164", "\ufe01", "\U000e0100",
    "\ue000", "\u200d", "\u200c\u200d", " \U0001f600\ufe0f\ufe0f\u200d", "\U0001f600\u200d\u200d\u200d",
])
async def test_shared_text_has_nothing_unseen(ch):
    with pytest.raises(HTTPException) as e:
        await _create("someone", is_shared=True, content=f"Be brief.{ch}")
    assert e.value.status_code == 422
    with pytest.raises(HTTPException):
        await _update("someone", _saved(shared=True), content=f"Be brief.{ch}")


def test_length_has_a_limit():
    with pytest.raises(ValidationError):
        templates.TemplateCreate(name="n", content="x" * 20_001)
    with pytest.raises(ValidationError):
        templates.TemplateUpdate(content="x" * 20_001)


async def test_me_returns_the_accounts_own_email():
    user = SimpleNamespace(username="someone", email="someone@example.com", role="user",
                           api_key=None, has_onboarded=True)
    assert (await me(user))["email"] == "someone@example.com"
