"""Files and chats stay usable when the search model or the queue is down."""
import asyncio
import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.dialects import postgresql

import config
import llm.client as llm_client
import llm.embeddings as embeddings
from api.chat import background
from llm.retriever import main as retriever, queries
from models import FileChunk
from services import processor


def _answers(monkeypatch, *codes):
    """The search model answers with these codes, the last one for good."""
    asked = []

    class Client:
        async def post(self, url, **kw):
            code = codes[min(len(asked), len(codes) - 1)]
            asked.append(kw["json"]["input"][0])
            return httpx.Response(code, json={"data": [{"embedding": [0.5]}]}, request=httpx.Request("POST", url))

    async def no_wait(_):
        pass
    monkeypatch.setattr(llm_client, "client", Client())
    monkeypatch.setattr(embeddings.asyncio, "sleep", no_wait)
    return asked


def test_asked_too_fast_is_tried_again_and_gone_is_not(monkeypatch):
    asked = _answers(monkeypatch, 429, 200)
    assert asyncio.run(embeddings.embed("a")) == [0.5] and len(asked) == 2
    asked = _answers(monkeypatch, 410)
    assert asyncio.run(embeddings.embed("a")) is None and len(asked) == 1


def test_a_dead_service_is_asked_once_not_once_per_piece(monkeypatch):
    asked = _answers(monkeypatch, 410)
    assert asyncio.run(embeddings.embed_many(["a"] * 50)) == [None] * 50
    assert len(asked) == 1


def test_one_refused_piece_does_not_stop_the_others(monkeypatch):
    _answers(monkeypatch, 200, 200, 400, 200)
    got = asyncio.run(embeddings.embed_many(list("abcdefghi")))
    assert len(got) == 9 and got.count(None) == 1


def test_a_slow_search_model_gets_time_for_files_but_a_question_does_not_wait_longer(monkeypatch):
    monkeypatch.setattr(config, "EMBEDDING_AT_ONCE", 1)
    monkeypatch.setattr(config, "EMBEDDING_TIMEOUT", 60)
    waits, now, most = [], 0, 0

    async def post(*_, timeout, **__):
        nonlocal now, most
        now += 1
        most = max(most, now)
        waits.append(timeout)
        await asyncio.sleep(0)
        now -= 1
        return httpx.Response(200, json={"data": [{"embedding": [1.0]}]}, request=httpx.Request("POST", "http://x"))
    monkeypatch.setattr(llm_client, "client", SimpleNamespace(post=post))

    async def go():
        await embeddings.embed_many(list("abcdef"))
        await embeddings.embed("who?", input_type="query")
    asyncio.run(go())
    assert most == 1 and waits == [60] * 6 + [15]


class _DB:
    def __init__(self, row):
        self.row, self.added = row, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def get(self, *_, **__):
        return self.row

    async def execute(self, *_):
        pass

    async def commit(self):
        pass

    def add(self, row):
        self.added.append(row)


def test_with_queue_and_search_model_down_a_file_still_gets_ready(monkeypatch, tmp_path):
    import core.arq_pool as arq_pool

    class Queue:
        async def enqueue_job(self, *_):
            raise ConnectionError("no redis")
    _answers(monkeypatch, 410)
    row = SimpleNamespace(sha256_hash="h", upload_status="uploaded")
    db  = _DB(row)
    monkeypatch.setattr(arq_pool, "get_arq_pool", lambda: Queue())
    monkeypatch.setattr(processor, "AsyncSessionLocal", lambda: db)
    path = tmp_path / "k.txt"
    path.write_text("The kiln fires at 1240 degrees.")
    asyncio.run(processor.process_file_async(uuid.uuid4(), str(path), "text/plain"))
    chunks = [c for c in db.added if isinstance(c, FileChunk)]
    assert chunks and "1240" in chunks[0].content and chunks[0].embedding is None
    assert (row.upload_status, row.chunk_total, row.chunk_embedded, row.embed_fail_count) == ("ready", 1, 0, 1)


@pytest.mark.parametrize("asked, words", [
    ("How hot does the kiln get?", "hot:* | get:* | kiln:*"),
    ("glazes & 'kilns' | (x) !:*", "glaze:* | kiln:*"),
    ("the and ?", ""),
])
def test_a_question_becomes_a_search_for_any_of_its_words(asked, words):
    assert sorted(queries._any_word(asked).split(" | ")) == sorted(words.split(" | "))


def test_without_numbers_files_are_searched_by_words(monkeypatch):
    seen, fid = [], uuid.uuid4()

    class DB:
        async def execute(self, stmt):
            seen.append(str(stmt.compile(dialect=postgresql.dialect())))
            return SimpleNamespace(all=lambda: [("c1", fid, "The kiln fires at 1240.", 0.1)])
    got = asyncio.run(retriever.retrieve_from_files(DB(), None, [fid], query_text="How hot is the kiln?"))
    assert [(c["chunk_id"], c["source_id"], c["content"]) for c in got] == [("c1", fid, "The kiln fires at 1240.")]
    assert len(seen) == 1 and "to_tsquery" in seen[0] and "<=>" not in seen[0]


def test_a_chat_reply_is_kept_for_recall_without_numbers(monkeypatch):
    kept = []

    async def nothing(*_, **__):
        return None

    async def store(*args):
        kept.append(args)
    monkeypatch.setattr(background, "embed_text", nothing)
    monkeypatch.setattr(background.retriever, "store_exchange", store)
    asyncio.run(background._embed_exchange("m", "c", "hi", "hello"))
    assert kept == [("m", "c", "hi", "hello", None)]
