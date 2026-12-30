"""Settling two facts that don't go together never loses the one that was kept."""
import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from llm.summarizer import conflicts as c
from llm.summarizer.sheet import MAX_APPROVED, SheetFull, approve, fit_sheet, split_approved
from models import MemoryConflict, UserMemory, UserMemoryVersion

A, B  = "kiln: gas", "kiln: electric"
SHEET = f"[USER]\nname: Ivy\n[STACK]\n{A}\nwheel: Skutt\n{B}"
PAST, LATER = (datetime.now(timezone.utc) + timedelta(days=d) for d in (-1, 1))


class _DB:
    def __init__(self, content, *rows):
        self.row  = UserMemory(user_id=1, content=content, project_summary="", version=3)
        self.rows, self.commits, self.versions = list(rows), 0, []

    async def get(self, *_, **__): return self.row
    async def refresh(self, _): pass
    async def flush(self): pass
    async def commit(self): self.commits += 1

    def add(self, row):
        (self.versions if isinstance(row, UserMemoryVersion) else self.rows).append(row)

    async def execute(self, query):
        wanted = next(v for v in query.compile().params.values() if isinstance(v, (list, tuple)))
        rows   = [r for r in self.rows if r.resolution in wanted]

        class R:
            def scalars(self): return self
            def all(self): return rows
        return R()


def _pair(a=A, b=B, kind="contradiction", expires=LATER):
    return MemoryConflict(id=uuid.uuid4(), user_id=1, fact_a=a, fact_b=b, conflict_type=kind,
                          resolution="unresolved", expires_at=expires)


@pytest.mark.parametrize("strategy,stack", [
    ("keep_a", f"{A}\nwheel: Skutt"),
    ("keep_b", f"wheel: Skutt\n{B}"),
    ("merge",  f"{A}\nwheel: Skutt".replace(A, f"{A} / {B}")),
    ("discard_both", "wheel: Skutt"),
])
def test_each_choice(strategy, stack):
    out = c.settle(SHEET, A, B, strategy)
    if strategy == "merge":  # either place is right
        assert out.count(f"{A} / {B}") == 1 and len(out.split("\n")) == 5
    else:
        assert out == f"[USER]\nname: Ivy\n[STACK]\n{stack}"


@pytest.mark.parametrize("strategy", ["keep_a", "keep_b", "merge"])
def test_the_same_fact_twice_leaves_one(strategy):
    assert c.settle(f"[STACK]\n{A}\n{A}", A, A, strategy) == f"[STACK]\n{A}"


def test_an_approved_copy_is_the_one_that_stays():
    assert c.settle(f"[STACK]\n{A}\n[APPROVED]\n{A}", A, A, "keep_a") == f"[APPROVED]\n{A}"
    assert c.settle("[USER]\nname: Ivy", A, B, "keep_a") == "[USER]\nname: Ivy"


def test_a_choice_can_be_undone_and_counts_once():
    one, other = _pair(), _pair(B, "wheel: Skutt")
    db = _DB(SHEET, one, other)
    assert asyncio.run(c.resolve_conflict(one, "keep_a", db))
    assert B not in db.row.content and db.row.version == 4 and db.versions[0].content == SHEET
    assert (one.resolution, other.resolution) == ("keep_a", "outdated")
    assert not asyncio.run(c.resolve_conflict(one, "keep_b", db))
    assert A in db.row.content


def test_facts_that_are_gone_change_nothing():
    old = _pair("x: 1", "x: 2")
    db  = _DB(SHEET, old)
    assert asyncio.run(c.resolve_conflict(old, "keep_a", db))
    assert old.resolution == "outdated" and db.row.content == SHEET and not db.versions


def test_what_waited_too_long_is_really_settled():
    db = _DB(SHEET, _pair(expires=PAST))
    assert asyncio.run(c.hidden_facts(db, 1)) == frozenset()
    assert B not in db.row.content and A in db.row.content and db.commits == 1


