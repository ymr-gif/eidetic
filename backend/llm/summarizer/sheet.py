"""The memory sheet as text: headers in brackets, one fact per line.

Facts a person approved sit under [APPROVED]. No model ever rewrites that part."""
import re
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from models import UserMemory, UserMemoryVersion
from .prompts import _NO_UPDATE

APPROVED     = "[APPROVED]"
MAX_WORDS    = 500
MAX_APPROVED = 60   # facts, and MAX_WORDS words

_HEADER = re.compile(r"\[[A-Z][A-Z_ ]*\]")
_ORDER  = ["[USER]", "[STACK]", "[PROJECT]", "[CORRECTIONS]", "[PATTERNS]"]
_CHANGE = re.compile(r"(?:[-*]\s*)?(?:M\d+\b:?\s*)?(ADD|REMOVE)\b:?\s*(\[[A-Z]+\])?\s*(.*)")
_WORD   = re.compile(r"[^\W_]+")
_COMMON = {"the", "and", "for", "with", "you", "are", "was", "has", "have", "that", "this", "from", "not", "now", "all"}
_PASTED = re.compile(r"```.*?(?:```|\Z)|^>[^\n]*|\"[^\"\n]{25,}\"|“[^”]{25,}”|(?<!\w)'[^\n]{25,}'(?!\w)", re.S | re.M)
_TURNED = re.compile(r"\b(no longer|not|now|anymore|any more|instead|correction|wrong|sold|stopped|quit|left|moved|"
                     r"switched|changed|replaced|finished|done|cancel\w*|forget|used to|new|\w+n't)\b", re.I)


def is_header(line: str) -> bool:
    return bool(_HEADER.fullmatch(line.strip()))


def split_approved(content: str) -> tuple[str, list[str]]:
    """(the rest of the sheet, the approved facts)."""
    rest, approved, inside = [], [], False
    for line in (content or "").split("\n"):
        if is_header(line):
            inside = line.strip() == APPROVED
            if inside:
                continue
        if not inside:
            rest.append(line)
        elif line.strip():
            approved.append(line.strip())
    return "\n".join(rest).strip(), approved


def join_approved(rest: str, approved: list[str]) -> str:
    parts = [rest.strip()] if rest.strip() else []
    if approved:
        parts.append("\n".join([APPROVED, *approved]))
    return "\n".join(parts)


class SheetFull(ValueError):
    pass


def approve(content: str, fact: str) -> str:
    """The sheet with one more approved fact."""
    rest, approved = split_approved(content)
    fact = " ".join(fact.split())
    if is_header(fact):
        raise ValueError("That is a heading, not a fact.")
    if fact and fact not in approved:
        approved.append(fact)
        if len(approved) > MAX_APPROVED or _amount(approved) > MAX_WORDS:
            raise SheetFull("Your memory has no room for another approved fact. Remove one you no longer need first.")
    return join_approved(rest, approved)


def _amount(lines: list[str]) -> int:
    return sum(len(l.split()) for l in lines)


def fit_sheet(content: str) -> str:
    """A sheet a person typed or imported, within the limits of both its parts."""
    rest, approved = split_approved(content)
    approved = cut_words("\n".join(approved[:MAX_APPROVED]), MAX_WORDS)
    return join_approved(cut_words(rest, MAX_WORDS), approved.split("\n") if approved else [])


def drop_empty_headers(lines: list[str]) -> list[str]:
    return [l for i, l in enumerate(lines)
            if not (is_header(l) and (i + 1 == len(lines) or is_header(lines[i + 1])))]


def cut_words(text: str, max_words: int) -> str:
    """At most this many words, in whole lines."""
    kept, left = [], max_words
    for line in text.split("\n"):
        words = line.split()
        if len(words) > left:
            if not kept:  # one endless line
                kept.append(" ".join(words[:left]))
            break
        kept.append(line)
        left -= len(words)
    return "\n".join(kept)


def model_sheet(reply: str | None, max_words: int = MAX_WORDS) -> str:
    """A sheet written by a model, without its control word. Empty when nothing is new."""
    lines = [l.rstrip() for l in (reply or "").strip().split("\n")
             if _NO_UPDATE not in l and not l.strip().startswith("```")]
    if not any(l.strip() and not is_header(l) for l in lines):
        return ""
    return cut_words("\n".join(lines).strip(), max_words)


def own_words(message: str) -> str:
    """What the person says in a message, without pasted text. Empty for a very short question."""
    text = " ".join(_PASTED.sub(" ", message).split())[:400]
    return "" if text.endswith("?") and len(text.split()) <= 5 else text


