"""
rate_limiter.py
────────────────
Request limits per person. The counting itself (Redis sliding window, with an
in-process fallback while Redis is down) lives in rate_limiter/window.py.
"""

import ipaddress
import logging
import socket
from functools import lru_cache

from fastapi import Depends, HTTPException, Request

from rate_limiter import window as sliding_window
from rate_limiter.edge import visitor_address

logger = logging.getLogger("rate_limiter")


# ─────────────────────────────────────────────
# CLIENT IDENTIFICATION
# ─────────────────────────────────────────────

def _read_network(routes: str, own: str):
    """(network, gateway) of the interface that `own` sits on, from the text of
    /proc/net/route. None when it isn't there."""
    def address(field):
        return ipaddress.ip_address(int.from_bytes(bytes.fromhex(field), "little"))

    rows = [line.split() for line in routes.splitlines()[1:] if line.strip()]
    gateways = {str(address(r[2])) for r in rows if r[1] == "00000000"}
    for r in rows:
        if r[1] == "00000000":
            continue
        network = ipaddress.ip_network(f"{address(r[1])}/{address(r[7])}")
        if ipaddress.ip_address(own) in network:
            return network, gateways
    return None


@lru_cache(maxsize=1)
def _container_network():
    try:
        with open("/proc/net/route") as f:
            found = _read_network(f.read(), socket.gethostbyname(socket.gethostname()))
    except (OSError, ValueError, IndexError):
        found = None
    if found is None:
        logger.warning("container network not known: X-Forwarded-For is ignored")
    return found


def _own_hop(address) -> bool:
    """One of our own proxies: this host or our container network. Not any private address:
    home network and VPN clients have those too."""
    network = _container_network()
    return address.is_loopback or (network is not None and address in network[0])


def _is_our_proxy(peer) -> bool:
    """Only a neighbour container (nginx) may say who the caller is: anyone else could write
    anything in the header."""
    network = _container_network()
    return (
        peer is not None and network is not None
        and peer in network[0] and str(peer) not in network[1]
    )


def get_client_ip(request: Request) -> str:
    """
    Address of the caller, as reported by our own proxies.

    Each proxy appends to X-Forwarded-For, so what is left of our own entries can be made up:
    take the first address from the right that isn't our hop. Worker visitors: edge.py.
    """
    host = request.client.host if request.client else None
    try:
        peer = ipaddress.ip_address(host or "")
    except ValueError:
        peer = None

    if not _is_our_proxy(peer):
        return host or "unknown"

    for part in reversed(request.headers.get("x-forwarded-for", "").split(",")):
        try:
            address = ipaddress.ip_address(part.strip())
        except ValueError:
            break  # not written by a proxy of ours, so nothing further left is either
        if not _own_hop(address):
            return visitor_address(request.headers, str(address))

    return host or "unknown"


# ─────────────────────────────────────────────
# RATE LIMITER
# ─────────────────────────────────────────────

def rate_limiter(
    limit: int,
    window: int,
    scope: str,
):
    """
    Sliding-window limiter, counted per account.

    Example: limit=60, window=60, scope="chat" means 60 requests per 60 seconds.

    The account comes from get_current_user, so a login token and an API key of
    one person share one allowance. Only for routes that need a login.
    """
    # Not at module level: auth.router uses this package too.
    from auth.security import get_current_user

    async def limiter(user=Depends(get_current_user)):
        key = f"rate:{scope}:user:{user.username}"
        if await sliding_window.hit(key, limit, window) > limit:
            raise HTTPException(status_code=429, detail="Rate limit exceeded")

    return limiter


# ─────────────────────────────────────────────
# FASTAPI DEPENDENCY WRAPPER
# ─────────────────────────────────────────────

def limit(
    limit: int,
    window: int,
    scope: str,
):
    """
    FastAPI dependency helper.

    Example:
        dependencies=[
            limit(60, 60, "chat")
        ]
    """

    return Depends(
        rate_limiter(
            limit=limit,
            window=window,
            scope=scope,
        )
    )


# ─────────────────────────────────────────────
# PER-MODEL RATE LIMITER (imperative)
# ─────────────────────────────────────────────

async def check_model_rate(full_model_name: str, username: str) -> None:
    """
    Apply per-model rate limit for an explicitly chosen model.
    Only called when user selects a specific model (override or locked).

    Bucket resolution (role vs. shared catalog bucket, demo halving) lives in
    rate_limiter/model_limits.py.
    """
    from rate_limiter.model_limits import resolve_bucket

    bucket = resolve_bucket(full_model_name, username)
    if bucket is None:
        return
    bucket_key, limit_count, window = bucket

    key = f"rate:model:{bucket_key}:user:{username}"
    if await sliding_window.hit(key, limit_count, window) > limit_count:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded for {bucket_key} ({limit_count} req/min)",
        )
