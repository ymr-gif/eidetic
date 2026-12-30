"""Model-id resolution: role name/id/live-catalog id -> a routable model id.

Split out of api/chat/helpers.py (pre-split, HANDOFF Phase 3 — helpers.py was
577 lines) into its own module; helpers.py re-exports `_resolve_model` so every
existing `from .helpers import _resolve_model` call site keeps working
unchanged.
"""
from fastapi import HTTPException

from config import MODELS
from llm.catalog import cache as catalog_cache
from llm.catalog.promotion import effective_role_model


def offered_model(name: str | None) -> str | None:
    """Model id for a role name, role id or listed model (even offline); None if unknown or hidden.

    A role name follows the role; a role's own id always means that very model."""
    if not name:
        return None
    if name in MODELS:
        return effective_role_model(name)
    return name if name in MODELS.values() or catalog_cache.offered(name) else None


def _resolve_model(name: str | None) -> str | None:
    """The model id to send a message to, or None if it can't answer now: Auto answers then."""
    model = offered_model(name)
    return model if model and catalog_cache.answering(model) else None


def resolve_effective_model(model_override: str | None, locked_model: str | None) -> tuple[str | None, str | None]:
    """(model for this message, the choice that can't be used).

    A one-message pick beats the chat's choice. Neither is cleared, so an offline one is retried."""
    override, lock = (model_override or "").strip(), (locked_model or "").strip()
    if picked := _resolve_model(override):
        return picked, None
    model = _resolve_model(lock)
    return model, override or (lock if not model else "") or None


def _or_422(model: str | None, name: str | None) -> str:
    if model is None:
        raise HTTPException(status_code=422, detail={"error": "model_unavailable", "model": name})
    return model


def choose_model(name: str | None) -> str:
    """For a choice that is kept (a chat's model): it must be offered, but may be offline now."""
    return _or_422(offered_model(name), name)


def resolve_model_strict(name: str | None) -> str:
    """For a choice used right away (compare, a role's model): it must also be answering."""
    return _or_422(_resolve_model(name), name)


def resolve_compare_models(raw: list[str] | None, *, max_models: int = 4) -> list[str] | None:
    """Validate + strict-resolve an explicit `ChatRequest.compare_models` pick
    (Phase 3). `None`/empty keeps compare mode's original default (the 3 role
    models — resolved by the caller, llm.service.compare.compare_streams).
    Raises 422 `too_many_compare_models` over the cap, or `model_unavailable`
    (via resolve_model_strict) on the first id that doesn't resolve."""
    if not raw:
        return None
    if len(raw) > max_models:
        raise HTTPException(status_code=422, detail={"error": "too_many_compare_models", "max": max_models})
    return [resolve_model_strict(m) for m in raw]
