"""The router looks at whole words, not at letters inside other words."""
import pytest

from llm.router import classify, classify_intent, classify_query


@pytest.mark.parametrize("msg,want", [
    ("Name a classic novel", "llama"), ("Which city is the capital of Peru?", "llama"),
    ("This is important to me", "llama"), ("I stayed home because of rain", "llama"),
    ("My barcode won't scan", "llama"),
    ("Two bugs in my classes", "coder"), ("Help me with debugging", "coder"), ("Is JavaScript slow?", "coder"),
    ("Write an SQL query", "coder"), ("Explained in detail", "reasoning"), ("In-depth please", "reasoning"),
])
def test_model_choice(msg, want):
    assert classify(msg) == want


@pytest.mark.parametrize("msg,want", [
    ("My address is new", ""), ("The brunch was nice", ""), ("Write an email to Ana", "task"),
    ("Add a goal", "task"), ("Give me some ideas", "exploration"),
])
def test_what_the_person_wants(msg, want):
    assert classify_intent(msg) == want


@pytest.mark.parametrize("msg,want", [
    ("Is this thing on?", "factual"), ("hi there", "broad"), ("What is the relationship of A and B", "relational"),
    ("What did we do recently", "temporal"), ("I like whenever songs", "factual"),
])
def test_question_kind(msg, want):
    assert classify_query(msg) == want