def numbered(content: str) -> list[tuple[str, str]]:
    """The facts a model may remove, each with its header."""
    header, facts = "", []
    for line in split_approved(content)[0].split("\n"):
        if is_header(line):
            header = line.strip()
        elif line.strip():
            facts.append((header, line.strip()))
    return facts


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text)}


def _stems(words: set[str]) -> set[str]:
    """So that "teacher" is known to someone who said "I teach"."""
    return {w[:4] for w in words}


def stems(text: str) -> set[str]:
    return _stems(_telling(text))


def _telling(text: str) -> set[str]:
    """The words that say what a text is about."""
    return {w for w in _words(text) if len(w) > 2} - _COMMON


def apply_changes(content: str, reply: str | None, said: list[str]) -> str:
    """The sheet after a model's ADD and REMOVE lines about what the person said.

    Small models invent facts and remove too much, so a new fact must be made of the
    person's own words, and an old one goes only when a message speaks of a change to it.
    Approved facts never change."""
    rest, approved = split_approved(content)
    lines    = [l for l in rest.split("\n") if l.strip()]
    facts    = numbered(content)
    spoken   = _stems(_words(" ".join(said)))
    familiar = _stems(_words(content))
    turned   = [_telling(m) for m in said if _TURNED.search(m)]
    added:  list[tuple[str, str]] = []
    remove: list[tuple[str, str]] = []

    for raw in (reply or "").split("\n"):
        m = _CHANGE.fullmatch(raw.strip())
        if not m or _NO_UPDATE in raw:
            continue
        what, header, fact = m[1], m[2], " ".join(m[3].split())
        if what == "REMOVE":
            if fact.isdecimal() and 0 < int(fact) <= len(facts):
                remove.append(facts[int(fact) - 1])
            continue
        # "emojis: never" for "no emojis please": how to answer is often put another way
        words = _stems(_words(fact if header == "[CORRECTIONS]" else fact.rpartition(": ")[2]))
        if header not in _ORDER or not words & (spoken - familiar) or re.search(r'[?"“]', fact) or len(fact) > 200:
            continue
        if len(words & (spoken | familiar)) / len(words) >= (1/2 if header == "[CORRECTIONS]" else 2/3):
            added.append((header, fact))

    new = {(header, _key(fact)) for header, fact in added}
    for header, fact in facts:
        about    = any(_telling(fact) & message for message in turned)
        replaced = (header, _key(fact)) in new
        # the model may forget to remove the line that its new one replaces
        if turned and (about and replaced or (header, fact) in remove and (about or replaced)):
            lines = [l for l in lines if l.strip() != fact]

    for header, fact in added:
        known  = [*(l.strip() for l in lines), *approved]
        amount = _amount([*lines, fact])
        value  = _words(fact.rpartition(": ")[2])
        if amount <= MAX_WORDS and not any(value <= _words(k) for k in known):
            _add(lines, header, fact)

    return join_approved("\n".join(drop_empty_headers(lines)), approved)


def _key(fact: str) -> str:
    return fact.partition(": ")[0].strip().lower()


def _add(lines: list[str], header: str, fact: str) -> None:
    """Put the fact last under its header."""
    heads = [l.strip() for l in lines]
    if header not in heads:
        lines += [header, fact]
        return
    end = heads.index(header) + 1
    while end < len(lines) and not is_header(lines[end]):
        end += 1
    lines.insert(end, fact)


def pick_facts(content: str, saliences: dict, limit: int = 20) -> tuple[str, list[str]]:
    """What a chat gets of the sheet: every approved fact and the best of the rest, in
    the sheet's own order. Also the list of facts taken."""
    rest, approved = split_approved(content)
    facts = [l.strip() for l in rest.split("\n") if l.strip() and not is_header(l)]
    best  = set(sorted(facts, key=lambda f: -saliences.get(f, 1.0))[:limit])
    lines: list[str] = []
    for line in rest.split("\n"):
        if is_header(line):
            if lines and is_header(lines[-1]):
                lines.pop()
            lines.append(line.strip())
        elif line.strip() in best:
            lines.append(line.strip())
    if lines and is_header(lines[-1]):
        lines.pop()
    return join_approved("\n".join(lines), approved), [f for f in facts if f in best] + approved


def new_version(db: AsyncSession, row: UserMemory, content: str | None = None,
                project_summary: str | None = None) -> None:
    """Change the sheet and keep the one before it."""
    db.add(UserMemoryVersion(
        user_id         = row.user_id,
        version         = row.version,
        content         = row.content         or "",
        project_summary = row.project_summary or "",
    ))
    if content is not None:
        row.content = content
    if project_summary is not None:
        row.project_summary = project_summary
    row.version   += 1
    row.updated_at = datetime.now(timezone.utc)
