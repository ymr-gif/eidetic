"""Which models really answered about a picture. The "reads pictures" label shows only for
these: a name that says "vision" proves nothing while NVIDIA refuses pictures.

The catalog checks (llm/catalog/scanner.py) send a tiny made-up picture, one solid colour,
and ask which. What was found is kept in the settings table, so no migration is needed."""
import base64
import json
import logging
import struct
import zlib
from datetime import datetime, timezone

import config
from llm.catalog.labels import reads_pictures
from models import SystemConfig

logger = logging.getLogger("catalog.pictures")

_KEY = "models_that_read_pictures"
_QUESTION = "What colour is this picture? Answer with one word."
_SIDE = 64


def _red_square() -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = (b"\x00" + b"\xdc\x14\x14" * _SIDE) * _SIDE
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", _SIDE, _SIDE, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def worth_asking(model_id: str) -> bool:
    return reads_pictures(model_id) or model_id == config.MODEL_VISION


async def answers_about_a_picture(model_id: str, gate, headers: dict) -> bool | None:
    """True: it named the colour. None: "too many requests", which says nothing."""
    import llm.client as llm_client
    from llm.model_extras import apply_request_extras
    body = {"model": model_id, "messages": [{"role": "user", "content": [
                {"type": "text", "text": _QUESTION},
                {"type": "image_url", "image_url": {"url": _red_square()}},
            ]}],
            **apply_request_extras(model_id, {"max_tokens": config.CATALOG_VERIFY_MAX_TOKENS})}
    async with gate:
        try:
            resp = await llm_client.client.post(
                config.NIM_URL, headers=headers, json=body, timeout=config.CATALOG_PROBE_TIMEOUT)
            if resp.status_code != 200:
                return None if resp.status_code == 429 else False
            return "red" in (resp.json()["choices"][0]["message"].get("content") or "").lower()
        except Exception as e:  # noqa: BLE001 - no answer, whatever the reason
            logger.info("[catalog.pictures] no answer model=%s err=%s", model_id, type(e).__name__)
            return False


async def load(db) -> set[str]:
    try:
        row = await db.get(SystemConfig, _KEY)
        return set(json.loads(row.value)) if row and row.value else set()
    except Exception:  # a label is never worth losing the model list over
        logger.warning("[catalog.pictures] could not read what was found", exc_info=True)
        return set()


async def save(db, found: dict[str, bool | None], listed: set[str] | None) -> None:
    """`found`: what this check saw, None meaning unknown. `listed`: every model there is,
    from a full check. The caller commits."""
    row = await db.get(SystemConfig, _KEY)
    seen = set(json.loads(row.value)) if row and row.value else set()
    for model_id, answered in found.items():
        if answered is not None:
            seen.add(model_id) if answered else seen.discard(model_id)
    if listed is not None:
        seen &= listed
    value = json.dumps(sorted(seen))
    if row is None:
        db.add(SystemConfig(key=_KEY, value=value))
    else:
        row.value, row.updated_at = value, datetime.now(timezone.utc)
