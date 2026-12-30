"""Connecting an outside account only finishes in the browser that began it."""
import json
import types
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import integrations as intg


class Redis(dict):
    async def setex(self, key, _ttl, value): self[key] = value
    async def get(self, key): return self.get_now(key)
    async def delete(self, key): self.pop(key, None)
    def get_now(self, key): return dict.get(self, key)


@pytest.fixture
def site(monkeypatch):
    redis, exchange = Redis(), AsyncMock(return_value={"access_token": "t"})
    connector = types.SimpleNamespace(get_auth_url=lambda s: f"https://provider/?state={s}", exchange_code=exchange)
    monkeypatch.setattr(intg, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(intg, "get_connector", lambda _t: connector)
    monkeypatch.setattr(intg, "fernet_ready", lambda: True)
    monkeypatch.setattr(intg, "encrypt_token", lambda t: t)
    monkeypatch.setitem(intg._CLIENT_ID_MAP, "gmail", ("id", "GOOGLE_CLIENT_ID"))
    db = MagicMock(commit=AsyncMock())
    db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=lambda: None))
    app = FastAPI()
    app.include_router(intg.router)
    path = next(r.path for r in app.routes if r.path.endswith("/oauth/start"))
    app.dependency_overrides[intg.get_current_user] = lambda: types.SimpleNamespace(id=7)
    app.dependency_overrides[intg.get_db] = lambda: db
    return types.SimpleNamespace(app=app, base=path[: -len("/start")], redis=redis, exchange=exchange, db=db)


def _start(site, browser):
    got = browser.get(f"{site.base}/start", params={"connector_type": "gmail"})
    assert got.status_code == 200
    return got, got.json()["url"].split("state=")[1]


def test_same_browser_connects(site):
    browser = TestClient(site.app)
    got, state = _start(site, browser)
    cookie = got.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert browser.get(f"{site.base}/callback", params={"code": "c", "state": state}).status_code == 200
    assert site.db.add.call_args[0][0].user_id == 7


def test_link_opened_in_another_browser_is_refused(site):
    _, state = _start(site, TestClient(site.app))
    got = TestClient(site.app).get(f"{site.base}/callback", params={"code": "c", "state": state})
    assert got.status_code == 400 and "not started in this browser" in got.text
    assert got.headers["content-type"].startswith("text/html")
    site.exchange.assert_not_awaited()
    assert json.loads(site.redis[f"intg:state:{state}"])["user_id"] == 7  # the real one can still finish


def test_an_old_link_gets_a_page_too(site):
    browser = TestClient(site.app)
    _, state = _start(site, browser)
    site.redis.clear()
    got = browser.get(f"{site.base}/callback", params={"code": "c", "state": state})
    assert got.status_code == 400 and "<p role=\"alert\">" in got.text and "press Connect again" in got.text
