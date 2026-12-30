"""Conversation lock (`locked_model`) validation — split out of
api/conversations/crud.py.
"""
from models import Conversation

from api.chat.model_resolve import choose_model


def apply_locked_model(conv: Conversation, raw: str | None) -> None:
    """Set `conv.locked_model` from a PATCH body value.

    Empty clears the lock (Auto). Anything else must be a model that is offered, else
    HTTP 422 `model_unavailable`. It may be offline: the choice is kept for when it is back."""
    value = (raw or "").strip()
    if not value:
        conv.locked_model = None
        return
    conv.locked_model = choose_model(value)
