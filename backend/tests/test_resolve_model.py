"""Model-id resolution (live model catalog).

Unit tier — no DB/Redis/NIM. `llm.catalog.cache` is exercised as a plain
in-process dict via its own `_reset_for_tests()` + `_replace_snapshot()`-style
mutation (through the module's private globals, mirroring how
tests/test_model_extras.py monkeypatches config dicts directly).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

import pytest
from fastapi import HTTPException

import config
from llm.catalog import cache as catalog_cache
from llm.catalog import role_state
from llm.service.chain import chosen_down_event
from api.chat.model_resolve import (
    _resolve_model, choose_model, resolve_effective_model, resolve_model_strict,
)

LLAMA = config.MODELS["llama"]
CODER = config.MODELS["coder"]
CATALOG_ID = "z-ai/glm-5.3-flash"


@pytest.fixture(autouse=True)
def _reset_catalog():
    catalog_cache._reset_for_tests()
    role_state._reset_for_tests()
    yield
    catalog_cache._reset_for_tests()
    role_state._reset_for_tests()


def _seed(model_id: str, *, enabled=True, status="live", fail_count=0, last_live_at=None):
    catalog_cache._replace_snapshot({
        **catalog_cache._snapshot,
        model_id: {
            "id": model_id, "label": model_id, "status": status, "enabled": enabled,
            "fail_count": fail_count, "price_in": None, "price_out": None,
            "context_window": None, "latency_ms": None, "supports_tools": None,
            "reasoning": None, "request_extras": None, "min_max_tokens": None,
            "last_live_at": last_live_at,
        },
    })


class TestResolveModel:
    def test_role_name_resolves_to_its_current_id(self):
        assert _resolve_model("llama") == LLAMA
        assert _resolve_model("coder") == CODER

    def test_literal_role_id_passes_through(self):
        assert _resolve_model(LLAMA) == LLAMA

    def test_none_and_empty_resolve_to_none(self):
        assert _resolve_model(None) is None
        assert _resolve_model("") is None

    def test_unknown_id_not_in_catalog_resolves_to_none(self):
        assert _resolve_model("nobody/made-this-up") is None

    def test_available_catalog_id_resolves(self):
        _seed(CATALOG_ID, enabled=True, status="live")
        assert _resolve_model(CATALOG_ID) == CATALOG_ID

    def test_disabled_catalog_id_resolves_to_none(self):
        _seed(CATALOG_ID, enabled=False, status="live")
        assert _resolve_model(CATALOG_ID) is None

    def test_delisted_catalog_id_resolves_to_none_even_if_enabled(self):
        _seed(CATALOG_ID, enabled=True, status="delisted")
        assert _resolve_model(CATALOG_ID) is None

    def test_not_found_catalog_id_resolves_to_none(self):
        _seed(CATALOG_ID, enabled=True, status="not_found")
        assert _resolve_model(CATALOG_ID) is None

    def test_a_model_that_failed_its_last_check_is_not_available(self):
        """The check asks twice before it calls a model failing (llm/catalog/scanner.py)."""
        _seed(CATALOG_ID, enabled=True, status="timeout", fail_count=1)
        assert _resolve_model(CATALOG_ID) is None

    def test_an_old_answer_is_not_available(self):
        _seed(CATALOG_ID, enabled=True, status="live", last_live_at="2026-09-19T00:00:00+00:00")
        assert _resolve_model(CATALOG_ID) is None

    def test_never_live_model_never_resolves_even_with_one_failed_probe(self):
        """A model that has NEVER answered a probe live must
        not resolve just because fail_count hasn't hit 2 yet — repro was
        nvidia/nemotron-3-ultra-550b-a55b, status=timeout, fail_count=1."""
        _seed(CATALOG_ID, enabled=True, status="timeout", fail_count=1, last_live_at=None)
        assert _resolve_model(CATALOG_ID) is None


class TestResolveModelAutoPromotion:
    """A role name follows its promoted model; a literal model id is not rerouted."""

    def _seed_override(self, role: str, model_id: str):
        role_state._replace_snapshot({role: {
            "role": role, "model_id": model_id, "pinned": False,
            "promoted_at": "2026-09-26T00:00:00+00:00", "reason": "auto",
            "base_model_id": config.MODELS[role],
        }})

    def test_flag_off_is_byte_identical_even_with_an_override_present(self, monkeypatch):
        monkeypatch.setattr(config, "MODEL_AUTO_PROMOTE_ENABLED", False, raising=False)
        self._seed_override("llama", CATALOG_ID)
        assert _resolve_model("llama") == LLAMA

    def test_flag_on_resolves_the_promoted_candidate(self, monkeypatch):
        monkeypatch.setattr(config, "MODEL_AUTO_PROMOTE_ENABLED", True, raising=False)
        self._seed_override("llama", CATALOG_ID)
        assert _resolve_model("llama") == CATALOG_ID

    def test_flag_on_no_override_still_resolves_the_base(self, monkeypatch):
        monkeypatch.setattr(config, "MODEL_AUTO_PROMOTE_ENABLED", True, raising=False)
        assert _resolve_model("llama") == LLAMA

    def test_literal_base_id_passthrough_unaffected_by_an_active_promotion(self, monkeypatch):
        monkeypatch.setattr(config, "MODEL_AUTO_PROMOTE_ENABLED", True, raising=False)
        self._seed_override("llama", CATALOG_ID)
        # An explicit pick of the literal base id still names THAT id, not
        # whatever llama is currently routed to.
        assert _resolve_model(LLAMA) == LLAMA


class TestResolveModelStrict:
    def test_valid_role_name_returns_id(self):
        assert resolve_model_strict("llama") == LLAMA

    def test_unavailable_id_raises_422_model_unavailable(self):
        with pytest.raises(HTTPException) as exc:
            resolve_model_strict("nobody/made-this-up")
        assert exc.value.status_code == 422
        assert exc.value.detail["error"] == "model_unavailable"
        assert exc.value.detail["model"] == "nobody/made-this-up"

    def test_none_raises(self):
        with pytest.raises(HTTPException):
            resolve_model_strict(None)


class TestResolveEffectiveModel:
    def test_no_override_no_lock(self):
        model, down = resolve_effective_model(None, None)
        assert model is None
        assert down is None

    def test_override_wins_over_lock(self):
        model, down = resolve_effective_model("coder", "llama")
        assert model == CODER
        assert down is None

    def test_available_lock_resolves(self):
        model, down = resolve_effective_model(None, "llama")
        assert model == LLAMA
        assert down is None

    def test_unavailable_lock_falls_back_to_none_and_flags(self):
        model, down = resolve_effective_model(None, "some/disabled-catalog-model")
        assert model is None
        assert down == "some/disabled-catalog-model"

    def test_unavailable_lock_with_override_present_is_not_flagged(self):
        # The override takes priority; the (stale) lock being unavailable
        # doesn't matter this turn and shouldn't be reported as a problem.
        model, down = resolve_effective_model("llama", "some/disabled-catalog-model")
        assert model == LLAMA
        assert down is None

    def test_empty_lock_string_is_not_flagged(self):
        model, down = resolve_effective_model(None, "")
        assert model is None
        assert down is None

    def test_lock_becomes_unavailable_after_admin_disables_it(self):
        _seed(CATALOG_ID, enabled=True, status="live")
        model, down = resolve_effective_model(None, CATALOG_ID)
        assert model == CATALOG_ID
        assert down is None

        _seed(CATALOG_ID, enabled=False, status="live")
        model, down = resolve_effective_model(None, CATALOG_ID)
        assert model is None
        assert down == CATALOG_ID

    def test_a_pick_that_is_down_leaves_the_chats_own_model_in_charge(self):
        assert resolve_effective_model("some/gone", "llama") == (LLAMA, "some/gone")

    def test_a_role_model_that_stopped_answering_is_not_used(self):
        _seed(LLAMA, enabled=True, status="gone")
        assert resolve_effective_model(None, LLAMA) == (None, LLAMA)
        assert resolve_effective_model("llama", None) == (None, "llama")


class TestChooseModel:
    """What a chat may keep as its model."""

    def test_an_offline_model_may_be_kept(self):
        _seed(CATALOG_ID, enabled=True, status="timeout")
        assert choose_model(CATALOG_ID) == CATALOG_ID
        assert choose_model("llama") == LLAMA

    @pytest.mark.parametrize("known", [{"enabled": False}, {"status": "delisted"}, None])
    def test_a_hidden_removed_or_unknown_model_may_not(self, known):
        if known:
            _seed(CATALOG_ID, **known)
        with pytest.raises(HTTPException) as exc:
            choose_model(CATALOG_ID)
        assert exc.value.status_code == 422
        assert exc.value.detail == {"error": "model_unavailable", "model": CATALOG_ID}


class TestChosenDownEvent:
    def test_an_offline_choice_is_kept(self):
        _seed(CATALOG_ID, enabled=True, status="timeout")
        event = chosen_down_event(CATALOG_ID)
        assert (event["stage"], event["level"], event["code"], event["model"]) == ("model", "error", "chosen_model_down", CATALOG_ID)
        assert "isn't answering right now" in event["detail"] and "Your choice is kept" in event["detail"]

    def test_a_hidden_one_is_no_longer_offered(self):
        _seed(CATALOG_ID, enabled=False, status="live")
        assert "no longer offered" in chosen_down_event(CATALOG_ID)["detail"]

    def test_a_role_name_is_told_as_its_model(self):
        assert chosen_down_event("llama")["model"] == LLAMA
