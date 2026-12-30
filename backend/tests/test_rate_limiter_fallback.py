"""Request limits: still enforced while Redis is down, one allowance per
account, and a caller-made X-Forwarded-For is not believed. No live services."""
import ipaddress
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import config
import rate_limiter.rate_limiter as limiter_module
from auth.security import get_current_user
from rate_limiter import check_model_rate, window


@pytest.fixture(autouse=True)
def redis_down(monkeypatch):
    broken = MagicMock()
    broken.pipeline.side_effect = RedisConnectionError("down")
    monkeypatch.setattr(window, "get_redis", lambda: broken)
    window._local.clear()
    yield
    window._local.clear()


def _user(name):
    return SimpleNamespace(username=name)


async def test_limit_still_enforced_when_redis_is_down():
    check = limiter_module.rate_limiter(limit=3, window=60, scope="t")
    for _ in range(3):
        await check(_user("ann"))
    with pytest.raises(HTTPException) as e:
        await check(_user("ann"))
    assert e.value.status_code == 429
    await check(_user("ben"))  # someone else is not affected


async def test_model_limit_still_enforced_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(config, "MODEL_RATE_LIMITS", {"catalog": (2, 60)}, raising=False)
    monkeypatch.setattr(config, "DEMO_EPHEMERAL_ENABLED", False, raising=False)
    await check_model_rate("some/model", "ann")
    await check_model_rate("some/model", "ann")
    with pytest.raises(HTTPException) as e:
        await check_model_rate("some/model", "ann")
    assert e.value.status_code == 429


async def test_old_requests_leave_the_window(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(window.time, "time", lambda: clock[0])
    assert await window.hit("k", 5, 60) == 1
    clock[0] += 61
    assert await window.hit("k", 5, 60) == 1


async def test_in_process_counters_stay_bounded(monkeypatch):
    monkeypatch.setattr(window, "_LOCAL_MAX_KEYS", 10)
    for i in range(50):
        await window.hit(f"k{i}", 5, 60)
    assert len(window._local) == 10


def test_limiter_counts_by_the_logged_in_account():
    """Login token and API key of one person must land in the same bucket, so
    the account has to come from get_current_user, not from the raw header."""
    import inspect
    check = limiter_module.rate_limiter(limit=1, window=60, scope="t")
    assert inspect.signature(check).parameters["user"].default.dependency is get_current_user


_NETWORK = (ipaddress.ip_network("172.18.0.0/16"), {"172.18.0.1"})


@pytest.mark.parametrize("header, expected", [
    ("8.8.8.8", "8.8.8.8"),
    ("1.1.1.1, 8.8.8.8", "8.8.8.8"),                 # left part is made up
    ("1.1.1.1, 8.8.8.8, 172.18.0.1", "8.8.8.8"),     # our own hop skipped
    ("1.1.1.1, 192.168.1.50", "192.168.1.50"),       # home network, not a hop
    ("1.1.1.1, 100.101.102.103", "100.101.102.103"), # tailnet, not a hop
    ("1.1.1.1, nonsense", "172.18.0.9"),
    ("nonsense", "172.18.0.9"),
    ("", "172.18.0.9"),
])
def test_client_ip_ignores_what_the_caller_made_up(monkeypatch, header, expected):
    request = SimpleNamespace(headers={"x-forwarded-for": header},
                              client=SimpleNamespace(host="172.18.0.9"))
    monkeypatch.setattr(limiter_module, "_container_network", lambda: _NETWORK)
    assert limiter_module.get_client_ip(request) == expected


@pytest.mark.parametrize("peer", ["172.18.0.1", "192.168.1.50", "100.101.102.103", "8.8.4.4"])
def test_header_from_a_direct_caller_is_ignored(monkeypatch, peer):
    monkeypatch.setattr(limiter_module, "_container_network", lambda: _NETWORK)
    request = SimpleNamespace(headers={"x-forwarded-for": "1.1.1.1"},
                              client=SimpleNamespace(host=peer))
    assert limiter_module.get_client_ip(request) == peer


def test_address_header_is_ignored_when_the_network_is_not_known(monkeypatch):
    monkeypatch.setattr(limiter_module, "_container_network", lambda: None)
    request = SimpleNamespace(headers={"x-forwarded-for": "1.1.1.1"},
                              client=SimpleNamespace(host="172.18.0.9"))
    assert limiter_module.get_client_ip(request) == "172.18.0.9"


def test_network_is_read_with_its_real_size():
    routes = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
              "eth0\t00000000\t0110A8C0\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
              "eth0\t0010A8C0\t00000000\t0001\t0\t0\t0\t00F0FFFF\t0\t0\t0\n")
    network, gateways = limiter_module._read_network(routes, "192.168.16.4")
    assert str(network) == "192.168.16.0/20" and gateways == {"192.168.16.1"}
