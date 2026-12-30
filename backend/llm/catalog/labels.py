"""What can be read from a raw NIM model id: a label, its maker, its size, and
whether it is a chat model at all.

Pure string logic — no I/O, no config reads — so both the scanner and any
caller can use it without pulling in DB/Redis dependencies.
"""
import re


# Substrings that mark an id as a non-chat model (embedder, reranker, safety
# classifier, ...). Matched case-insensitively against the whole id (including
# the vendor prefix) so e.g. "nvidia/nv-embedqa-e5-v5" is excluded via "embed".
_EXCLUDE_SUBSTRINGS = (
    "embed", "rerank", "retriev", "reward", "safety", "guard",
    "parse", "ocr", "asr", "tts", "vlm-embed",
    "clip", "detector", "gliner", "-pii", "calibration", "shield", "topic-control", "jailbreak",
    "translat", "riva", "speech", "voice", "whisper", "parakeet", "canary",
    "diffusion", "flux", "image", "video", "starcoder",
)

_MAKERS = {
    "bigcode": "BigCode", "bytedance": "ByteDance", "deepseek-ai": "DeepSeek", "ibm": "IBM", "meta": "Meta",
    "minimaxai": "MiniMax", "mistralai": "Mistral AI", "moonshotai": "Moonshot AI", "nvidia": "NVIDIA",
    "openai": "OpenAI", "stepfun-ai": "StepFun", "thinkingmachines": "Thinking Machines", "z-ai": "Z.ai",
}

_CAPITALS = re.compile(r"\b(glm|gpt|oss|vl|xs|moe|it|[ae]?\d+(?:\.\d+)?b)\b", re.I)
_SIZE     = re.compile(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z0-9])")
_PICTURES = re.compile(r"(?<![a-z])(vl|vlm|omni|vision)(?![a-z])")
_CODE     = re.compile(r"code|coding|laguna|devstral")


def is_chat_candidate(model_id: str) -> bool:
    """True unless `model_id` looks like a non-chat model."""
    low = model_id.lower()
    return not any(term in low for term in _EXCLUDE_SUBSTRINGS)


def tidy_label(label: str) -> str:
    """"Glm 5.3 Flash" -> "GLM 5.3 Flash", "Gpt Oss 20b" -> "GPT OSS 20B"."""
    return _CAPITALS.sub(lambda m: m.group().upper(), label)


def derive_label(model_id: str) -> str:
    """Best-effort human label from a raw id.

    "z-ai/glm-5.3-flash" -> "GLM 5.3 Flash"; "openai/gpt-oss-20b" -> "GPT OSS 20B".
    Falls back to the raw id if nothing splits out (never returns empty)."""
    parts = [p for p in model_id.split("/")[-1].replace("_", "-").split("-") if p]
    return tidy_label(" ".join(p.capitalize() for p in parts)) or model_id


def maker(model_id: str) -> str:
    """Who made it, readable and never empty."""
    vendor = model_id.split("/")[0].lower() if "/" in model_id else ""
    return _MAKERS.get(vendor) or vendor.removesuffix("-ai").replace("-", " ").title() or "Unknown maker"


def size_b(model_id: str) -> float:
    """Billions of weights as named in the id, 0 if it does not say. "qwen4-35b-a3b" -> 35."""
    return max((float(n) for n in _SIZE.findall(model_id.lower())), default=0)


def reads_pictures(model_id: str) -> bool:
    """True if the id says so. False only means that it does not say."""
    return bool(_PICTURES.search(model_id.lower()))


def writes_code(model_id: str) -> bool:
    return bool(_CODE.search(model_id.lower()))
