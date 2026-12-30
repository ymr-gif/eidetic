"""Logins, tokens and sign-up rules (auth/security.py, auth/router.py).
Unit tier: mocked DB, no live services."""
import asyncio
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import auth.router as auth_router_module
import config
from auth import security
from auth.schemas import RegisterRequest
from models import User


def _user(**kw):
    base = dict(id=7, username="ann", hashed_password=security.hash_password("right-password"),
                role="user", is_active=True)
    return User(**{**base, **kw})


# ── same work for a missing user ─────────────────────────────────────────────

async def test_missing_user_costs_a_password_check_too():
    with patch.object(security, "get_user", AsyncMock(return_value=None)), \
         patch.object(security.bcrypt, "checkpw", wraps=security.bcrypt.checkpw) as check:
        assert await security.authenticate_user("nobody", "x", AsyncMock()) is None
    assert check.call_count == 1


async def test_password_check_does_not_block_other_requests():
    user = _user()
    longest_gap, last = 0.0, time.perf_counter()

    async def heartbeat():
        nonlocal longest_gap, last
        while True:
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            longest_gap, last = max(longest_gap, now - last), now

    def slow_check(_plain, _hashed):
        time.sleep(0.4)
        return True

    beat = asyncio.create_task(heartbeat())
    await asyncio.sleep(0.02)
    with patch.object(security, "get_user", AsyncMock(return_value=user)), \
         patch.object(security.bcrypt, "checkpw", slow_check):
        assert await security.authenticate_user("ann", "x", AsyncMock())
    await asyncio.sleep(0.02)
    beat.cancel()
    assert longest_gap < 0.3


async def test_database_connection_is_released_before_the_password_check():
    db, order = AsyncMock(), []
    db.close.side_effect = lambda: order.append("released")
    with patch.object(security, "get_user", AsyncMock(return_value=_user())), \
         patch.object(security.bcrypt, "checkpw", lambda *_: order.append("checked") or True):
        assert await security.authenticate_user("ann", "x", db)
    assert order == ["released", "checked"]


async def test_login_flood_is_turned_away_instead_of_queued():
    def slow_check(_plain, _hashed):
        time.sleep(0.05)
        return False

    with patch.object(security, "get_user", AsyncMock(return_value=None)), \
         patch.object(security, "_BCRYPT_MAX_PENDING", 4), \
         patch.object(security.bcrypt, "checkpw", slow_check):
        results = await asyncio.gather(
            *(security.authenticate_user("x", "x", AsyncMock()) for _ in range(10)),
            return_exceptions=True)
        refused = [r for r in results if isinstance(r, HTTPException)]
        assert len(refused) == 6 and all(r.status_code == 503 for r in refused)
        # The queue drains, so the next login is served again.
        assert await security.authenticate_user("x", "x", AsyncMock()) is None


# ── a token belongs to one account and one password ──────────────────────────

async def _who(token, user):
    request = SimpleNamespace(state=SimpleNamespace())
    with patch.object(security, "get_user", AsyncMock(return_value=user)):
        return await security.get_current_user(request, token, AsyncMock())


async def _login_token(user):
    form = SimpleNamespace(username=user.username, password="x")
    with patch.object(auth_router_module, "authenticate_user", AsyncMock(return_value=user)):
        return (await auth_router_module.login(form, AsyncMock())).access_token


async def test_token_works_for_its_own_account():
    user = _user()
    assert await _who(await _login_token(user), user) is user


async def test_token_refused_when_the_name_belongs_to_a_new_account():
    token = await _login_token(_user())
    with pytest.raises(HTTPException) as e:
        await _who(token, _user(id=8))
    assert e.value.status_code == 401


async def test_token_refused_after_a_password_change():
    token = await _login_token(_user())
    with pytest.raises(HTTPException) as e:
        await _who(token, _user(hashed_password=security.hash_password("new-password")))
    assert e.value.status_code == 401


async def test_tokens_from_before_the_upgrade_still_work():
    user = _user()
    old_style = security.create_access_token({"sub": user.username, "role": user.role})
    assert await _who(old_style, user) is user


# ── sign-up rules ────────────────────────────────────────────────────────────

async def _register(username, password="a-fine-password", taken=None):
    db = AsyncMock()
    db.add = MagicMock()
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=taken))
    with patch.object(config, "REQUIRE_INVITE", False), \
         patch.object(config, "DEMO_SEED_USERNAME", "demo"):
        return await auth_router_module.register(
            RegisterRequest(username=username, password=password), db)


