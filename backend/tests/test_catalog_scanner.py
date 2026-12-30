"""llm/catalog/scanner.py, the model catalog scan.
Unit tier: the model client, store and publish are faked."""
import asyncio
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import httpx
import pytest

import config
import llm.client as llm_client
from llm.catalog import cache as catalog_cache
from llm.catalog import picture_check, scanner, stopped


class _FakeResp:
    def __init__(self, status_code, data=None):
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=None, response=self)


class _FakeStreamResp:
    """Fake stream for probe_ttfb. "ttfb_no_content" sends only an empty role delta;
    "ttfb_reasoning_only" spends the budget on reasoning and stops at "length".
    Both leave ttfb_ms null, with different reasons."""
    def __init__(self, outcome: str):
        self.status_code = 429 if outcome == "ttfb_429" else 200
        self._outcome = outcome

    async def aiter_lines(self):
        if self._outcome == "ttfb_no_content":
            yield 'data: {"choices":[{"delta":{"role":"assistant"}}]}'
            yield "data: [DONE]"
            return
        if self._outcome == "ttfb_reasoning_only":
            yield 'data: {"choices":[{"delta":{"role":"assistant","reasoning_content":"Say hi"},"finish_reason":"length"}]}'
            yield "data: [DONE]"
            return
        yield 'data: {"choices":[{"delta":{"role":"assistant","content":""}}]}'
        yield 'data: {"choices":[{"delta":{"content":"hi"}}]}'
        yield "data: [DONE]"


class _FakeStreamCM:
    def __init__(self, outcome: str):
        self._resp = _FakeStreamResp(outcome)

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *a):
        return False


class _FakeScanClient:
    """`outcomes[model_id]` is what the first probe returns: 'live' (default),
    'reasoning_leak', 404, 410, 429, 'timeout' or 'error'. The verify_* and
    ttfb_* values answer it as live and change only the second probe."""

    def __init__(self, listed_models: list[str], outcomes: dict | None = None, pictures: dict | None = None):
        self.listed_models = listed_models
        self.pictures = pictures or {}   # id -> the answer about a picture, or a refusal's status
        self.picture_bodies: list[dict] = []
        self.outcomes = outcomes or {}
        self.post_calls: list[str] = []

    async def get(self, url, headers=None, timeout=None):
        return _FakeResp(200, {"data": [{"id": m} for m in self.listed_models]})

    async def post(self, url, headers=None, json=None, timeout=None):
        model_id = json["model"]
        outcome = self.outcomes.get(model_id, "live")

        if isinstance(json["messages"][0]["content"], list):
            self.picture_bodies.append(json)
            answer = self.pictures.get(model_id, 503)
            if isinstance(answer, int):
                return _FakeResp(answer)
            return _FakeResp(200, {"choices": [{"message": {"content": answer}}]})

        if json.get("tools"):
            # verify_model's tool-call check: a second call, only after a live first probe.
            if outcome == "verify_fabricated":
                # A well-formed-looking tool call with arguments the schema never had.
                return _FakeResp(200, {"choices": [{"message": {"content": None, "tool_calls": [
                    {"id": "1", "type": "function", "function": {
                        "name": "get_weather",
                        "arguments": '{"location": "Paris", "temperature": 20, "humidity": 50}',
                    }},
                ]}}]})
            if outcome == "verify_no_call":
                return _FakeResp(200, {"choices": [{"message": {"content": "I can't check that."}}]})
            if outcome == "verify_leak":
                return _FakeResp(200, {"choices": [{"message": {
                    "content": "Let me think about this before I answer the question.",
                    "tool_calls": [{"id": "1", "type": "function", "function": {
                        "name": "get_weather", "arguments": '{"location": "Paris"}',
                    }}],
                }}]})
            return _FakeResp(200, {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "1", "type": "function", "function": {
                    "name": "get_weather", "arguments": '{"location": "Paris"}',
                }},
            ]}}]})

        self.post_calls.append(model_id)

        if outcome == "timeout":
            raise httpx.TimeoutException("timed out")
        if outcome == "error":
            raise RuntimeError("boom")
        if outcome in (404, 410, 429):
            return _FakeResp(outcome)
        if outcome == "reasoning_leak":
            return _FakeResp(200, {"choices": [{"message": {
                "reasoning_content": "thinking about it...", "content": "",
            }}]})
        return _FakeResp(200, {"choices": [{"message": {"content": "hi"}}]})

    def stream(self, method, url, headers=None, json=None, timeout=None):
        model_id = json["model"]
        return _FakeStreamCM(self.outcomes.get(model_id, "live"))


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr(config, "LLM_BACKEND", "nim", raising=False)
    monkeypatch.setattr(config, "USE_REDIS", False, raising=False)  # skip the Redis lock/meta path
    monkeypatch.setattr(config, "CATALOG_PROBE_CONCURRENCY", 6, raising=False)
    monkeypatch.setattr(config, "CATALOG_PROBE_TIMEOUT", 5, raising=False)
    monkeypatch.setattr(config, "CATALOG_CHECK_GAP", 0)
    monkeypatch.setattr(scanner, "_PAUSE_S", 0)
    monkeypatch.setattr(scanner, "_kept_here", {})
    monkeypatch.setattr(config, "MODELS", {"llama": "openai/gpt-oss-20b"}, raising=False)
    _FakeDB.settings.clear()
    catalog_cache._reset_for_tests()
    yield
    catalog_cache._reset_for_tests()


