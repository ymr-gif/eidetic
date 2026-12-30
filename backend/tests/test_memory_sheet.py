"""Approved facts stay in the memory sheet word for word, whatever a model answers."""
import asyncio
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from llm.summarizer import compact, memory
from llm.summarizer.sheet import APPROVED, apply_changes, approve, cut_words, model_sheet, own_words, pick_facts
from models import UserMemory

SHEET = "[USER]\nname: Ivy\nrole: potter\n[STACK]\nkiln: gas"
FULL  = SHEET + "\n[APPROVED]\nMy supplier is Fernglow."


def test_an_approved_fact_is_added_once():
    assert approve(SHEET, " My supplier\nis Fernglow. ") == FULL
    assert approve(FULL, "My supplier is Fernglow.") == FULL
    assert approve("", "I like tea") == "[APPROVED]\nI like tea"


def test_a_model_changes_only_the_lines_it_names():
    said = ["I live in Vigan now, and I sold the gas kiln for an electric one."]
    out  = apply_changes(FULL, "M1 ADD [USER] city: Vigan\nREMOVE 3\n- M1: ADD [STACK] kiln: electric", said)
    assert out == "[USER]\nname: Ivy\nrole: potter\ncity: Vigan\n[STACK]\nkiln: electric\n[APPROVED]\nMy supplier is Fernglow."


@pytest.mark.parametrize("reply", [
    None, "", "NO_UPDATE", "M1 NONE", "ADD [USER] NO_UPDATE", "[USER]\nname: Bob", "Sure! Here is the sheet.",
    "REMOVE 4", "REMOVE 0", "REMOVE My supplier is Fernglow.", "ADD [APPROVED] city: Vigan", "ADD [USER] NAME: IVY",
    "ADD [STACK] supplier: Fernglow",            # approved already
    "ADD [STACK] oven: convection, second hand",  # never said
    "ADD [PROJECT] summary: Ivy, potter, gas",     # only repeats the sheet
    "ADD [PROJECT] question: who sells kilns in Vigan?",
])
def test_these_answers_change_nothing(reply):
    assert apply_changes(FULL, reply, ["Who sells kilns in Vigan now?"]) == FULL


def test_a_fact_goes_only_when_a_message_speaks_of_a_change_to_it():
    assert apply_changes(FULL, "REMOVE 1\nREMOVE 3", ["What is a gas kiln?", "I moved the shelves."]) == FULL
    assert "kiln" not in apply_changes(FULL, "REMOVE 3", ["I no longer have a kiln"])
    # nothing shared with the old line, but a new one takes its place
    place = "[USER]\nplace: Vigan"
    assert apply_changes(place, "REMOVE 1\nADD [USER] place: Cebu", ["We moved to Cebu."]) == "[USER]\nplace: Cebu"


def test_a_new_line_replaces_the_one_it_corrects():
    out = apply_changes(FULL, "ADD [STACK] kiln: electric", ["Correction: I sold the gas kiln, it is electric now"])
    assert "kiln: electric" in out and "kiln: gas" not in out


def test_facts_may_be_put_a_little_differently():
    said = ["I teach chemistry in Davao", "From now on, no emojis please"]
    assert apply_changes("", "ADD [USER] job: chemistry teacher\nADD [CORRECTIONS] emojis: never", said) == \
        "[USER]\njob: chemistry teacher\n[CORRECTIONS]\nemojis: never"


def test_a_full_sheet_takes_no_more_facts():
    full = "[USER]\n" + "\n".join(f"k{i}: a b c" for i in range(125))
    assert apply_changes(full, "ADD [USER] one: more", ["one more"]) == full


def test_pasted_text_is_not_what_the_person_said():
    assert own_words("Summarize: 'Hi, my name is Greta and I run a bakery.'") == "Summarize:"
    assert own_words("Fix this:\n```\nname = 'Bob'\n```") == "Fix this:"
    assert own_words("What is bisque?") == ""
    assert own_words("I have a gas kiln, what cone should I use?") == "I have a gas kiln, what cone should I use?"
    assert own_words("I'm Ivy and I don't like tea") == "I'm Ivy and I don't like tea"


