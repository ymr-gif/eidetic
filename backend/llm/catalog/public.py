"""What people see about a model: the rows and the check summary of GET /api/models."""
import config
from llm.catalog import cache as catalog_cache
from llm.catalog.labels import derive_label, maker, size_b, tidy_label, writes_code
from llm.catalog.scanner import get_scan_meta, is_scan_running
from llm.catalog.schedule import next_at

_FAST_MS, _MEDIUM_MS = 1500, 5000
_BIG_B = 100


def is_online(model_id: str) -> bool:
    """It really answered at its last check. A home server has no checks: its models count as on."""
    if config.LLM_BACKEND == "homeserver":
        return True
    return catalog_cache.answers(catalog_cache.get_entry(model_id) or {})


def _speed(first_word_ms: int | None) -> str | None:
    if first_word_ms is None:
        return None
    return "fast" if first_word_ms <= _FAST_MS else "medium" if first_word_ms <= _MEDIUM_MS else "slow"


def _good_at(model_id: str, role: str | None, entry: dict) -> list[str]:
    found = {
        "quick answers":   _speed(entry.get("ttfb_ms")) == "fast",
        "code":            writes_code(model_id),
        "hard questions":  size_b(model_id) >= _BIG_B or role == "reasoning",
        "files and tools": bool(entry.get("tool_ok")),
    }
    return [name for name, yes in found.items() if yes]


def model_row(model_id: str, role: str | None = None) -> dict:
    entry = catalog_cache.get_entry(model_id) or {}
    return {
        "id":               model_id,
        "label":            tidy_label(entry.get("label") or "") or derive_label(model_id),
        "maker":            maker(model_id),
        "role":             role,
        "online":           is_online(model_id),
        "last_answered_at": entry.get("last_live_at"),
        "last_checked_at":  entry.get("last_checked"),
        "speed":            _speed(entry.get("ttfb_ms")),
        "first_word_ms":    entry.get("ttfb_ms"),
        "good_at":          _good_at(model_id, role, entry),
        "reads_pictures":   entry.get("saw_picture") or None,  # it really answered about one
        "uses_tools":       entry.get("tool_ok"),
        "thinks":           entry.get("reasoning"),
        "status":           entry.get("status"),
        "latency_ms":       entry.get("latency_ms"),
        "context_window":   config.CONTEXT_WINDOWS.get(model_id) or entry.get("context_window"),
    }


async def check_summary() -> dict:
    """Each model that is offered counts once. Hidden and removed ones don't."""
    offered = {m for m in catalog_cache.all_entries() if catalog_cache.offered(m)} | set(config.MODELS.values())
    online  = sum(map(is_online, offered))
    last    = await get_scan_meta()
    return {
        "last_at":       (last or {}).get("ran_at"),
        "next_at":       next_at(last),
        "answered":      online,
        "not_answering": len(offered) - online,
        "running":       await is_scan_running(),
    }