class _FakeDB:
    settings: dict = {}  # the settings table

    async def get(self, _model, key):
        return self.settings.get(key)

    def add(self, row):
        self.settings[row.key] = row

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def commit(self):
        pass


class _Upserts(list):
    told = None  # what stopped.tell_admins was given


def _wire_store(monkeypatch, *, existing_status=None, delisted_calls=None, in_use=(),
                fail_count=1, search_ok=True):
    existing_status = existing_status or {}
    upserts = _Upserts()
    delisted_calls = delisted_calls if delisted_calls is not None else []

    async def _fake_list_rows(db, **kwargs):
        return [SimpleNamespace(id=k, status=v) for k, v in existing_status.items()]

    async def _fake_upsert(db, model_id, *, status, http_status, latency_ms, label, reasoning=None,
                            ttfb_ms=None, tool_ok=None, reasoning_leak=None, ttfb_fail_reason=None, verified=False):
        upserts.append({
            "id": model_id, "status": status, "http_status": http_status,
            "latency_ms": latency_ms, "label": label,
            "reasoning": reasoning, "ttfb_ms": ttfb_ms, "tool_ok": tool_ok,
            "reasoning_leak": reasoning_leak, "ttfb_fail_reason": ttfb_fail_reason, "verified": verified,
        })
        return SimpleNamespace(fail_count=0 if status == "live" else fail_count)

    async def _fake_in_use(db):
        return set(in_use)

    async def _fake_tell(stopped_ids, answering, *, search_ok=None):
        upserts.told = (stopped_ids, answering, search_ok)

    async def _fake_search():
        return search_ok

    async def _fake_mark_delisted(db, seen_ids):
        delisted_calls.append(seen_ids)
        return len(existing_status.keys() - seen_ids)

    async def _fake_publish(entries=None):
        pass

    monkeypatch.setattr(scanner, "list_rows", _fake_list_rows)
    monkeypatch.setattr(scanner, "upsert_scan_result", _fake_upsert)
    monkeypatch.setattr(scanner, "mark_delisted", _fake_mark_delisted)
    monkeypatch.setattr(scanner, "models_in_use", _fake_in_use)
    monkeypatch.setattr(scanner, "worth_another_look", lambda rows: set())
    monkeypatch.setattr(stopped, "tell_admins", _fake_tell)
    monkeypatch.setattr(stopped, "search_model_answers", _fake_search)
    monkeypatch.setattr(scanner, "AsyncSessionLocal", lambda: _FakeDB())
    monkeypatch.setattr(catalog_cache, "publish", _fake_publish)
    return upserts, delisted_calls