def test_a_rewritten_sheet_loses_the_control_word_and_keeps_its_lines():
    assert model_sheet("```\n[USER]\nname: Ivy\nNO_UPDATE\n```") == "[USER]\nname: Ivy"
    assert model_sheet("[USER]\nNO_UPDATE") == ""
    assert cut_words("a b\nc d\ne f g", 5) == "a b\nc d"
    assert cut_words("a b c", 2) == "a b"


def test_a_chat_always_gets_the_approved_facts():
    old   = "[USER]\n" + "\n".join(f"k{i}: v" for i in range(30)) + "\n[STACK]\nlast: one"
    text, facts = pick_facts(approve(old, "My supplier is Fernglow."), {f"k{i}: v": 2.0 for i in range(30)})
    assert text.endswith("\n[APPROVED]\nMy supplier is Fernglow.") and "[STACK]" not in text
    assert len(facts) == 21 and text.startswith("[USER]\nk0: v\nk1: v")


class _DB:
    def __init__(self, row, messages=()):
        self.row, self.messages, self.added, self.commits = row, list(messages), [], 0

    async def get(self, *_a, **_k):
        return self.row

    async def scalar(self, *_a):
        return len(self.messages)

    async def execute(self, *_a):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.messages[::-1]))

    def add(self, x):
        self.added.append(x)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


NOW = datetime(2026, 12, 27, tzinfo=timezone.utc)


def _row(content):
    return UserMemory(user_id=1, content=content, version=4, salience=1.0, confidence=1.0, fact_saliences={})


def _answer(monkeypatch, module, content, meanwhile=lambda: None):
    async def call(**_k):
        meanwhile()
        return {"ok": True, "content": content}
    monkeypatch.setattr(module, "call", call)


def test_a_fact_approved_while_the_model_thinks_is_kept(monkeypatch):
    row = _row(SHEET)
    db  = _DB(row, [SimpleNamespace(role="user", content="I moved to Vigan", created_at=NOW)] * 10)
    _answer(monkeypatch, memory, "M1 ADD [USER] city: Vigan",
            lambda: setattr(row, "content", approve(row.content, "My supplier is Fernglow.")))
    asyncio.run(memory._update_memory(db, 1, 10))
    assert "city: Vigan" in row.content and row.content.endswith(f"{APPROVED}\nMy supplier is Fernglow.")
    assert row.version == 5 and db.added[0].content == FULL and row.last_summarized_at == NOW


def test_nothing_new_makes_no_version_but_is_remembered_as_read(monkeypatch):
    row = _row(FULL)
    db  = _DB(row, [SimpleNamespace(role="user", content="hi", created_at=NOW)] * 10)
    _answer(monkeypatch, memory, "M1 NONE")
    asyncio.run(memory._update_memory(db, 1, 10))
    assert (row.content, row.version, db.added, row.last_summarized_at) == (FULL, 4, [], NOW)


def test_numbers_that_no_longer_fit_remove_nothing(monkeypatch):
    row = _row(SHEET)
    db  = _DB(row, [SimpleNamespace(role="user", content="I sold the gas kiln", created_at=NOW)] * 10)
    _answer(monkeypatch, memory, "M1 REMOVE 3",
            lambda: setattr(row, "content", "[USER]\nname: Ivy\n[STACK]\nkiln: gas\nwheel: gas powered"))
    asyncio.run(memory._update_memory(db, 1, 10))
    assert "wheel: gas powered" in row.content and "kiln: gas" in row.content


def test_too_few_replies_ask_no_model(monkeypatch):
    monkeypatch.setattr(memory, "call", lambda **_k: pytest.fail("asked"))
    asyncio.run(memory._update_memory(_DB(None, [None] * 9), 1, 10))


@pytest.mark.parametrize("salience", [1.0, 0.1])
def test_compacting_keeps_approved_facts(monkeypatch, salience):
    long = "[USER]\n" + "\n".join(f"k{i}: a b c" for i in range(40))
    row  = _row(approve(long, "My supplier is Fernglow."))
    row.salience = salience
    _answer(monkeypatch, compact, "[USER]\nname: Ivy")
    asyncio.run(compact._compact_memory(_DB(row), 1))
    assert row.content.endswith("[APPROVED]\nMy supplier is Fernglow.") and "k1:" not in row.content
