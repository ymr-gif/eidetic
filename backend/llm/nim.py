import asyncio
import json
import logging
import random
import time

import httpx

import config
from config import MAX_RETRIES
import llm.client as llm_client
from llm.catalog.gone import note_answer
from llm.circuit_breaker import is_open, record_failure, record_success
from llm.endpoint import pick_chat_url, mark_primary_unhealthy, is_primary

logger = logging.getLogger("nim")

_BUSY        = (429, 503)            # wait a moment and ask again
_QUICK_S     = 5
_BAD_REQUEST = (400, 413, 415, 422)  # this request was refused; the model itself is fine


def _auth_headers(base_url: str | None = None) -> dict:
    """Auth header only when a key is set — the LAN llama.cpp server needs none.

    Per-endpoint: the failover primary gets LLM_PRIMARY_API_KEY (usually empty) and
    NEVER NVIDIA_API_KEY. The primary is a self-hosted box reached over WireGuard;
    shipping a paid NVIDIA credential to it is a leak waiting on one mistyped URL.
    """
    headers = {"Content-Type": "application/json"}
    if base_url is not None and is_primary(base_url):
        if config.LLM_PRIMARY_API_KEY:
            headers["Authorization"] = f"Bearer {config.LLM_PRIMARY_API_KEY}"
        return headers
    if config.NVIDIA_API_KEY:
        headers["Authorization"] = f"Bearer {config.NVIDIA_API_KEY}"
    return headers


def _counted_as(model: str, messages: list[dict]) -> str:
    """Key that failures count under: pictures get their own, so refused pictures don't close a
    model for text chats."""
    pictures = any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
                   for m in messages)
    return f"{model} (pictures)" if pictures else model


async def call(
    model:        str,
    messages:     list[dict],
    request_id:   str,
    model_params: dict | None  = None,
    tools:        list | None  = None,
) -> dict:
    if llm_client.client is None:
        raise RuntimeError("HTTP client not initialized")
    if not config.NVIDIA_API_KEY and config.LLM_BACKEND != "homeserver":
        raise RuntimeError("Missing NVIDIA_API_KEY")

    counted_as = _counted_as(model, messages)
    if is_open(counted_as):
        return {"ok": False, "error": "circuit_open", "content": None, "tool_calls": None, "latency_ms": 0, "model": model}

    start  = time.monotonic()
    failed = False
    body   = {"model": model, "messages": messages, **(model_params or {})}
    if tools:
        body["tools"]       = tools
        body["tool_choice"] = "auto"

    async with llm_client.semaphore:
        for attempt in range(MAX_RETRIES + 1):
            # Health-gated: primary (e.g. homelab) when up, else NIM. Re-picked per
            # attempt so a primary failure on attempt N is retried against NIM on N+1.
            base_url = await pick_chat_url()
            try:
                response = await llm_client.client.post(
                    base_url,
                    headers=_auth_headers(base_url),
                    json=body,
                )

                if response.status_code != 200:
                    logger.warning({
                        "event":         "nim_http_error",
                        "request_id":    request_id,
                        "model":         model,
                        "status_code":   response.status_code,
                        "response_text": response.text,
                        "attempt":       attempt,
                    })
                    # ANY non-200 from the primary → demote the ENDPOINT so the next
                    # attempt re-picks NIM, but do NOT trip the model breaker: a homelab
                    # outage doesn't make the model unhealthy on NIM, and tripping it
                    # would block the very fallback we're switching to. Status is not
                    # part of the test — a 404 from a bad LLM_PRIMARY_URL must fail over
                    # too, not return an error the caller can do nothing about.
                    if is_primary(base_url):
                        await mark_primary_unhealthy()
                        continue  # no backoff for a demoted endpoint — next attempt is NIM
                    if response.status_code in _BUSY and attempt < MAX_RETRIES:
                        await _back_off(attempt)
                        continue
                    if response.status_code >= 500:
                        failed = True
                        continue
                    note_answer(model, response.status_code)
                    return {
                        "ok":         False,
                        "error":      f"http_{response.status_code}",
                        "content":    None,
                        "latency_ms": (time.monotonic() - start) * 1000,
                        "model":      model,
                    }

                data               = response.json()
                content, tool_calls = _extract(data)
                usage              = data.get("usage")  # real token counts from NIM

                logger.info({"event": "nim_raw_response", "request_id": request_id, "model": model})

                if tool_calls:
                    record_success(counted_as)
                    return {
                        "ok":         True,
                        "error":      None,
                        "content":    None,
                        "tool_calls": tool_calls,
                        "usage":      usage,
                        "latency_ms": (time.monotonic() - start) * 1000,
                        "model":      model,
                    }

                if not isinstance(content, str) or not content.strip():
                    logger.warning({
                        "event":             "nim_empty_content",
                        "request_id":        request_id,
                        "model":             model,
                        "extracted_content": content,
                    })
                    # An answer means it is up: thinking can use a small limit before the first word.
                    return {
                        "ok":         False,
                        "error":      "bad_format",
                        "content":    None,
                        "tool_calls": None,
                        "usage":      None,
                        "latency_ms": (time.monotonic() - start) * 1000,
                        "model":      model,
                    }

                record_success(counted_as)
                return {
                    "ok":         True,
                    "error":      None,
                    "content":    content.strip(),
                    "tool_calls": None,
                    "usage":      usage,
                    "latency_ms": (time.monotonic() - start) * 1000,
                    "model":      model,
                }

            except (httpx.TimeoutException, httpx.RequestError) as e:
                logger.warning({
                    "event":      "nim_network_error",
                    "request_id": request_id,
                    "model":      model,
                    "attempt":    attempt,
                    "error":      str(e),
                })
                # Connection-level failure to the primary → fail over on next attempt,
                # but don't trip the model breaker (see the 5xx branch above).
                if is_primary(base_url):
                    await mark_primary_unhealthy()
                else:
                    failed = True

            except Exception as e:
                logger.exception("[nim] unexpected request_id=%s model=%s err=%s", request_id, model, e)
                failed = True

            if attempt < MAX_RETRIES:
                await _back_off(attempt)

    # Once per call, not per try, or one slow background job could close a model for everyone.
    if failed:
        await record_failure(counted_as)
    return {"ok": False, "error": "failed", "content": None, "tool_calls": None,
            "latency_ms": (time.monotonic() - start) * 1000, "model": model}


