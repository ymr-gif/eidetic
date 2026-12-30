"""Stricter checks than liveness: readable streamed text, and a correct tool call.

Raw httpx, outside the circuit breakers and metrics: this is maintenance traffic."""
import asyncio
import json
import logging
import time

import httpx

import config

logger = logging.getLogger("catalog.verify")


class _NullAsyncCM:
    """Stands in when the caller has no semaphore."""
    async def __aenter__(self): return None
    async def __aexit__(self, *a): return False


_NULL_CM = _NullAsyncCM()

# One fixed tool and question, so results compare across models.
_PROBE_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather for a named location.",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {"type": "string", "description": "City name, e.g. 'Paris'"},
                "unit":     {"type": "string", "enum": ["celsius", "fahrenheit"]},
            },
            "required": ["location"],
        },
    },
}
_PROBE_MESSAGES = [
    {"role": "user", "content": "What's the weather like in Paris right now? Use the get_weather tool to check."},
]

# Openings that show a model's thinking in the answer. Few on purpose: better to miss one
# than to flag wrongly.
_REASONING_LEAK_MARKERS = (
    "let me think", "let's think", "let me check", "okay, the user",
    "the user is asking", "i need to", "first, i", "step 1", "thinking:",
)


def _looks_like_reasoning_leak(content: str) -> bool:
    low = content.strip().lower()
    if len(low) < 40:
        return False
    return any(marker in low[:200] for marker in _REASONING_LEAK_MARKERS)


def _tool_call_args_subset_of_schema(tool_call: dict) -> bool:
    """True if the call names the probe tool and uses only arguments its schema declares.
    Some models invent arguments."""
    try:
        fn = tool_call.get("function", {})
        if fn.get("name") != _PROBE_TOOL_SCHEMA["function"]["name"]:
            return False
        args = json.loads(fn.get("arguments") or "{}")
    except Exception:
        return False
    if not isinstance(args, dict):
        return False
    allowed = set(_PROBE_TOOL_SCHEMA["function"]["parameters"]["properties"].keys())
    return set(args.keys()) <= allowed


def _auth_headers() -> dict:
    headers = {"Content-Type": "application/json"}
    if config.NVIDIA_API_KEY:
        headers["Authorization"] = f"Bearer {config.NVIDIA_API_KEY}"
    return headers


# Why probe_ttfb got no text. "reasoning_only": the whole budget went on thinking.
TTFB_FAIL_REASONING_ONLY = "reasoning_only"
TTFB_FAIL_NO_CONTENT     = "no_content"
TTFB_FAIL_HTTP_ERROR     = "http_error"
TTFB_FAIL_RATE_LIMITED   = "rate_limited"   # says nothing about the model
TTFB_FAIL_TIMEOUT        = "timeout"
TTFB_FAIL_ERROR          = "error"


async def probe_ttfb(model_id: str, sem: asyncio.Semaphore) -> dict:
    """Time to the first piece of answer text, streamed: a non-streaming call hides a long
    wait. Returns {"ttfb_ms", "fail_reason"}, one of them None. Never raises."""
    import llm.client as llm_client
    from llm.model_extras import apply_request_extras
    async with sem:
        t0 = time.monotonic()
        saw_reasoning = False
        try:
            body = {"model": model_id, "messages": [{"role": "user", "content": "Say hi in one word."}],
                    "max_tokens": config.CATALOG_TTFB_PROBE_MAX_TOKENS, "stream": True,
                    **apply_request_extras(model_id, {})}
            # The client's timeout is per piece. A model that thinks on and on sends pieces for minutes.
            async with asyncio.timeout(config.CATALOG_PROBE_TIMEOUT * 3), llm_client.client.stream(
                "POST", config.NIM_URL, headers=_auth_headers(), json=body, timeout=config.CATALOG_PROBE_TIMEOUT,
            ) as resp:
                if resp.status_code != 200:
                    return {"ttfb_ms": None,
                            "fail_reason": TTFB_FAIL_RATE_LIMITED if resp.status_code == 429 else TTFB_FAIL_HTTP_ERROR}
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw in ("", "[DONE]"):
                        continue
                    try:
                        chunk = json.loads(raw)
                        choices = chunk.get("choices") or []
                        delta = (choices[0].get("delta") or {}) if choices else {}
                        content = delta.get("content")
                        reasoning_content = delta.get("reasoning_content") or delta.get("reasoning")
                    except Exception:
                        continue
                    if content:
                        return {"ttfb_ms": int((time.monotonic() - t0) * 1000), "fail_reason": None}
                    if reasoning_content:
                        saw_reasoning = True
        except (httpx.TimeoutException, TimeoutError):
            return {"ttfb_ms": None, "fail_reason": TTFB_FAIL_TIMEOUT}
        except Exception:
            return {"ttfb_ms": None, "fail_reason": TTFB_FAIL_ERROR}
    return {"ttfb_ms": None, "fail_reason": TTFB_FAIL_REASONING_ONLY if saw_reasoning else TTFB_FAIL_NO_CONTENT}


async def verify_model(model_id: str, sem: asyncio.Semaphore | None = None) -> dict:
    """One tool-call check. Returns {"tool_ok", "reasoning_leak", "error", "latency_ms"}.

    Never raises, and a broken check never passes. `sem`: the scanner's limit; admins pass
    none."""
    import llm.client as llm_client
    from llm.model_extras import apply_request_extras

    if llm_client.client is None:
        return {"tool_ok": False, "reasoning_leak": None, "error": "http_client_unavailable", "latency_ms": None}

    body = {
        "model":       model_id,
        "messages":    _PROBE_MESSAGES,
        "tools":       [_PROBE_TOOL_SCHEMA],
        "tool_choice": "auto",
        **apply_request_extras(model_id, {"max_tokens": config.CATALOG_VERIFY_MAX_TOKENS}),
    }

    t0 = time.monotonic()
    try:
        async with sem if sem is not None else _NULL_CM:
            resp = await llm_client.client.post(
                config.NIM_URL, headers=_auth_headers(), json=body, timeout=config.CATALOG_PROBE_TIMEOUT,
            )
    except Exception as e:
        return {"tool_ok": False, "reasoning_leak": None, "error": str(e)[:200], "latency_ms": None}

    latency_ms = int((time.monotonic() - t0) * 1000)
    if resp.status_code != 200:
        return {"tool_ok": False, "reasoning_leak": None, "error": f"http_{resp.status_code}", "latency_ms": latency_ms}

    try:
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return {"tool_ok": False, "reasoning_leak": None, "error": "no_choices", "latency_ms": latency_ms}
        message = choices[0].get("message", {})
        tool_calls = message.get("tool_calls") or []
        content = message.get("content")
    except Exception as e:
        return {"tool_ok": False, "reasoning_leak": None, "error": f"malformed_response: {e}"[:200], "latency_ms": latency_ms}

    tool_ok = bool(tool_calls) and _tool_call_args_subset_of_schema(tool_calls[0])
    reasoning_leak = bool(isinstance(content, str) and _looks_like_reasoning_leak(content))

    return {"tool_ok": tool_ok, "reasoning_leak": reasoning_leak, "error": None, "latency_ms": latency_ms}
