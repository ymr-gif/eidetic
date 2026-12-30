"""PUT /admin/env/{key}: secrets are not sent back, one call changes one setting."""
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from api.admin import env as env_module


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("PROBE_ONE=1\n")
    monkeypatch.setattr(env_module, "ENV_PATH", path)
    for key in ("PROBE_ONE", "PROBE_API_KEY"):
        monkeypatch.setenv(key, "before")  # put back after the test
    return path


async def _put(key, value):
    db = AsyncMock()
    db.add = MagicMock()
    return await env_module.update_env(
        key, env_module.EnvUpdateRequest(value=value), db, SimpleNamespace(id=1))


async def test_secret_is_saved_but_not_sent_back(env_file):
    out = await _put("PROBE_API_KEY", "made-up-secret-value-123")
    assert "made-up-secret-value-123" in env_file.read_text()
    assert "made-up-secret-value-123" not in str(out)


async def test_plain_setting_still_updates(env_file):
    assert (await _put("PROBE_ONE", "2"))["updated"] is True
    assert "PROBE_ONE=2" in env_file.read_text()


@pytest.mark.parametrize("key, value", [
    ("PROBE_ONE", "2\nPROBE_TWO=3"), ("PROBE_ONE", "2\rPROBE_TWO=3"),
    ("PROBE_ONE", "'2"), ("PROBE_ONE", '"2'), ("PROBE_ONE", "2 # x"), ("PROBE_ONE", "${JWT_SECRET_KEY}"),
    ("PROBE ONE", "2"), ("PROBE_ONE\nX", "2"), ("probe=1", "2"), ("", "2"),
])
async def test_a_call_cannot_write_a_second_setting(env_file, key, value):
    with pytest.raises(HTTPException) as e:
        await _put(key, value)
    assert e.value.status_code == 422
    assert env_file.read_text() == "PROBE_ONE=1\n"


@pytest.mark.parametrize("key, value, shown", [
    ("X_API_KEY", "nvapi-0123456789abcdef", "...cdef"),
    ("DB_PASSWORD", "hunter22", "..."),
    ("GRAPH_AUTH", "neo4j/hunter22", "..."),
    ("DATABASE_URL", "postgresql+asyncpg://app:hunter22@db:5432/x", "postgresql+asyncpg://...@db:5432/x"),
    ("REDIS_URL", "redis://:hunter22@redis:6379/0", "redis://...@redis:6379/0"),
    ("REDIS_URL", "redis://:hun/ter@22@redis:6379/0", "redis://...@redis:6379/0"),
    ("HOOK_URL", "https://x.test/a?api_key=hunter22&b=1", "https://x.test/a?api_key=...&b=1"),
    ("REDIS_URL", "redis://redis:6379/0", "redis://redis:6379/0"),
    ("LLM_BACKEND", "nim", "nim"),
])
def test_settings_list_hides_passwords(key, value, shown):
    assert env_module._mask(key, value) == shown


async def test_a_setting_never_shows_another_ones_value(env_file):
    env_file.write_text("PROBE_API_KEY=made-up-secret-value-123\nPROBE_ONE=${PROBE_API_KEY}\n")
    assert "made-up-secret" not in str(await env_module.list_env(admin=None))
