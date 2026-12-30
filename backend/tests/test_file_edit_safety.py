"""Editing a file never destroys it, and never leaves a half-done change behind."""
import asyncio
import hashlib
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from models import File, FileVersion
from services import extract, processor
from services import file_service as fs

WORD = b"PK\x03\x04\x14\x00\x06\x00rest of a Word file \xff\xfe"


class _Savepoint:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self, f, fail_flush=False, fail_commit=False):
        self.f, self.added = f, []
        self.fail_flush, self.fail_commit = fail_flush, fail_commit

    async def get(self, model, key, **_):
        return self.f

    async def execute(self, *_):
        class R:
            scalar_one = staticmethod(lambda: 0)
        return R()

    def add(self, row):
        self.added.append(row)

    def begin_nested(self):
        return _Savepoint()

    async def flush(self):
        if self.fail_flush:
            raise RuntimeError("invalid byte sequence at secret_table")

    async def commit(self):
        if self.fail_commit:
            raise RuntimeError("connection lost")


@pytest.fixture
def made(tmp_path, monkeypatch):
    runs = []

    async def process(*args):
        runs.append(args)

    monkeypatch.setattr(fs, "process_file_async", process)

    def make(data: bytes, mime="text/plain"):
        path = tmp_path / "f"
        path.write_bytes(data)
        f = File(id=uuid.uuid4(), user_id=1, filename="f", mime_type=mime, storage_path=str(path))
        return f, path
    make.runs = runs
    return make


def _run(coro):
    async def go():
        out = await coro
        await asyncio.sleep(0)
        return out
    return asyncio.run(go())


@pytest.mark.parametrize("data", [WORD, b"%PDF-1.4 all plain letters", b"\x89PNG\r\n\x1a\n\xff"])
def test_word_pdf_and_picture_are_left_alone(made, data):
    f, path = made(data)
    for call in (
        fs.write_content(_DB(f), 1, f.id, "new"),
        fs.append_content(_DB(f), 1, f.id, "new"),
        fs.patch_content(_DB(f), 1, f.id, "rest", "new"),
    ):
        assert _run(call) == fs.NOT_TEXT
    assert path.read_bytes() == data
    assert made.runs == []


def test_text_edit_keeps_the_old_text_and_updates_size_and_hash(made):
    f, path = made(b"old")
    db = _DB(f)
    assert not _run(fs.write_content(db, 1, f.id, "caf\u00e9")).startswith("Error")
    data = "caf\u00e9".encode()
    assert path.read_bytes() == data
    assert (f.size_bytes, f.sha256_hash) == (len(data), hashlib.sha256(data).hexdigest())
    assert [r.content for r in db.added if isinstance(r, FileVersion)] == ["old"]
    assert len(made.runs) == 1


@pytest.mark.parametrize("fail", ["fail_flush", "fail_commit"])
def test_file_is_as_before_when_saving_fails(made, fail):
    f, path = made(b"old")
    out = _run(fs.write_content(_DB(f, **{fail: True}), 1, f.id, "new"))
    assert out == fs._FAILED
    assert path.read_bytes() == b"old"
    assert os.listdir(path.parent) == ["f"]
    assert made.runs == []


def test_restore_says_when_it_did_not_work(made):
    f, path = made(WORD)
    v = FileVersion(id=uuid.uuid4(), file_id=f.id, version=1, content="old")

    class DB(_DB):
        async def get(self, model, key, **_):
            return v if model is FileVersion else f

    with pytest.raises(ValueError):
        _run(fs.restore_version(DB(f), 1, f.id, v.id))
    assert path.read_bytes() == WORD


def test_patch_with_windows_line_ends_hits_the_right_place():
    text = "one\r\ntwo\r\nthree\r\nfour"
    assert fs._fuzzy_replace(text, "three\nfour", "X") == ("one\r\ntwo\r\nX", True)
    assert fs._fuzzy_replace(text, "two\nthree\n", "X") == ("one\r\nXfour", True)
    assert fs._fuzzy_replace(text, "\nthree", "X") == ("one\r\ntwoX\r\nfour", True)
    assert fs._fuzzy_replace(text, "", "X") == (text, False)


