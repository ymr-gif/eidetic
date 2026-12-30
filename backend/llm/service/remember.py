"""Orders to remember something, read from the words, so the confirm card shows even when the
model only answers in text. Nothing is saved without the card."""
from __future__ import annotations

import re

NOT_SAVED_YET = "Not saved yet. Press Accept on the card to keep it."

_MAX_FACT = 500
# Runs of blanks or of the same mark become one, so no pattern can try each of them in turn.
_GAPS = re.compile(r"\s+|([,;.!-])\1+")
_WORD = re.compile(r"[a-z']+")
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

_LEAD = (
    r"^(?:(?:hey|hi|hello|ok|okay|so|and|also|now|btw|by the way|oh)\b[\s,.!-]*)*"
    r"(?:(?:please|kindly|can you|could you|will you|would you|i want you to|i need you to|i'd like you to)\b[\s,]*)*"
)
# "remember that X", "save to memory: X", "keep in mind X"
_ORDER = re.compile(
    _LEAD
    + r"(?:(?:always\s+)?remember|memori[sz]e|keep in mind|don'?t forget"
      r"|(?:save|add|store|write|put|keep|record|insert)\s+(?:this\s+|that\s+|it\s+)?(?:down\s+)?(?:to|in|into)\s+(?:your\s+|my\s+|the\s+)?memor(?:y|ies))\b"
    + r"(?P<rest>.*)$",
    re.I | re.S,
)
# "save X to memory"
_ORDER_AROUND = re.compile(
    _LEAD
    + r"(?:save|add|store|write|put|keep|record|insert)\s+(?P<fact>.+?)\s+(?:to|in|into)\s+(?:your\s+|my\s+|the\s+)?memor(?:y|ies)[.!\s]*$",
    re.I | re.S,
)
# "X, remember that"
_ORDER_AFTER = re.compile(
    r"^(?P<fact>.+?)[\s,;.!-]+(?:please\s+)?(?:remember|memori[sz]e|save|don'?t forget)\s+(?:that|this|it)"
    r"(?:\s+(?:to|in)\s+(?:your\s+)?memory)?(?:\s*,?\s*please)?[.!\s]*$",
    re.I | re.S,
)
_JOIN = re.compile(r"^\s*(?:(?:this|the following)(?:\s+(?:exact\s+)?(?:fact|note))?\s*[:,-]+|(?:that|this)\b\s*[:,-]?|[:,-]+)\s*", re.I)
# "remember when we...", "remember what I said": looking back, not an order
_LOOKING_BACK = re.compile(r"^\s*(?:when|what|who|whom|whose|where|why|how|which|if|whether|me|us|him|her|them|the time|anything|everything|our)\b", re.I)
_ASKED = re.compile(r"\b(?:do|did|does|don't|didn't|can|could)\s+(?:you|we|i)\s+(?:still\s+|even\s+|not\s+)?(?:remember|recall)\b", re.I)
_PRONOUN = re.compile(r"^(?:that|this|it|these|those|them)?[.!\s]*$", re.I)


def _one(run: re.Match) -> str:
    return run[1] or " "


def words(message: str) -> set[str]:
    return set(_WORD.findall(message.lower().replace("’", "'")))


def asks_what_is_known(message: str) -> bool:
    """ "Do you remember my kiln?" asks; it doesn't order."""
    text = message.strip().replace("’", "'")
    return text.endswith("?") and bool(_ASKED.search(text)) and _find(text) is None


def _clean(fact: str) -> str:
    fact = _JOIN.sub("", fact, count=1).strip().strip("\"'“”").strip()
    if _PRONOUN.match(fact):
        return ""
    return (fact[0].upper() + fact[1:])[:_MAX_FACT]


def _find(text: str) -> tuple[str, bool] | None:
    parts = [_GAPS.sub(_one, p.strip()) for p in _SENTENCE.split(text.strip()) if p.strip()]
    for i, part in enumerate(parts):
        # The next two patterns cost length squared, so a part too long to be one fact is skipped.
        short  = len(part) <= _MAX_FACT + 100
        around = _ORDER_AROUND.match(part) if short else None
        if around and not around["fact"].rstrip().endswith("?"):
            fact = _clean(around["fact"])
            if fact:
                return fact, len(parts) == 1
        order = _ORDER.match(part)
        if order and not _LOOKING_BACK.match(order["rest"]) and not part.endswith("?"):
            rest = order["rest"]
            # "Remember this: a. b." carries on past the first full stop.
            if re.match(r"^[\w\s]{0,30}:", rest) or not rest.strip():
                rest = " ".join([rest, *parts[i + 1:]])
                if "?" not in rest and _clean(rest):
                    return _clean(rest), i == 0
            fact = _clean(rest)
            if fact:
                return fact, len(parts) == 1
        after = _ORDER_AFTER.match(part) if short else None
        if after and not after["fact"].endswith("?"):
            fact = _clean(after["fact"])
            if fact:
                return fact, len(parts) == 1
        # "My supplier is Fernglow. Remember that."
        if i and order and _PRONOUN.match(order["rest"].strip()) and not parts[i - 1].endswith("?"):
            return _clean(parts[i - 1]), len(parts) == 2
    return None


def fact_to_remember(message: str) -> tuple[str, bool] | None:
    """(the fact, whether the message is only that order), or None when no order names a fact."""
    return _find(message.replace("’", "'"))
