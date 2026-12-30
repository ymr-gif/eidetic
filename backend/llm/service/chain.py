"""Which models are tried for a chat turn, and in what order."""
import config
from llm.catalog import cache as catalog_cache
from llm.catalog.labels import derive_label, reads_pictures, size_b, tidy_label
from llm.catalog.promotion import effective_role_model

ALL_FAILED     = "None of the AI models answered. Nothing is wrong with your message. Try again in a minute."
CUT_OFF        = "The answer was cut off part way. Send your message again to get the whole answer."
PICTURE_FAILED = "Pictures can't be read right now. Ask without the picture."


def model_chain(first: str) -> list[str]:
    """`first`, then every role's model as backup, each model once."""
    return list(dict.fromkeys([first, *(effective_role_model(role) for role in config.FALLBACK_ORDER)]))


_SPARE_MODELS   = 2
_SPARE_MAX_WAIT = 10_000   # ms to the first word; slower models are for picking by hand only
_PICTURE_MODELS = 3


def _checked() -> list[dict]:
    """Shown models that answered their last check, quickest first."""
    if not config.AUTO_USE_CHECKED_MODELS:
        return []
    entries = [catalog_cache.get_entry(m) for m in catalog_cache.available_ids()]
    return sorted((e for e in entries if not e.get("reasoning_leak") and (e.get("ttfb_ms") or _SPARE_MAX_WAIT + 1) <= _SPARE_MAX_WAIT),
                  key=lambda e: e["ttfb_ms"])


def auto_chain(first: str, needs_tools: bool = False) -> list[str]:
    """`first` and the other roles' models without those that did not answer their last check,
    then other checked models: big ones for a hard question, quick ones for a light one."""
    roles = model_chain(first)
    if not config.AUTO_USE_CHECKED_MODELS:
        return roles
    hard   = needs_tools or first != effective_role_model("llama")
    spares = [e for e in _checked() if e["id"] not in roles and (e.get("tool_ok") or not needs_tools)]
    spares.sort(key=lambda e: (not e.get("tool_ok"), -size_b(e["id"]) if hard else 0))
    return [m for m in roles if catalog_cache.answering(m)] + [e["id"] for e in spares[:_SPARE_MODELS]] or roles


def picture_chain(picked: str | None = None) -> list[str]:
    """The picked model if it reads pictures, then the set one, then others that do and answered."""
    own    = [picked] if picked and reads_pictures(picked) else []
    others = [e["id"] for e in _checked() if reads_pictures(e["id"])]
    chain  = dict.fromkeys([*own, config.MODEL_VISION, *others])
    return [m for m in chain if catalog_cache.answering(m)][:_PICTURE_MODELS] or [config.MODEL_VISION]


def with_pick(picked: str | None, chain: list[str]) -> list[str]:
    return list(dict.fromkeys([picked, *chain])) if picked else chain


def can_use_tools(model: str) -> bool:
    """False when a check saw that it can't. A role's model always gets the tools."""
    entry = catalog_cache.get_entry(model) or {}
    return entry.get("tool_ok") is not False or model in map(effective_role_model, config.MODELS)


def order_for_tools(chain: list[str], picked: str | None = None) -> tuple[list[str], str | None]:
    """(chain for a tool turn, the model to call without tools).

    Small models write tool calls out as text, so the small one goes last with no tools,
    unless picked by hand or also holding a bigger role."""
    small = effective_role_model("llama")
    if small not in chain or small == picked or small in (effective_role_model("coder"), effective_role_model("reasoning")):
        return chain, None
    return [m for m in chain if m != small] + [small], small


def fallback_detail(failed: str, following: str) -> str:
    return f"{failed.split('/')[-1]} isn't answering. Falling back → {following}"


def left_out_event(first: str, chain: list[str]) -> dict | None:
    """Says which role models Auto does not try this turn."""
    out = [m.split("/")[-1] for m in model_chain(first) if m not in chain]
    return {"stage": "route", "level": "info", "detail": f"Left out, not answering at the last check: {', '.join(out)}"} if out else None


def chosen_down_event(picked: str) -> dict:
    """The person's own choice can't answer this message, so Auto does. `picked`: a role or an id."""
    model = effective_role_model(picked) if picked in config.MODELS else picked
    label = tidy_label((catalog_cache.get_entry(model) or {}).get("label") or derive_label(model))
    if model in map(effective_role_model, config.MODELS) or model in config.MODELS.values() or catalog_cache.offered(model):
        detail = f"{label} isn't answering right now, so another model answers. Your choice is kept."
    else:
        detail = f"{label} is no longer offered, so another model answers. Pick another one in the list."
    return {"stage": "model", "level": "error", "code": "chosen_model_down", "model": model, "detail": detail}
