"""Files the AI makes, odd file names, and what is left after a file is deleted."""
import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.chat.stream import _build_render_meta, _files_read
from api.files.router import upload_file
from llm import graph_memory
from llm.tools import file_ops, registry
from storage import storage_manager

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("name", ["../x.txt", "a/b.txt", "a\\b.txt", "", "  ", "..", "a\x00b", "a\nb.txt", "x" * 256, None])
def test_names_that_point_elsewhere_are_refused(name):
    assert storage_manager.bad_name(name)
    if name is None or name.strip():
        with pytest.raises(HTTPException) as e:
            asyncio.run(upload_file(
                file=SimpleNamespace(size=1, filename=name), db=None, current_user=None))
        assert e.value.status_code == 422


@pytest.mark.parametrize("name", ["Häuser Übersicht (2).pdf", "notes.txt", "año 2026.md", ".env"])
def test_ordinary_names_are_fine(name):
    assert not storage_manager.bad_name(name)


def test_the_stored_path_never_leaves_the_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_manager, "BASE_DIR", tmp_path)
    for name in ("../../etc/x.txt", "a/b.pdf", "é" * 300 + ".docx", "", None):
        p = storage_manager._place(name)
        assert p.parent == tmp_path and len(p.name.encode()) < 200
    assert storage_manager._place("a/b.pdf").suffix == ".pdf"


class _Nested:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


class _DB:
    def __init__(self, fail=False, broken=False):
        self.added, self.fail, self.broken, self.commits, self.rollbacks = [], fail, broken, 0, 0

    def begin_nested(self):
        if self.fail:
            raise RuntimeError("no")
        return _Nested()

    def add(self, row):
        self.added.append(row)

    async def flush(self):
        self.added[0].id = self.added[0].id or uuid.uuid4()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def execute(self, *_):
        if self.broken:
            raise RuntimeError("transaction is aborted")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage_manager, "BASE_DIR", tmp_path)

    async def process(*_):
        pass
    monkeypatch.setattr("services.processor.process_file_async", process)
    return tmp_path


def test_the_ai_can_make_a_file(store):
    db = _DB()
    said = asyncio.run(file_ops._create_file(db, 1, uuid.uuid4(), "glaze.txt", "Two parts ash."))
    assert "created" in said and db.commits == 1
    f = db.added[0]
    assert f.filename == "glaze.txt" and len(f.sha256_hash) == 64
    assert [p.read_text() for p in store.iterdir()] == ["Two parts ash."]


def test_a_file_that_could_not_be_made_leaves_nothing_behind(store):
    said = asyncio.run(file_ops._create_file(_DB(fail=True), 1, uuid.uuid4(), "glaze.txt", "x"))
    assert said == "Error: the file could not be created."
    assert not list(store.iterdir())
    assert asyncio.run(file_ops._create_file(_DB(), 1, uuid.uuid4(), "../glaze.txt", "x")).startswith("Error")


@pytest.mark.parametrize("broken, rollbacks", [(False, 0), (True, 1)])
def test_a_lost_tool_log_does_not_drop_the_message(broken, rollbacks):
    db  = _DB(fail=True, broken=broken)
    ctx = SimpleNamespace(db=db, user_id=1, conv_id=uuid.uuid4())
    assert asyncio.run(registry.run_tool("nothing", {}, ctx)) == "Unknown tool: nothing"
    assert db.rollbacks == rollbacks


def test_an_answer_remembers_which_files_it_came_from():
    a, b = uuid.uuid4(), uuid.uuid4()
    ctx = {"file_chunks": [{"source_id": a, "chunk_id": uuid.uuid4()}]}
    read = _files_read(ctx, {str(b).upper(), "not an id", ""})
    passed_on = _files_read({"inherited_files": {str(b)}}, set())
    assert passed_on == [str(b)]  # an answer given from an earlier answer
    assert read == sorted([str(a), str(b)])
    assert _build_render_meta(ctx, [], read)["files_read"] == read
    assert "files_read" not in _build_render_meta({}, [], [])


