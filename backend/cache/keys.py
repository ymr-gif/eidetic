import hashlib

CACHE_VERSION = "v4"


def normalize(text: str) -> str:
    return " ".join(text.lower().strip().split())


def user_prefix(user_id: int) -> str:
    """Start of every key that belongs to one account."""
    return f"answer:{CACHE_VERSION}:u{user_id}:"


def make_key(
    message: str,
    *,
    user_id: int,
    model: str = "",
    history_tail: str = "",
    system_prompt: str = "",
) -> str:
    # A saved answer belongs to one account. Without an owner there is no safe key.
    if user_id is None:
        raise ValueError("user_id is required to build an answer cache key")
    raw = (
        f"{normalize(message)}"
        f"|m:{model}"
        f"|h:{normalize(history_tail)}"
        f"|s:{normalize(system_prompt)}"
    )
    return user_prefix(user_id) + hashlib.sha256(raw.encode()).hexdigest()