@pytest.mark.parametrize("name", ["ann", " ann ", "José", "ann.b-1", "demographer"])
async def test_ordinary_names_can_sign_up(name):
    assert (await _register(name))["username"] == name.strip()


@pytest.mark.parametrize("name", [
    "ab", "x" * 65,
    "demo_ann", "Demo_ann", "demo", "DEMO",   # the clean-up would delete demo_*
    "adm\u200bin", "ann\nb", "\uff41dmin",     # looks like another name
])
async def test_bad_names_are_refused(name):
    with pytest.raises(HTTPException) as e:
        await _register(name)
    assert e.value.status_code == 422


async def test_name_taken_in_other_capitals_is_refused():
    with pytest.raises(HTTPException) as e:
        await _register("Ann", taken=7)
    assert e.value.status_code == 409


@pytest.mark.parametrize("password", ["1234567", "password123", "PASSWORD123", "x" * 73, "abcdefg\x00h", "ann-smith"])
async def test_weak_or_unusable_passwords_are_refused(password):
    with pytest.raises(HTTPException) as e:
        await _register("ann-smith", password)
    assert e.value.status_code == 422


# ── pause after wrong passwords ──────────────────────────────────────────────

def _from(address):
    return SimpleNamespace(headers={"x-forwarded-for": address},
                           client=SimpleNamespace(host="172.18.0.9"))


@pytest.fixture(autouse=True)
def behind_nginx(monkeypatch):
    from rate_limiter import rate_limiter as limiter_module
    monkeypatch.setattr(limiter_module, "_is_our_proxy", lambda peer: peer is not None)


@pytest.fixture
def no_redis(monkeypatch):
    from rate_limiter import window
    monkeypatch.setattr(window, "get_redis", MagicMock(side_effect=RuntimeError("no redis")))
    window._local.clear()
    yield
    window._local.clear()


async def _try_login(request, name="ann", ok=False):
    form = SimpleNamespace(username=name, password="x")
    with patch.object(auth_router_module, "authenticate_user",
                      AsyncMock(return_value=_user() if ok else None)):
        try:
            await auth_router_module.login(form, AsyncMock(), request)
            return 200
        except HTTPException as e:
            return e.status_code


async def test_wrong_passwords_never_pause_a_login_by_default(monkeypatch, no_redis):
    monkeypatch.delenv("LOGIN_MAX_FAILURES", raising=False)
    assert {await _try_login(_from("8.8.8.8")) for _ in range(15)} == {401}


