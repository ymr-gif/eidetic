"""Facts in the memory sheet that contradict or repeat each other.

They wait for the person to choose. After 7 days the first one is kept."""
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import MODELS
from llm.nim import call
from llm.model_extras import apply_request_extras
from models import MemoryConflict, UserMemory
from .sheet import drop_empty_headers, is_header, new_version, split_approved, stems

logger = logging.getLogger("summarizer")

_MODEL     = MODELS["llama"]
_WAIT      = timedelta(days=7)
_MAX_FACTS = 120
_MAX_FOUND = 20
_FOUND     = re.compile(r"\W*(\d+)\s*(?:,|and|&)?\s*(\d+)\W+(contradiction|duplicate)\b", re.I)

_SYSTEM = """\
ou check a numbered list of facts about one person. Look for pairs about the SAME thing that
- can't both be true: contradiction
- say the same in other words: duplicate

Write one line per pair: number number kind: the thing both facts are about. Use the
thing's full name. If the two facts name different things, it is no pair, even when both
have a date, a number or a tool. If there are no pairs: NONE. No other words.

Example:
1. editor: Vim
2. lives in Oslo
3. pets: two cats
4. home: moved from Oslo to Bergen
5. has 2 cats
6. second editor: Nano
7. website: due in May
8. wedding cake: due in July
9. never use Vim
Answer:
1 9 contradiction: using Vim
2 4 contradiction: where they live
3 5 duplicate: their cats\
"""


def _facts(content: str) -> list[str]:
    return [l.strip() for l in (content or "").split("\n") if l.strip() and not is_header(l)]


def _same_subject(a: str, b: str) -> bool:
    """Small models pair "manuals: due in June" with "order: due in March". Of two
    "key: value" facts, one must name the other's key."""
    keys = [f.partition(": ")[0] for f in (a, b) if ": " in f]
    return len(keys) < 2 or bool(stems(keys[0]) & stems(b) or stems(keys[1]) & stems(a))


async def detect_conflicts(content: str) -> list[dict]:
    """Pairs of facts that don't go together, found with one model call."""
    facts = _facts(content)
    found = [{"fact_a": f, "fact_b": f, "conflict_type": "duplicate"}
             for f in dict.fromkeys(facts) if facts.count(f) > 1]
    facts = list(dict.fromkeys(facts))[:_MAX_FACTS]
    if len(facts) < 2:
        return found[:_MAX_FOUND]

    resp = await call(
        model=_MODEL,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user",   "content": "\n".join(f"{i}. {f}" for i, f in enumerate(facts, 1))},
        ],
        request_id="conflict-detect",
        model_params=apply_request_extras(_MODEL, None),
    )
    pairs = set()
    for line in (resp.get("content") or "").split("\n") if resp.get("ok") else ():
        m = _FOUND.match(line)
        if not m:
            continue
        a, b = sorted((int(m[1]), int(m[2])))
        if 0 < a < b <= len(facts) and (a, b) not in pairs and _same_subject(facts[a - 1], facts[b - 1]):
            pairs.add((a, b))
            found.append({"fact_a": facts[a - 1], "fact_b": facts[b - 1], "conflict_type": m[3].lower()})
    return found[:_MAX_FOUND]


async def record_conflicts(db: AsyncSession, user_id: int) -> int:
    """Look for conflicts in the saved sheet and keep the new ones for the person."""
    row     = await db.get(UserMemory, user_id)
    content = row.content if row else ""
    await db.commit()  # hold no connection or lock while the model thinks
    found = await detect_conflicts(content or "")

    row   = await _locked_sheet(db, user_id)
    facts = _facts(row.content) if row else []
    known = {frozenset((c.fact_a, c.fact_b))
             for c in await _conflicts(db, user_id, "unresolved", "keep_both")}
    new = [c for c in found
           if frozenset((c["fact_a"], c["fact_b"])) not in known
           and c["fact_a"] in facts and c["fact_b"] in facts]
    for c in new:
        db.add(MemoryConflict(user_id=user_id, **c, resolution="unresolved",
                              expires_at=datetime.now(timezone.utc) + _WAIT))
    await db.commit()
    logger.info("[conflicts] user_id=%s detected=%d new=%d", user_id, len(found), len(new))
    return len(new)