class TestRunScan:
    @pytest.mark.asyncio
    async def test_homeserver_mode_skips_entirely(self, monkeypatch):
        monkeypatch.setattr(config, "LLM_BACKEND", "homeserver", raising=False)
        result = await scanner.run_scan(trigger="manual")
        assert result == {"skipped": "homeserver"}

    @pytest.mark.asyncio
    async def test_status_mapping_live_not_found_gone_timeout_error(self, monkeypatch):
        models = ["good/live-model", "bad/not-found", "dead/gone-model", "slow/timeout-model", "broken/error-model"]
        fake = _FakeScanClient(models, outcomes={
            "bad/not-found": 404, "dead/gone-model": 410,
            "slow/timeout-model": "timeout", "broken/error-model": "error",
        })
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        result = await scanner.run_scan(trigger="manual")

        by_id = {u["id"]: u for u in upserts}
        assert by_id["good/live-model"]["status"] == "live"
        assert by_id["bad/not-found"]["status"] == "not_found"
        assert by_id["dead/gone-model"]["status"] == "gone"
        assert by_id["slow/timeout-model"]["status"] == "timeout"
        assert by_id["broken/error-model"]["status"] == "error"
        assert result["scanned"] == 5

    @pytest.mark.asyncio
    async def test_429_is_asked_again_and_then_leaves_the_row_alone(self, monkeypatch):
        fake = _FakeScanClient(["flaky/model", "good/model"], outcomes={"flaky/model": 429})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, delisted = _wire_store(monkeypatch, existing_status={"flaky/model": "live"})

        result = await scanner.run_scan(trigger="manual")

        assert [u["id"] for u in upserts] == ["good/model"]
        assert fake.post_calls.count("flaky/model") == 2
        assert result["kept_429"] == 1
        assert "flaky/model" in delisted[0]  # still on the list, so not delisted

    @pytest.mark.asyncio
    async def test_429_on_the_text_check_leaves_the_row_alone(self, monkeypatch):
        fake = _FakeScanClient(["flaky/model", "good/model"], outcomes={"flaky/model": "ttfb_429"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch, existing_status={"flaky/model": "live"})

        await scanner.run_scan(trigger="manual")

        assert [u["id"] for u in upserts] == ["good/model"]

    @pytest.mark.asyncio
    async def test_429_with_no_prior_row_falls_back_to_error(self, monkeypatch):
        fake = _FakeScanClient(["brandnew/model"], outcomes={"brandnew/model": 429})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch, existing_status={})

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["status"] == "error"

    @pytest.mark.asyncio
    async def test_non_chat_candidates_are_filtered_out(self, monkeypatch):
        fake = _FakeScanClient(["openai/gpt-oss-20b", "nvidia/nv-embedqa-e5-v5", "some/reranker-model"])
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        probed_ids = {u["id"] for u in upserts}
        assert "openai/gpt-oss-20b" in probed_ids
        assert "nvidia/nv-embedqa-e5-v5" not in probed_ids
        assert "some/reranker-model" not in probed_ids
        assert "nvidia/nv-embedqa-e5-v5" not in fake.post_calls
        assert "some/reranker-model" not in fake.post_calls

    @pytest.mark.asyncio
    async def test_delisting_uses_this_scans_candidate_set(self, monkeypatch):
        fake = _FakeScanClient(["still/here"])
        monkeypatch.setattr(llm_client, "client", fake)
        _, delisted_calls = _wire_store(monkeypatch, existing_status={"still/here": "live", "gone/now": "live"})

        await scanner.run_scan(trigger="manual")

        assert delisted_calls == [{"still/here"}]

    @pytest.mark.asyncio
    async def test_ttfb_and_tool_ok_recorded_for_a_well_formed_live_model(self, monkeypatch):
        """A live model also gets ttfb_ms (streaming probe) and tool_ok (tool-call check)."""
        fake = _FakeScanClient(["good/model"])
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        row = upserts[0]
        assert row["verified"] is True
        assert row["ttfb_ms"] is not None and row["ttfb_ms"] >= 0
        assert row["tool_ok"] is True

    @pytest.mark.asyncio
    async def test_tool_ok_false_when_model_fabricates_argument_keys(self, monkeypatch):
        """A tool call with undeclared (invented) arguments must fail tool_ok."""
        fake = _FakeScanClient(["vendor/made-up-keys"], outcomes={"vendor/made-up-keys": "verify_fabricated"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["status"] == "live"        # the base probe still succeeds
        assert upserts[0]["tool_ok"] is False         # but the stricter check rejects it

    @pytest.mark.asyncio
    async def test_tool_ok_false_when_model_never_calls_the_tool(self, monkeypatch):
        fake = _FakeScanClient(["refuses/tools"], outcomes={"refuses/tools": "verify_no_call"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["tool_ok"] is False

    @pytest.mark.asyncio
    async def test_reasoning_leak_flag_from_verify_probe_content(self, monkeypatch):
        fake = _FakeScanClient(["leaky/verify-model"], outcomes={"leaky/verify-model": "verify_leak"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["reasoning_leak"] is True

    @pytest.mark.asyncio
    async def test_ttfb_none_when_stream_never_yields_content(self, monkeypatch):
        fake = _FakeScanClient(["slow/never-answers"], outcomes={"slow/never-answers": "ttfb_no_content"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["ttfb_ms"] is None
        assert upserts[0]["ttfb_fail_reason"] == "no_content"
        assert upserts[0]["status"] == "error"  # HTTP 200 without a word is not an answer

    @pytest.mark.asyncio
    async def test_ttfb_reasoning_only_repro_recorded_distinctly_and_not_promotable(self, monkeypatch):
        """A model that only reasons until "length" gets its own reason, and
        ttfb_ms stays null so it is never promotable."""
        fake = _FakeScanClient(["meta/muse-glimmer-30b"], outcomes={"meta/muse-glimmer-30b": "ttfb_reasoning_only"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["ttfb_ms"] is None
        assert upserts[0]["ttfb_fail_reason"] == "reasoning_only"
        assert upserts[0]["status"] == "error"  # it never wrote a word to read
        assert upserts[0]["verified"] is True  # the second probe pass did run

    @pytest.mark.asyncio
    async def test_verified_stays_false_and_ttfb_tool_ok_stay_none_for_a_non_live_result(self, monkeypatch):
        """A model that fails the first probe gets no second pass."""
        fake = _FakeScanClient(["dead/model"], outcomes={"dead/model": 404})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        row = upserts[0]
        assert row["status"] == "not_found"
        assert row["verified"] is False
        assert row["ttfb_ms"] is None
        assert row["tool_ok"] is None
        assert row["reasoning_leak"] is None

    @pytest.mark.asyncio
    async def test_reasoning_flag_set_when_content_empty_but_reasoning_content_present(self, monkeypatch):
        fake = _FakeScanClient(["leaky/reasoning-model"], outcomes={"leaky/reasoning-model": "reasoning_leak"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["reasoning"] is True

    @pytest.mark.asyncio
    async def test_reasoning_flag_false_for_a_normal_response(self, monkeypatch):
        fake = _FakeScanClient(["normal/model"])
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert upserts[0]["reasoning"] is False

    @pytest.mark.asyncio
    async def test_probe_concurrency_never_exceeds_configured_limit(self, monkeypatch):
        monkeypatch.setattr(config, "CATALOG_PROBE_CONCURRENCY", 2, raising=False)
        models = [f"vendor/model-{i}" for i in range(6)]

        in_flight = 0
        max_in_flight = 0
        lock = asyncio.Lock()

        class _ConcurrencyTrackingClient(_FakeScanClient):
            async def post(self, url, headers=None, json=None, timeout=None):
                nonlocal in_flight, max_in_flight
                async with lock:
                    in_flight += 1
                    max_in_flight = max(max_in_flight, in_flight)
                await asyncio.sleep(0.01)
                async with lock:
                    in_flight -= 1
                return await super().post(url, headers=headers, json=json, timeout=timeout)

        fake = _ConcurrencyTrackingClient(models)
        monkeypatch.setattr(llm_client, "client", fake)
        _wire_store(monkeypatch)

        await scanner.run_scan(trigger="manual")

        assert max_in_flight <= 2

    @pytest.mark.asyncio
    async def test_redis_lock_prevents_concurrent_scans(self, monkeypatch):
        monkeypatch.setattr(config, "USE_REDIS", True, raising=False)

        class _LockedRedis:
            async def set(self, key, value, nx=None, ex=None):
                return None  # NX set fails — someone else holds the lock

        import core.redis_client as rc
        monkeypatch.setattr(rc, "get_redis", lambda: _LockedRedis())

        result = await scanner.run_scan(trigger="manual")
        assert result == {"skipped": "already_running"}

    @pytest.mark.asyncio
    async def test_db_session_only_opened_after_all_network_calls_complete(self, monkeypatch):
        """Never hold a DB session open across the network probes
        — assert AsyncSessionLocal isn't touched until every probe/list call
        has already returned."""
        fake = _FakeScanClient(["a/model", "b/model"])
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        session_opened_at = []

        real_session_factory = scanner.AsyncSessionLocal

        def _tracking_factory():
            session_opened_at.append(len(fake.post_calls))
            return real_session_factory()

        monkeypatch.setattr(scanner, "AsyncSessionLocal", _tracking_factory)

        await scanner.run_scan(trigger="manual")

        # By the time the DB session opens, both probes already ran.
        assert session_opened_at == [2]

    @pytest.mark.asyncio
    async def test_calls_start_apart(self, monkeypatch):
        monkeypatch.setattr(config, "CATALOG_CHECK_GAP", 0.05)
        starts = []

        class _Timed(_FakeScanClient):
            async def post(self, *a, **kw):
                starts.append(asyncio.get_running_loop().time())
                return await super().post(*a, **kw)

        monkeypatch.setattr(llm_client, "client", _Timed(["a/model", "b/model", "c/model"]))
        _wire_store(monkeypatch)

        await scanner.run_scan()

        gaps = [b - a for a, b in zip(starts, starts[1:])]
        assert len(starts) == 6 and min(gaps) >= 0.045

    @pytest.mark.asyncio
    async def test_a_timeout_gets_a_second_try_and_a_retired_model_does_not(self, monkeypatch):
        class _SlowOnce(_FakeScanClient):
            async def post(self, url, headers=None, json=None, timeout=None):
                if json["model"] == "slow/once" and "slow/once" not in self.post_calls:
                    self.post_calls.append("slow/once")
                    raise httpx.ReadTimeout("slow")
                return await super().post(url, headers=headers, json=json, timeout=timeout)

        fake = _SlowOnce(["slow/once", "dead/model"], outcomes={"dead/model": 410})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, _ = _wire_store(monkeypatch)

        await scanner.run_scan()

        assert {u["id"]: u["status"] for u in upserts} == {"slow/once": "live", "dead/model": "gone"}
        assert fake.post_calls.count("dead/model") == 1


class TestNothingAnswered:
    @pytest.mark.asyncio
    async def test_a_full_check_in_which_nothing_answers_changes_nothing(self, monkeypatch):
        fake = _FakeScanClient(["a/model", "b/model"], outcomes={"a/model": "error", "b/model": "timeout"})
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, delisted = _wire_store(monkeypatch, existing_status={"a/model": "live"}, in_use={"a/model"})

        assert await scanner.run_scan() == {"failed": "nothing_answered", "kind": "full"}
        assert upserts == [] and delisted == [] and upserts.told is None
        assert await scanner.get_scan_meta() is None          # so the schedule tries again
        assert (await scanner.last_try())["kind"] == "full"

    @pytest.mark.asyncio
    async def test_no_list_of_models_changes_nothing(self, monkeypatch):
        class _NoList(_FakeScanClient):
            async def get(self, *a, **kw):
                raise httpx.ConnectError("no network")

        monkeypatch.setattr(llm_client, "client", _NoList([]))
        upserts, delisted = _wire_store(monkeypatch, existing_status={"a/model": "live"})

        assert await scanner.run_scan() == {"failed": "list", "kind": "full"}
        assert upserts == [] and delisted == []

    @pytest.mark.asyncio
    async def test_a_small_check_with_no_connection_changes_nothing(self, monkeypatch):
        monkeypatch.setattr(llm_client, "client", _FakeScanClient([], outcomes={"a/model": "error"}))
        upserts, _ = _wire_store(monkeypatch, existing_status={"a/model": "live"}, in_use={"a/model"})

        assert await scanner.run_scan(kind="small") == {"failed": "nothing_answered", "kind": "small"}
        assert upserts == []

    @pytest.mark.asyncio
    async def test_a_small_check_believes_retired(self, monkeypatch):
        monkeypatch.setattr(llm_client, "client", _FakeScanClient([], outcomes={"a/model": 410}))
        upserts, _ = _wire_store(monkeypatch, existing_status={"a/model": "live"}, in_use={"a/model"})

        result = await scanner.run_scan(kind="small")

        assert upserts[0]["status"] == "gone" and result["stopped"] == ["a/model"]


class TestSmallCheck:
    @pytest.mark.asyncio
    async def test_asks_only_the_models_in_use_and_delists_nothing(self, monkeypatch):
        fake = _FakeScanClient(["a/model", "b/model"])
        monkeypatch.setattr(llm_client, "client", fake)
        upserts, delisted = _wire_store(
            monkeypatch, existing_status={"a/model": "live", "b/model": "live"}, in_use={"a/model"}, search_ok=False)

        result = await scanner.run_scan(kind="small")

        assert [u["id"] for u in upserts] == ["a/model"] and delisted == []
        assert result["search_ok"] is False and upserts.told == (set(), {"a/model"}, False)
        assert (await scanner.get_scan_meta("small"))["scanned"] == 1
        assert await scanner.get_scan_meta("full") is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outcome,fail_count,told", [(410, 1, True), ("timeout", 1, False), ("timeout", 2, True)])
    async def test_admins_hear_of_it_once_it_is_sure(self, monkeypatch, outcome, fail_count, told):
        monkeypatch.setattr(llm_client, "client", _FakeScanClient([], outcomes={"a/model": outcome}))
        upserts, _ = _wire_store(monkeypatch, in_use={"a/model", "good/model"}, fail_count=fail_count)

        result = await scanner.run_scan(kind="small")

        assert result["stopped"] == ["a/model"]
        assert upserts.told[0] == ({"a/model"} if told else set())


# -- "reads pictures": only for a model that really answered about one ----------

_SEES, _BLIND = "maker/sees-vision", "maker/blind-vision"


async def _seen():
    return await picture_check.load(_FakeDB())


async def _scan(monkeypatch, models, kind="full", outcomes=None, pictures=None, **store):
    fake = _FakeScanClient(models, outcomes=outcomes, pictures=pictures)
    monkeypatch.setattr(llm_client, "client", fake)
    upserts, _ = _wire_store(monkeypatch, **store)
    await scanner.run_scan(trigger="manual", kind=kind)
    return fake, upserts


class TestPictureCheck:
    @pytest.mark.asyncio
    async def test_only_the_model_that_names_the_colour_reads_pictures(self, monkeypatch):
        fake, upserts = await _scan(monkeypatch, [_SEES, _BLIND, "openai/gpt-oss-20b"],
                                    pictures={_SEES: "Red.", _BLIND: "I cannot see images."})
        assert await _seen() == {_SEES}
        # a model that cannot read pictures is never sent one
        assert sorted(b["model"] for b in fake.picture_bodies) == [_BLIND, _SEES]
        assert len(upserts) == 3  # the rows are still written

    @pytest.mark.asyncio
    async def test_a_refused_picture_takes_the_label_away_and_429_does_not(self, monkeypatch):
        await _scan(monkeypatch, [_SEES, _BLIND], pictures={_SEES: "red", _BLIND: "red"})
        assert await _seen() == {_SEES, _BLIND}
        await _scan(monkeypatch, [_SEES, _BLIND], pictures={_SEES: 503, _BLIND: 429})
        assert await _seen() == {_BLIND}

    @pytest.mark.asyncio
    async def test_a_model_that_stopped_answering_words_loses_the_label(self, monkeypatch):
        await _scan(monkeypatch, [_SEES, "openai/gpt-oss-20b"], pictures={_SEES: "red"})
        fake, _ = await _scan(monkeypatch, [_SEES, "openai/gpt-oss-20b"], outcomes={_SEES: 410},
                              pictures={_SEES: "red"})
        assert await _seen() == set() and fake.picture_bodies == []

    @pytest.mark.asyncio
    async def test_a_small_check_keeps_what_it_did_not_ask_about(self, monkeypatch):
        await _scan(monkeypatch, [_SEES, _BLIND], pictures={_SEES: "red", _BLIND: "red"})
        await _scan(monkeypatch, [], kind="small", pictures={_BLIND: 503}, in_use=[_BLIND])
        assert await _seen() == {_SEES}
        # a full check forgets a model that is no longer listed
        await _scan(monkeypatch, ["openai/gpt-oss-20b"])
        await _scan(monkeypatch, [_BLIND], pictures={_BLIND: 503})
        assert await _seen() == set()

    @pytest.mark.asyncio
    async def test_the_picture_sent_is_a_small_red_square(self, monkeypatch):
        import base64, io
        from PIL import Image
        url = picture_check._red_square()
        img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
        assert img.size == (64, 64) and img.convert("RGB").getpixel((5, 5)) == (220, 20, 20)
        assert len(url) < 1000

    @pytest.mark.asyncio
    async def test_the_model_list_learns_it(self, monkeypatch):
        await _scan(monkeypatch, [_SEES], pictures={_SEES: "red"})
        import core.db
        from llm.catalog import store

        async def _rows(db):
            return [SimpleNamespace(id=_SEES), SimpleNamespace(id=_BLIND)]

        monkeypatch.setattr(core.db, "AsyncSessionLocal", lambda: _FakeDB())
        monkeypatch.setattr(store, "list_rows", _rows)
        monkeypatch.setattr(catalog_cache, "row_to_entry", lambda r: {"id": r.id})
        await catalog_cache._reload_from_db()
        assert catalog_cache.get_entry(_SEES)["saw_picture"] is True
        assert catalog_cache.get_entry(_BLIND)["saw_picture"] is False
