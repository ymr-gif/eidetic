"""The visitor's address behind our Cloudflare Worker (edge/src/worker.js), where many people
arrive from one Cloudflare address.

CF-Connecting-IP is only text, and anyone can run a Worker. So it counts only when the call
came from Cloudflare AND CF-Worker names our zone; else the address our proxies saw is used.
EDGE_WORKER_ZONE is that zone; empty = never read the header.
"""
import ipaddress
import logging
import os

logger = logging.getLogger("rate_limiter")

# https://www.cloudflare.com/ips-v4 and /ips-v6. A missing range only means a shared count.
_CLOUDFLARE = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
    "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
    "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
)]

_told: set[str] = set()


def _tell_once(kind: str) -> None:
    """One log line per kind and process, never an address."""
    if kind not in _told:
        _told.add(kind)
        logger.info("[visitor address] seen: %s", kind)


def visitor_address(headers, seen: str) -> str:
    """`seen` is the caller's address as our own proxies saw it."""
    try:
        address = ipaddress.ip_address(seen)
    except ValueError:
        return seen
    if not any(address in network for network in _CLOUDFLARE):
        _tell_once("direct")
        return seen

    zone = os.getenv("EDGE_WORKER_ZONE", "eidetic.work").strip().lower()
    sender = headers.get("cf-worker", "").strip().lower()
    if zone and sender == zone:
        try:
            visitor = str(ipaddress.ip_address(headers.get("cf-connecting-ip", "").strip()))
        except ValueError:
            pass
        else:
            _tell_once("own address, through our Worker")
            return visitor

    _tell_once("shared Cloudflare address, " + (
        "no Worker named" if not sender else "our Worker, no visitor address" if sender == zone else "another Worker"))
    return seen