class _Graph:
    def __init__(self):
        self.ran, self.marks = [], []

    def session(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def run(self, query, **values):
        self.ran.append((query, values))

        async def single():
            return {"cnt": 1}

        async def data():
            return self.marks
        return SimpleNamespace(single=single, data=data)


@pytest.fixture
def graph(monkeypatch):
    g = _Graph()

    async def call(**_):
        return {"content": json.dumps({
            "entities": [{"name": n, "type": "CONCEPT"} for n in ("Brindle kiln", "Odalys", "Rex")],
            "relations": [{"from": "Odalys", "to": "Brindle kiln", "type": "OWNS"}]})}

    async def nothing(*_):
        pass
    monkeypatch.setattr(graph_memory, "get_driver", lambda: g)
    monkeypatch.setattr(graph_memory, "USE_REDIS", False)
    monkeypatch.setattr(graph_memory, "_cache_del_user", nothing)
    monkeypatch.setattr("llm.nim.call", call)
    return g


def _stored(g):
    batches = [v["batch"] for _, v in g.ran if "batch" in v]
    things  = {e["name"]: e["files"] for e in batches[0]}
    return things, [r["files"] for r in batches[1]] if len(batches) > 1 else []


@pytest.mark.parametrize("files, there, things, links", [
    (["f1"], ["f1"], {"Brindle kiln": None, "Odalys": ["f1"], "Rex": None}, [["f1"]]),
    (["f1"], [],     {"Brindle kiln": None, "Rex": None}, []),
    (["f1", "f2"], ["f2"], {"Brindle kiln": None, "Rex": None}, []),
    ([],     None,   {"Brindle kiln": None, "Odalys": None, "Rex": None}, [None]),
])
def test_facts_from_a_file_are_marked_and_the_persons_own_are_not(graph, monkeypatch, files, there, things, links):
    async def still(_):
        return there
    monkeypatch.setattr(graph_memory, "_still_there", still)
    asyncio.run(graph_memory.extract_and_store(
        1, "My dog Rex sleeps by the Brindle kiln. Who owns it?", "Odalys owns it.", files))
    assert _stored(graph) == (things, links)


def test_forgetting_a_file_only_touches_that_persons_graph(graph):
    assert asyncio.run(graph_memory.forget_file(7, "f1")) == 2
    assert all(v == {"uid": 7, "fid": "f1"} and "$uid" in q for q, v in graph.ran)


def test_an_answer_of_unknown_source_does_not_wipe_the_mark(graph):
    asyncio.run(graph_memory.extract_and_store(1, "Tell me about my kiln", "Odalys owns the Brindle kiln.", []))
    things = next(v["batch"] for _, v in graph.ran if "batch" in v)
    assert all(e["files"] is None and not e["said"] for e in things)
    merges = [q for q, _ in graph.ran if "ON MATCH" in q]
    assert len(merges) == 2
    assert "WHEN e.files IS NULL THEN n.files" in merges[0] and "WHEN r.files IS NULL THEN rel.files" in merges[1]


def test_what_could_not_be_forgotten_at_once_is_forgotten_later(graph, monkeypatch):
    graph.marks = [{"uid": 1, "fid": "gone"}, {"uid": 2, "fid": "kept"}]
    late = []

    async def still(_):
        return ["kept"]

    async def forget(uid, fid):
        late.append((uid, fid))
    monkeypatch.setattr(graph_memory, "_still_there", still)
    monkeypatch.setattr(graph_memory, "forget_file", forget)
    assert asyncio.run(graph_memory.forget_missing_files()) == 1
    assert late == [(1, "gone")]


def test_nothing_is_forgotten_when_the_database_cannot_answer(graph, monkeypatch):
    graph.marks = [{"uid": 1, "fid": "f1"}]

    async def down(_):
        raise ConnectionError
    monkeypatch.setattr(graph_memory, "_still_there", down)
    with pytest.raises(ConnectionError):
        asyncio.run(graph_memory.forget_missing_files())
    assert len(graph.ran) == 1  # only the question, no delete


def test_a_search_over_all_files_names_the_ones_it_found(monkeypatch):
    from llm.tools import search
    found = uuid.uuid4()

    class DB:
        info = {}

        async def execute(self, _):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [found, uuid.uuid4()]))

    async def embed(*_, **__):
        return None

    async def chunks(*_, **__):
        return [{"content": "x", "source_id": found}]
    monkeypatch.setattr(search, "embed", embed)
    monkeypatch.setattr(search, "retrieve_from_files", chunks)
    asyncio.run(search._search_across_files(DB(), uuid.uuid4(), "kiln", 1))
    assert DB.info["files_searched"] == {str(found)}
