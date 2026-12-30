"""Questions with ordinary punctuation must reach the memory graph, not break its search."""
import asyncio
import inspect

import pytest

from api import graph as graph_api
from llm import graph_memory

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text, words", [
    ("What is the AI/ML plan?", "what the plan"),
    ("Fernglow (glaze): who?", "fernglow glaze who"),
    ("cats AND dogs NOT birds", "cats and dogs not birds"),
    ("name:[a TO z] ~2 \"open quote", "name open quote"),
    ("Señor Núñez, kiln-room", "señor núñez kiln room"),
    ("?? !! ()", ""),
])
def test_only_plain_words_reach_the_search(text, words):
    assert graph_memory.search_words(text) == words


def test_a_very_long_text_is_cut():
    assert len(graph_memory.search_words(" ".join(f"word{i}" for i in range(5000))).split()) == 100


class _Driver:
    def __init__(self):
        self.asked = []

    def session(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def run(self, query, **params):
        self.asked.append((query, params))
        return self

    async def data(self):
        return []


@pytest.mark.parametrize("ask", [graph_memory.query_context, graph_memory.query_by_keywords])
def test_both_lookups_send_plain_words(monkeypatch, ask):
    driver = _Driver()
    monkeypatch.setattr(graph_memory, "get_driver", lambda: driver)
    monkeypatch.setattr(graph_memory, "USE_REDIS", False)
    asyncio.run(ask(1, "Fernglow glaze (cone 6)?"))
    assert driver.asked[0][1]["ft"] == "fernglow glaze cone"


def test_the_graph_view_uses_a_function_neo4j_has():
    assert "ORDER BY rand()" in inspect.getsource(graph_api.graph_sample)