def settle(content: str, fact_a: str, fact_b: str, strategy: str) -> str:
    """The sheet with one choice carried out. The kept fact stays where it is."""
    kept = {"keep_a": fact_a, "keep_b": fact_b, "merge": f"{fact_a} / {fact_b}"}.get(strategy)
    if strategy == "merge" and fact_a == fact_b:
        kept = fact_a
    lines = [l for l in (content or "").split("\n") if l.strip()]
    # The last place is the approved one, if there is one.
    spots = [i for i, l in enumerate(lines) if l.strip() in (fact_a, fact_b)]
    if not spots:
        return content
    place = max([i for i in spots if lines[i].strip() == kept] or spots)
    lines = [kept if i == place else l for i, l in enumerate(lines)
             if i not in spots or (i == place and kept)]
    return "\n".join(drop_empty_headers(lines))


async def resolve_conflict(conflict: MemoryConflict, strategy: str, db: AsyncSession) -> bool:
    """Carry out a choice. False when the conflict was already settled.

    The caller commits."""
    row = await _locked_sheet(db, conflict.user_id)
    await db.refresh(conflict)
    if conflict.resolution != "unresolved":
        return False
    conflict.resolved_at = datetime.now(timezone.utc)
    facts = _facts(row.content) if row else []
    if conflict.fact_a not in facts and conflict.fact_b not in facts:
        conflict.resolution = "outdated"
        return True

    conflict.resolution = strategy
    if strategy == "keep_both":
        return True
    content = settle(row.content, conflict.fact_a, conflict.fact_b, strategy)
    if content != row.content:
        new_version(db, row, content)
    facts = _facts(content)
    for other in await _conflicts(db, conflict.user_id, "unresolved"):
        if other.id != conflict.id and not (other.fact_a in facts and other.fact_b in facts):
            other.resolution, other.resolved_at = "outdated", conflict.resolved_at
    return True


async def hidden_facts(db: AsyncSession, user_id: int) -> frozenset[str]:
    """Facts a chat must not use until the person has chosen. Settles what waited too long.

    An approved fact is never hidden and wins over one that isn't approved."""
    waiting = await _conflicts(db, user_id, "unresolved")
    if not waiting:
        return frozenset()
    now  = datetime.now(timezone.utc)
    late = [c for c in waiting if c.expires_at and c.expires_at <= now]
    row  = await db.get(UserMemory, user_id)
    approved = split_approved(row.content if row else "")[1]
    for c in late:
        only_b   = c.fact_b in approved and c.fact_a not in approved
        both     = c.fact_a in approved and c.fact_b in approved and c.fact_a != c.fact_b
        strategy = "keep_both" if both or c.conflict_type == "ambiguous" else "keep_b" if only_b else "keep_a"
        await resolve_conflict(c, strategy, db)
    if late:
        await db.commit()
    return frozenset(
        f for c in waiting if c.resolution == "unresolved" and c.conflict_type == "contradiction"
        for f in (c.fact_a, c.fact_b) if f not in approved
    )


async def _locked_sheet(db: AsyncSession, user_id: int) -> UserMemory | None:
    await db.flush()  # reading the row again would lose unsaved changes
    return await db.get(UserMemory, user_id, with_for_update=True, populate_existing=True)


async def _conflicts(db: AsyncSession, user_id: int, *resolutions: str) -> list[MemoryConflict]:
    result = await db.execute(select(MemoryConflict).where(
        MemoryConflict.user_id == user_id, MemoryConflict.resolution.in_(resolutions)))
    return list(result.scalars().all())
