"""A model retired between two checks is taken out the moment a chat runs into it, so the
next person does not have to wait for the same failure."""
import asyncio
import logging
from datetime import datetime, timezone

from llm.catalog import cache as catalog_cache

logger = logging.getLogger("catalog.gone")

_SAYS = {404: "not_found", 410: "gone"}
_tasks: set[asyncio.Task] = set()  # kept, or a running one can be thrown away


def note_answer(model_id: str, http_status: int) -> None:
    """Call it with NVIDIA's own refusals only. Returns at once, writes in the background."""
    if http_status not in _SAYS or (catalog_cache.get_entry(model_id) or {}).get("status") != "live":
        return
    task = asyncio.create_task(_take_out(model_id, http_status))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _take_out(model_id: str, http_status: int) -> None:
    try:
        from core.db import AsyncSessionLocal
        from llm.catalog.stopped import tell_admins
        from llm.catalog.store import get_row
        async with AsyncSessionLocal() as db:
            row = await get_row(db, model_id)
            if row is None or row.status != "live":
                return
            row.status, row.http_status = _SAYS[http_status], http_status
            row.fail_count  = (row.fail_count or 0) + 1
            row.last_checked = row.updated_at = datetime.now(timezone.utc)
            await db.commit()
        await catalog_cache.publish()
        logger.warning("[catalog.gone] %s answered %s in a chat, taken out", model_id, http_status)
        await tell_admins({model_id}, set())
    except Exception:
        logger.warning("[catalog.gone] could not take out %s", model_id, exc_info=True)
