"""Optional pause after wrong passwords: LOGIN_MAX_FAILURES (0 = off, default) per
LOGIN_FAILURE_WINDOW_SEC (900). Read on every call, so /admin/env can change them live."""
import hashlib
import ipaddress
import os
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request, status

import config
from rate_limiter import window as sliding_window
from rate_limiter.rate_limiter import get_client_ip


def _setting(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def _limits() -> tuple[int, int]:
    return _setting("LOGIN_MAX_FAILURES", 0), _setting("LOGIN_FAILURE_WINDOW_SEC", 900) or 900


def _applies(username: str) -> bool:
    return _limits()[0] > 0 and username != config.DEMO_SEED_USERNAME


def _caller(request: Request) -> str:
    """One IPv6 connection owns a whole /64, so count that as one caller."""
    address = get_client_ip(request)
    try:
        if ipaddress.ip_address(address).version == 6:
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
    except ValueError:
        pass
    return address


def _key(request: Request, username: str) -> str:
    # Hashed: people type passwords into the name box by mistake.
    who = hashlib.sha256(username.casefold().encode()).hexdigest()[:24]
    return f"rate:login:{_caller(request)}:{who}"


@asynccontextmanager
async def attempt(request: Request, username: str):
    """One password check, counted BEFORE it runs so parallel tries can't slip through.
    Yields a function to call when the password was right."""
    if request is not None:
        _caller(request)  # logs once how visitors are told apart, also with the pause off
    if not _applies(username):
        yield _nothing
        return

    allowed, window = _limits()
    key = _key(request, username)
    if await sliding_window.hit(key, allowed, window) > allowed:
        await sliding_window.undo(key)  # retrying must not make the pause longer
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many wrong passwords. Please wait a few minutes and try again.",
            headers={"Retry-After": str(window)},
        )

    async def was_right() -> None:
        await sliding_window.clear(key)

    try:
        yield was_right
    except Exception:
        await sliding_window.undo(key)  # the check never finished
        raise


async def _nothing() -> None:
    return None
