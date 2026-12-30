"""Admins hear once that something people use has stopped answering."""
from types import SimpleNamespace

import pytest

import config
from llm.catalog import stopped


class _Redis:
    def __init__(self):
        self.told = set()

    async def sadd(self, key, m):
        new = m not in self.told
        self.told.add(m)
        return int(new)

    async def srem(self, key, *ms):
        self.told -= set(ms)


class _DB:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, q):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [7]))


@pytest.fixture
def sent(monkeypatch):
    import core.db as db
    import core.redis_client as rc
    import services.notification as notification
    out, redis = [], _Redis()

    async def notify(user_id, event_type, subject, body, url=None):
        out.append((user_id, event_type, body))

    monkeypatch.setattr(config, "USE_REDIS", True)
    monkeypatch.setattr(rc, "get_redis", lambda: redis)
    monkeypatch.setattr(db, "AsyncSessionLocal", _DB)
    monkeypatch.setattr(notification, "notify", notify)
    return out


@pytest.mark.asyncio
async def test_once_and_again_after_it_came_back(sent):
    await stopped.tell_admins({"openai/gpt-oss-20b"}, set())
    await stopped.tell_admins({"openai/gpt-oss-20b"}, set())
    assert sent == [(7, "model_stopped", "GPT OSS 20B has stopped answering. Other models answer in its place.")]

    await stopped.tell_admins(set(), {"openai/gpt-oss-20b"})
    await stopped.tell_admins({"openai/gpt-oss-20b"}, set())
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_the_search_model_too(sent):
    await stopped.tell_admins(set(), set(), search_ok=True)
    assert sent == []
    await stopped.tell_admins(set(), set(), search_ok=False)
    assert "search model has stopped" in sent[0][2]


@pytest.mark.asyncio
async def test_a_failure_here_never_breaks_the_check(monkeypatch, sent):
    import core.redis_client as rc

    def broken():
        raise RuntimeError("redis down")

    monkeypatch.setattr(rc, "get_redis", broken)
    await stopped.tell_admins({"a/model"}, set())
    assert sent == []