def test_an_approved_fact_wins_and_is_never_hidden():
    sheet = f"[STACK]\n{A}\n[APPROVED]\n{B}"
    assert asyncio.run(c.hidden_facts(_DB(sheet, _pair()), 1)) == {A}
    db = _DB(sheet, _pair(expires=PAST))
    asyncio.run(c.hidden_facts(db, 1))
    assert db.row.content == f"[APPROVED]\n{B}"
    both = f"[APPROVED]\n{A}\n{B}"
    db   = _DB(both, _pair(expires=PAST))
    asyncio.run(c.hidden_facts(db, 1))
    assert db.row.content == both


def test_facts_that_only_repeat_each_other_are_not_hidden():
    db = _DB(SHEET, _pair(kind="duplicate"))
    assert asyncio.run(c.hidden_facts(db, 1)) == frozenset()


def _model(monkeypatch, answer):
    asked = []

    async def call(**kw):
        asked.append(kw["messages"][1]["content"])
        return {"ok": True, "content": answer}
    monkeypatch.setattr(c, "call", call)
    return asked


def test_one_question_finds_every_pair(monkeypatch):
    asked = _model(monkeypatch, "2 4 contradiction\n4, 2 contradiction\n1 9 duplicate\n3 3 duplicate\nHello")
    assert asyncio.run(c.detect_conflicts(SHEET + f"\n{A}")) == [
        {"fact_a": A, "fact_b": A, "conflict_type": "duplicate"},
        {"fact_a": A, "fact_b": B, "conflict_type": "contradiction"}]
    assert len(asked) == 1 and "[" not in asked[0]


@pytest.mark.parametrize("a,b,pair", [
    ("lab manuals: 3 due in June", "cafe order: 40 bowls, due in March", False),
    ("kiln: gas", "equipment: electric kiln", True),
    ("lives in Oslo", "home: moved to Bergen", True),
    ("I like blue", "I like green best", True),
])
def test_two_different_things_are_no_pair(monkeypatch, a, b, pair):
    _model(monkeypatch, "1 2 contradiction: due date")
    assert len(asyncio.run(c.detect_conflicts(f"{a}\n{b}"))) == pair


def test_a_pair_is_reported_once(monkeypatch):
    _model(monkeypatch, "2 4 contradiction")
    db = _DB(SHEET)
    assert [asyncio.run(c.record_conflicts(db, 1)) for _ in range(2)] == [1, 0]
    assert db.rows[0].expires_at > LATER
    db.rows[0].resolution = "keep_both"
    assert asyncio.run(c.record_conflicts(db, 1)) == 0


def test_nothing_is_held_while_the_model_thinks(monkeypatch):
    db = _DB(SHEET)

    async def detect(_):
        assert db.commits == 1
        db.row = UserMemory(user_id=1, content="[STACK]\nkiln: gas", version=4)  # edited meanwhile
        return [{"fact_a": A, "fact_b": B, "conflict_type": "contradiction"}]
    monkeypatch.setattr(c, "detect_conflicts", detect)
    assert asyncio.run(c.record_conflicts(db, 1)) == 0


def test_the_approved_part_has_a_limit():
    full = ""
    for i in range(MAX_APPROVED):
        full = approve(full, f"fact {i}")
    with pytest.raises(SheetFull):
        approve(full, "one more")
    assert approve(full, "fact 3") == full
    with pytest.raises(SheetFull):
        approve("", "word " * 501)
    with pytest.raises(ValueError):
        approve("", "[USER]")


def test_a_long_typed_sheet_keeps_its_approved_facts():
    out = fit_sheet("[USER]\n" + "a b c d e\n" * 200 + "[APPROVED]\n" + "\n".join(f"f {i}" for i in range(90)))
    rest, approved = split_approved(out)
    assert len(rest.split()) <= 500 and len(approved) == MAX_APPROVED and approved[0] == "f 0"