def test_only_the_start_of_a_long_text_is_read(made):
    f, _ = made(("\u00e9" * 1000).encode())
    assert asyncio.run(fs.readable_text(f, 10)) == ("\u00e9" * 10, True)
    f, _ = made(("a" + "\u20b1" * 1000).encode())  # cut in the middle of a character
    assert asyncio.run(fs.readable_text(f, 10)) == ("a" + "\u20b1" * 9, True)


def _program(monkeypatch, code):
    """Stand in for the program that reads Word, Excel and PDF files."""
    real, started = asyncio.create_subprocess_exec, []

    async def start(exe, *_args, **kw):
        started.append(await real(exe, "-c", code, **kw))
        return started[-1]

    monkeypatch.setattr(extract.asyncio, "create_subprocess_exec", start)
    monkeypatch.setattr(extract, "running", asyncio.Semaphore(2))
    return started


SLEEP = "import time; time.sleep(60)"


def test_a_real_word_file_is_read_by_its_own_program(tmp_path):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("glaze \u20b1 90")
    d.save(tmp_path / "a.docx")
    assert asyncio.run(fs._extract(str(tmp_path / "a.docx"), None, 1)) == "glaze \u20b1 90"


def test_a_file_that_takes_too_long_is_stopped(monkeypatch):
    started = _program(monkeypatch, SLEEP)
    monkeypatch.setattr(fs, "_READ_S", 0.2)
    with pytest.raises(fs.CannotRead, match="too long"):
        asyncio.run(fs._extract("x", None, 1))
    assert started[0].returncode is not None and extract.running._value == 2


def test_leaving_stops_the_program_before_the_place_is_free(monkeypatch):
    started = _program(monkeypatch, SLEEP)

    async def go():
        t = asyncio.create_task(fs._extract("x", None, 1))
        while not started:
            await asyncio.sleep(0.01)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    asyncio.run(go())
    assert started[0].returncode is not None and extract.running._value == 2


def test_one_person_can_not_take_both_places(monkeypatch):
    started = _program(monkeypatch, SLEEP)
    monkeypatch.setattr(fs, "_WAIT_S", 0.3)
    monkeypatch.setattr(fs, "_READ_S", 1)

    async def go():
        return await asyncio.gather(*[fs._extract("x", None, u) for u in (1, 1, 2)], return_exceptions=True)

    out = [str(e) for e in asyncio.run(go())]
    assert len(started) == 2
    assert "too long" in out[0] and "Other files" in out[1] and "too long" in out[2]


def _word_file(tmp_path, paragraphs):
    import zipfile
    docx = pytest.importorskip("docx")
    docx.Document().save(tmp_path / "small.docx")
    with zipfile.ZipFile(tmp_path / "small.docx") as old, \
            zipfile.ZipFile(tmp_path / "a.docx", "w", zipfile.ZIP_DEFLATED) as new:
        for part in old.infolist():
            data = old.read(part)
            if part.filename == "word/document.xml":
                data = data.replace(b"<w:body>", b"<w:body>" + b"<w:p><w:r><w:t>clay</w:t></w:r></w:p>" * paragraphs)
            new.writestr(part, data)
    return str(tmp_path / "a.docx")


def test_an_upload_is_read_by_its_own_program(tmp_path, monkeypatch):
    path = _word_file(tmp_path, 2)
    monkeypatch.setattr(processor, "extract_text", lambda *_: pytest.fail("read inside the worker"))
    monkeypatch.setattr(extract, "running", asyncio.Semaphore(2))
    assert asyncio.run(processor._upload_text(path, "")) == "clay\n\nclay"


@pytest.mark.parametrize("paragraphs", [100_000, 400_000])
def test_a_file_that_needs_too_much_memory_only_stops_its_reader(tmp_path, monkeypatch, paragraphs):
    path = _word_file(tmp_path, paragraphs)
    monkeypatch.setenv("EXTRACT_MAX_MB", "150")
    monkeypatch.setattr(extract, "running", asyncio.Semaphore(2))
    with pytest.raises(extract.CannotRead, match="too big"):
        asyncio.run(extract.run_extract(path, "", 50))
    assert asyncio.run(processor._upload_text(path, "")) == ""


def test_an_upload_that_takes_too_long_is_stopped(monkeypatch):
    started = _program(monkeypatch, SLEEP)
    monkeypatch.setattr(processor, "_READ_S", 0.2)
    assert asyncio.run(processor._upload_text("a.pdf", "application/pdf")) == ""
    assert started[0].returncode is not None and extract.running._value == 2
