"""Chat titles name the topic of the question, and people can rename a chat."""
import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.chat import background
from api.conversations.crud import ConversationPatch, patch_conversation
from models import Conversation

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("raw, title", [
    ('"Clay kiln temperatures"', "Clay kiln temperatures"),
    ("Title: Trip to Cebu.", "Trip to Cebu"),
    ("**Glaze recipes**\n\nThis title names the topic.", "Glaze recipes"),
    ("\n  # Notes  on   ash ;", "Notes on ash"),
    ('...\n"Kiln"', "Kiln"),
    ("", ""), (None, ""),
])
def test_only_the_title_itself_is_kept(raw, title):
    assert background._clean_title(raw) == title


def test_the_title_is_written_from_the_question_only(monkeypatch):
    asked = {}

    async def call(**kw):
        asked.update(kw)
        return {"content": ""}
    monkeypatch.setattr("llm.nim.call", call)
    asyncio.run(background._auto_title(uuid.uuid4(), "Who owns the Vessary kiln?"))
    assert "Who owns the Vessary kiln?" in asked["messages"][0]["content"]


def _rename(title):
    conv = Conversation(id=uuid.uuid4(), user_id=1, title="Old")
    done = []

    async def get(*_):
        return conv

    async def commit():
        done.append(1)
    out = asyncio.run(patch_conversation(
        str(conv.id), ConversationPatch(title=title), SimpleNamespace(get=get, commit=commit), SimpleNamespace(id=1)))
    return out["title"], conv.title, len(done)


def test_a_chat_can_be_renamed():
    assert _rename("  Kiln\n notes\x00 ") == ("Kiln notes", "Kiln notes", 1)


@pytest.mark.parametrize("title", ["", "  \n ", None])
def test_an_empty_name_is_refused(title):
    with pytest.raises(HTTPException) as e:
        _rename(title)
    assert e.value.status_code == 422


def test_a_name_that_does_not_fit_is_refused():
    with pytest.raises(ValidationError):
        ConversationPatch(title="x" * 101)