async def test_wrong_passwords_pause_that_caller_and_name_only(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    monkeypatch.setattr(config, "DEMO_EPHEMERAL_ENABLED", False)
    here = _from("8.8.8.8")
    assert [await _try_login(here) for _ in range(4)] == [401, 401, 401, 429]
    assert await _try_login(here, ok=True) == 429
    assert await _try_login(here, name="ben") == 401
    assert await _try_login(_from("9.9.9.9"), ok=True) == 200


async def test_a_good_login_clears_the_count(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    monkeypatch.setattr(config, "DEMO_EPHEMERAL_ENABLED", False)
    here = _from("8.8.8.8")
    codes = [await _try_login(here, ok=ok) for ok in (False, False, True, False, False, True)]
    assert codes == [401, 401, 200, 401, 401, 200]


async def test_public_demo_login_is_never_paused(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    monkeypatch.setattr(config, "DEMO_SEED_USERNAME", "demo")
    assert {await _try_login(_from("8.8.8.8"), name="demo") for _ in range(6)} == {401}


async def test_many_tries_at_once_cannot_slip_past_the_pause(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")

    async def slow_no(*_):
        await asyncio.sleep(0.01)

    form, checked = SimpleNamespace(username="ann", password="x"), AsyncMock(side_effect=slow_no)
    with patch.object(auth_router_module, "authenticate_user", checked):
        await asyncio.gather(*(auth_router_module.login(form, AsyncMock(), _from("8.8.8.8"))
                               for _ in range(20)), return_exceptions=True)
    assert checked.await_count == 3


async def test_retrying_while_paused_does_not_extend_the_pause(monkeypatch, no_redis):
    from rate_limiter import window
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    clock = [1000.0]
    monkeypatch.setattr(window.time, "time", lambda: clock[0])
    codes = []
    for _ in range(16):
        codes.append(await _try_login(_from("8.8.8.8")))
        clock[0] += 60
    assert codes[:3] == [401, 401, 429] and codes[15] == 401


async def test_one_ipv6_connection_is_one_caller(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    codes = [await _try_login(_from(f"2600:1:2:3::{i}")) for i in range(1, 5)]
    assert codes == [401, 401, 429, 429]


async def test_a_busy_server_does_not_count_as_a_wrong_password(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    form = SimpleNamespace(username="ann", password="x")
    with patch.object(auth_router_module, "authenticate_user",
                      AsyncMock(side_effect=HTTPException(status_code=503))):
        for _ in range(5):
            with pytest.raises(HTTPException) as e:
                await auth_router_module.login(form, AsyncMock(), _from("8.8.8.8"))
            assert e.value.status_code == 503


# ── visitors behind the site's own Cloudflare Worker ─────────────────────────

_CLOUDFLARE_A, _CLOUDFLARE_B = "172.68.10.20", "2a06:98c0:3600::103"


def _through(worker: str, visitor: str, cloudflare: str = _CLOUDFLARE_A):
    return SimpleNamespace(client=SimpleNamespace(host="172.18.0.9"), headers={
        "x-forwarded-for": cloudflare, "cf-worker": worker, "cf-connecting-ip": visitor})


async def test_one_visitor_cannot_pause_another_behind_cloudflare(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    monkeypatch.setattr(config, "DEMO_EPHEMERAL_ENABLED", False)
    guesser, owner = _through("eidetic.work", "8.8.8.8"), _through("eidetic.work", "9.9.9.9")
    assert [await _try_login(guesser) for _ in range(4)] == [401, 401, 429, 429]
    assert await _try_login(owner, ok=True) == 200


async def test_changing_cloudflare_address_does_not_reset_the_count(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    codes = [await _try_login(_through("eidetic.work", "8.8.8.8", via))
             for via in (_CLOUDFLARE_A, _CLOUDFLARE_B, _CLOUDFLARE_A)]
    assert codes == [401, 401, 429]


async def test_made_up_visitor_addresses_do_not_help(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    foreign = [await _try_login(_through("someone-else.com", f"9.9.9.{i}")) for i in range(4)]
    direct = [await _try_login(_through("eidetic.work", f"9.9.9.{i}", "8.8.4.4")) for i in range(4)]
    assert foreign == direct == [401, 401, 429, 429]


async def test_someone_elses_worker_cannot_pause_a_real_visitor(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "2")
    monkeypatch.setattr(config, "DEMO_EPHEMERAL_ENABLED", False)
    for _ in range(5):
        await _try_login(_through("someone-else.com", "9.9.9.9"))
    assert await _try_login(_through("eidetic.work", "9.9.9.9"), ok=True) == 200


@pytest.mark.parametrize("visitor", ["", "nonsense", "8.8.8.8, 9.9.9.9"])
async def test_unreadable_visitor_address_falls_back_to_the_shared_one(visitor):
    from rate_limiter.rate_limiter import get_client_ip
    assert get_client_ip(_through("eidetic.work", visitor)) == _CLOUDFLARE_A


async def test_log_says_once_how_visitors_are_told_apart_and_never_the_address(monkeypatch, no_redis, caplog):
    from rate_limiter import edge
    monkeypatch.setattr(edge, "_told", set())
    monkeypatch.delenv("LOGIN_MAX_FAILURES", raising=False)
    with caplog.at_level("INFO", logger="rate_limiter"):
        for _ in range(2):
            await _try_login(_through("eidetic.work", "8.8.8.8"), name="demo")
            await _try_login(_through("someone-else.com", "8.8.8.8"), name="demo")
    said = [r.getMessage() for r in caplog.records if "visitor address" in r.getMessage()]
    assert len(said) == 2 and "our Worker" in said[0] and "another Worker" in said[1]
    assert not any("8.8.8.8" in line or _CLOUDFLARE_A in line for line in said)


async def test_one_home_with_many_ipv6_addresses_is_one_visitor_behind_cloudflare(monkeypatch, no_redis):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    codes = [await _try_login(_through("eidetic.work", f"2001:4860:1:2::{i}")) for i in range(1, 6)]
    assert codes == [401, 401, 401, 429, 429]
    assert await _try_login(_through("eidetic.work", "2001:4860:1:3::1"), ok=True) == 200
