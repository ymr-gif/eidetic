"""llm/catalog/labels.py — what can be read from a model id."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from llm.catalog import labels


@pytest.mark.parametrize("model_id, label, maker", [
    ("qwen/qwen4-35b-a3b", "Qwen4 35B A3B", "Qwen"),
    ("z-ai/glm-5.3-flash", "GLM 5.3 Flash", "Z.ai"),
    ("openai/gpt-oss-20b", "GPT OSS 20B", "OpenAI"),
    ("google/gemma-3-12b-it", "Gemma 3 12B IT", "Google"),
    ("new-lab-ai/thing", "Thing", "New Lab"),
    ("thing", "Thing", "Unknown maker"),
])
def test_label_and_maker(model_id, label, maker):
    assert labels.derive_label(model_id) == label
    assert labels.maker(model_id) == maker


@pytest.mark.parametrize("model_id, chat", [
    ("qwen/qwen4-35b-a3b", True), ("poolside/laguna-xs-2.1", True), ("nvidia/nemotron-3.5-super-vl-120b-a12b", True),
    ("nvidia/nvclip", False), ("nvidia/riva-translate-4b-instruct-v2", False), ("fastino/gliner2-pii", False),
    ("nvidia/ai-synthetic-video-detector", False), ("nvidia/ising-calibration-1.5-31b", False),
    ("meta/llama-guard-4-12b", False), ("nvidia/nv-embedqa-e5-v5", False), ("openai/whisper-large-v3", False),
])
def test_only_chat_models_are_candidates(model_id, chat):
    assert labels.is_chat_candidate(model_id) is chat


@pytest.mark.parametrize("model_id, size, pictures, code", [
    ("nvidia/nemotron-3.5-super-vl-120b-a12b", 120, True, False),
    ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", 30, True, False),
    ("meta/llama-3.2-90b-vision-instruct", 90, True, False),
    ("poolside/laguna-xs-2.1", 0, False, True),
    ("nvidia/nemotron-3.5-bolt-e4b", 0, False, False),
])
def test_size_pictures_and_code(model_id, size, pictures, code):
    assert labels.size_b(model_id) == size
    assert labels.reads_pictures(model_id) is pictures
    assert labels.writes_code(model_id) is code
