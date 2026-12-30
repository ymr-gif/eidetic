import asyncio
import logging
import time

import httpx

import llm.client as llm_client
import config

logger = logging.getLogger("embeddings")

# The NIM embedder (nv-embedqa-e5-v5) returns intermittent 5xx under load — a single failed
# embed nulls query_emb and silently disables the connector-intent latch for that turn
# (embed_status="failed"). Retry transient failures (5xx + network/timeout) with short
# exponential backoff, also a 429 (asked too fast); fail fast on other 4xx (bad request / auth
# won't recover) and on the final
# attempt. Backoff: 0.5s, 1s, 2s → ~3.5s worst case before giving up. Latency is only paid when
# a failure actually occurs, so healthy turns are unaffected.
_MAX_ATTEMPTS = 4
_BACKOFF_BASE = 0.5
_QUERY_S      = 15   # a person is waiting for this one


async def embed(text: str, input_type: str = "passage") -> list[float] | None:
    if llm_client.client is None:
        logger.error("[embeddings] HTTP client not initialized")
        return None

    headers = {"Content-Type": "application/json"}
    if config.NVIDIA_API_KEY:
        headers["Authorization"] = f"Bearer {config.NVIDIA_API_KEY}"
    payload = {
        "model":           config.MODEL_EMBEDDING,
        "input":           [text[:2000]],
        "input_type":      input_type,
        "encoding_format": "float",
    }

    wait = _QUERY_S if input_type == "query" else config.EMBEDDING_TIMEOUT

    for attempt in range(_MAX_ATTEMPTS):
        last = attempt == _MAX_ATTEMPTS - 1
        try:
            resp = await llm_client.client.post(
                config.NIM_EMBEDDING_URL, headers=headers, json=payload, timeout=wait,
            )
            resp.raise_for_status()
            return resp.json()["data"][0]["embedding"]
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if (status < 500 and status != 429) or last:
                logger.error("[embeddings] embed failed (http %s, attempt %d/%d): %s",
                             status, attempt + 1, _MAX_ATTEMPTS, e)
                return None
            logger.warning("[embeddings] embed http %s — retry %d/%d", status, attempt + 1, _MAX_ATTEMPTS)
        except httpx.TransportError as e:   # network + timeouts (TimeoutException subclasses this)
            if last:
                logger.error("[embeddings] embed failed (transport, attempt %d/%d): %s",
                             attempt + 1, _MAX_ATTEMPTS, e)
                return None
            logger.warning("[embeddings] embed transient %s — retry %d/%d",
                           type(e).__name__, attempt + 1, _MAX_ATTEMPTS)
        except Exception as e:              # malformed JSON / unexpected — don't spin
            logger.error("[embeddings] embed failed (non-retryable): %s", e)
            return None
        await asyncio.sleep(_BACKOFF_BASE * (2 ** attempt))

    return None


async def embed_many(texts: list[str], *, seconds: float = 300, done=None) -> list[list[float] | None]:
    """Embeddings a few at a time, None where one failed. Stops early when the service is down or
    time is up; `done(count)` is awaited after each group."""
    out: list = [None] * len(texts)
    end = time.monotonic() + seconds
    at, size = 0, 1
    while at < len(texts) and time.monotonic() < end:
        group = await asyncio.gather(*(embed(t) for t in texts[at:at + size]))
        out[at:at + len(group)] = group
        at += len(group)
        if done:
            await done(at)
        if not any(group):
            logger.warning("[embeddings] service gives nothing, stopped after %d of %d", at, len(texts))
            break
        size = config.EMBEDDING_AT_ONCE
    return out