async def _back_off(attempt: int) -> None:
    await asyncio.sleep(min(30, 2 ** attempt) * (0.75 + 0.5 * random.random()))


async def call_stream(
    model:        str,
    messages:     list[dict],
    request_id:   str,
    model_params: dict | None = None,
    tools:        list | None = None,
    quick:        bool        = False,
    refused:      list | None = None,
):
    """`quick`: one try and a short wait, as the picture can be read locally instead.
    `refused` collects the statuses of the answers that said no."""
    if llm_client.client is None:
        raise RuntimeError("HTTP client not initialized")
    if not config.NVIDIA_API_KEY and config.LLM_BACKEND != "homeserver":
        raise RuntimeError("Missing NVIDIA_API_KEY")
    counted_as = _counted_as(model, messages)
    if is_open(counted_as):
        raise RuntimeError("circuit_open")

    body = {"model": model, "messages": messages, "stream": True,
            "stream_options": {"include_usage": True}, **(model_params or {})}
    if tools:
        body["tools"]       = tools
        body["tool_choice"] = "auto"

    answered = False
    retries = 0 if quick else MAX_RETRIES
    wait = config.PICTURE_NIM_TIMEOUT if quick else config.STREAM_READ_TIMEOUT
    async with llm_client.semaphore:
        for attempt in range(retries + 1):
            # Health-gated per attempt (primary when up, else NIM) — see call().
            base_url = await pick_chat_url()
            try:
                t0 = time.monotonic()
                async with llm_client.client.stream(
                    "POST",
                    base_url,
                    headers=_auth_headers(base_url),
                    json=body,
                    # Read = time-to-first-token / inter-token gap. Slow 70B first
                    # token must not ReadTimeout and drop us to a faster fallback.
                    # connect/write/pool stay at the client's REQUEST_TIMEOUT default.
                    timeout=httpx.Timeout(config.REQUEST_TIMEOUT, read=wait),
                ) as response:
                    if response.status_code != 200:
                        if refused is not None:
                            refused.append(response.status_code)
                        logger.warning("[nim] stream_error model=%s status=%s attempt=%d",
                                       model, response.status_code, attempt)
                        # ANY non-200 from the primary is an ENDPOINT fault — a 404 from a
                        # misconfigured LLM_PRIMARY_URL, a 400 from llama.cpp, a 5xx from a
                        # dying box. Demote the ENDPOINT and retry, which re-picks NIM.
                        # Never trip the model breaker on it: the model is not unhealthy on
                        # NIM, and an open breaker would block the very fallback we're
                        # switching to. Status is NOT part of this test — gating it on >=500
                        # sent primary 4xx down the record_failure() path (see call()).
                        primary_failed = is_primary(base_url)
                        if primary_failed:
                            await mark_primary_unhealthy()
                            if attempt < retries:
                                continue  # next attempt selects NIM; no backoff for a demoted endpoint
                        # transient throttle / unavailable → backoff + retry before giving up
                        # (one that took long to say "busy" would only keep the person waiting again)
                        soon = time.monotonic() - t0 < _QUICK_S
                        if response.status_code in _BUSY and soon and attempt < retries:
                            await _back_off(attempt)
                            continue
                        # A refused request says something about the request, not the model.
                        if not primary_failed and response.status_code not in _BAD_REQUEST:
                            await record_failure(counted_as)
                            note_answer(model, response.status_code)
                        return

                    pending: dict[int, dict] = {}  # index → {id, name, arguments}

                    async for line in response.aiter_lines():
                        # Wall-clock the whole connection. STREAM_READ_TIMEOUT above
                        # is a PER-CHUNK timeout that resets on every token, so a model
                        # trickling one token every N seconds streams forever under it.
                        # This is the real ceiling on one call_stream connection. On
                        # exceed: stop yielding and return CLEANLY — no raise (a raise
                        # here would re-enter the except below and burn a retry on a
                        # model that is answering, just slowly) and no record_failure
                        # (the model did not fail; tripping the breaker on a slow-but-
                        # healthy model is a worse bug than the one being fixed). The
                        # caller (generate_stream) sees the __budget_exceeded__ sentinel
                        # and turns it into a named partial-turn abort.
                        if config.STREAM_TOTAL_TIMEOUT > 0:
                            elapsed = time.monotonic() - t0
                            if elapsed > config.STREAM_TOTAL_TIMEOUT:
                                logger.warning("[nim] stream_budget_exceeded model=%s elapsed=%.1fs", model, elapsed)
                                yield {"__budget_exceeded__": True, "elapsed": elapsed}
                                return
                        if not line.startswith("data: "):
                            continue
                        raw = line[6:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            chunk         = json.loads(raw)

                            # Usage-only chunk (stream_options.include_usage)
                            usage = chunk.get("usage")
                            if usage and isinstance(usage, dict) and not chunk.get("choices"):
                                yield {"__usage__": usage}
                                continue

                            choice        = chunk["choices"][0]
                            delta         = choice.get("delta") or {}
                            finish_reason = choice.get("finish_reason")

                            # Emit usage if attached to the final choice chunk
                            if usage and isinstance(usage, dict):
                                yield {"__usage__": usage}

                            content = delta.get("content") or ""
                            if content:
                                answered = True
                                yield content

                            # NB: some models emit `"tool_calls": null` in the delta —
                            # `.get(..., [])` would return None, so coerce with `or []`.
                            for tc in (delta.get("tool_calls") or []):
                                idx = tc.get("index", 0)
                                if idx not in pending:
                                    pending[idx] = {"id": "", "name": "", "arguments": ""}
                                if tc.get("id"):
                                    pending[idx]["id"] = tc["id"]
                                fn = tc.get("function", {})
                                if fn.get("name"):
                                    pending[idx]["name"] += fn["name"]
                                if fn.get("arguments"):
                                    pending[idx]["arguments"] += fn["arguments"]

                            if finish_reason == "tool_calls" and pending:
                                tool_calls = []
                                for i in sorted(pending):
                                    p = pending[i]
                                    tool_calls.append({
                                        "id":   p["id"],
                                        "type": "function",
                                        "function": {
                                            "name":      p["name"],
                                            "arguments": p["arguments"],
                                        },
                                    })
                                yield {"__tool_calls__": tool_calls}

                        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                            continue

                    record_success(counted_as)
                    return

            except (httpx.TimeoutException, httpx.RequestError) as e:
                logger.warning("[nim] stream_network_error model=%s err=%s attempt=%d", model, e, attempt)
                # Connection-level failure to the primary → fail over on next attempt.
                primary_failed = is_primary(base_url)
                if primary_failed:
                    await mark_primary_unhealthy()
                # No retry once text is on screen (it would print twice) or after a full silent
                # wait: the caller moves on to the next model.
                again = not answered and (primary_failed or not isinstance(e, httpx.ReadTimeout))
                if again and attempt < retries:
                    await _back_off(attempt)
                    continue
                # Final attempt failed. Only trip the model breaker if the failing
                # endpoint was NIM — a dead primary must not mark the model unhealthy.
                if not primary_failed:
                    await record_failure(counted_as)
                raise


def _extract(data: dict) -> tuple[str | None, list | None]:
    """Returns (content, tool_calls). Exactly one will be non-None on success."""
    try:
        choices = data.get("choices")
        if choices and isinstance(choices, list):
            first   = choices[0]
            message = first.get("message", {})

            tool_calls = message.get("tool_calls")
            if tool_calls:
                return None, tool_calls

            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip(), None

            if isinstance(content, list) and content:
                part = content[0]
                if isinstance(part, dict):
                    text = part.get("text")
                    if isinstance(text, str) and text.strip():
                        return text.strip(), None

            delta = first.get("delta", {})
            delta_content = delta.get("content")
            if isinstance(delta_content, str) and delta_content.strip():
                return delta_content.strip(), None

        text = data.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip(), None

    except Exception as e:
        logger.exception("[extract] failed err=%s", e)

    return None, None
