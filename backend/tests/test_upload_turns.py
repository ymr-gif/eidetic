"""One person's uploads never hold every place of the background worker."""
import asyncio
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("NVIDIA_API_KEY", "test-key")
os.environ.setdefault("DATABASE_URL",   "postgresql+asyncpg://u:p@localhost/db")
os.environ.setdefault("REDIS_URL",      "redis://localhost:6379/0")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from arq.worker import Retry

from models import File
from services import arq_worker as w

PDF, TXT = ("a.pdf", "application/pdf"), ("a.txt", "text/plain")
PNG = ("a.png", "image/png")


class _Queue:
    def __init__(self):
        self.back = []

    async def enqueue_job(self, *args, _defer_by):
        self.back.append((*args, _defer_by))


@pytest.fixture
def worker(monkeypatch):
    """`start(user, file)` runs a job; `gate` lets every reading file finish."""
    class W:
        files, reading, queue, work = {}, [], _Queue(), None

        async def start(self, user, file, attempt=1):
            f = File(id=uuid.uuid4(), user_id=user, storage_path=file[0], upload_status="processing")
            self.files[f.id] = f
            task = asyncio.create_task(w.process_file_job(
                {"redis": self.queue, "job_try": attempt}, str(f.id), *file))
            for _ in range(5):
                await asyncio.sleep(0)
            return f, task
    me = W()

    class DB:
        async def __aenter__(self): return self
        async def __aexit__(self, *_): return False
        async def scalar(self, q):
            f = me.files.get(next(iter(q.compile().params.values())))
            return f and f.user_id
        async def get(self, _, key): return me.files.get(key)
        async def commit(self): pass

    async def process(db, fid, *_):
        me.reading.append(me.files[fid].user_id)
        await me.work()

    monkeypatch.setattr(w, "AsyncSessionLocal", DB)
    monkeypatch.setattr(w, "_process", process)
    monkeypatch.setattr(w, "_files_now", w.Counter())
    monkeypatch.setattr(w, "_documents_now", set())
    monkeypatch.setattr(w, "_pictures_now", set())
    monkeypatch.setattr(w.config, "PICTURE_READER_URL", "http://reader")
    monkeypatch.setattr(w.extract, "running", asyncio.Semaphore(2))
    return me


def test_a_second_document_goes_back_and_someone_else_is_read(worker):
    async def go():
        gate = asyncio.Event()
        worker.work = gate.wait
        for _ in range(10):
            await worker.start(1, PDF)
        _, other = await worker.start(2, PDF)
        assert worker.reading == [1, 2] and len(worker.queue.back) == 9
        gate.set()
        await other
        await asyncio.sleep(0)
        await worker.start(1, PDF)  # the turn is free again
        assert worker.reading == [1, 2, 1]
    asyncio.run(go())
    assert not w._documents_now and not w._files_now


def test_pictures_wait_their_turn_without_holding_a_place_in_the_queue(worker):
    async def go():
        gate = asyncio.Event()
        worker.work = gate.wait
        _, first = await worker.start(1, PNG)
        await worker.start(1, PNG)
        await worker.start(2, PNG)     # the reader is one for everybody
        _, other = await worker.start(2, TXT)
        assert worker.reading == [1, 2] and len(worker.queue.back) == 2
        gate.set()
        await asyncio.gather(first, other)
        _, again = await worker.start(2, PNG)
        await again
        assert worker.reading == [1, 2, 2]
    asyncio.run(go())
    assert not w._pictures_now and not w._files_now


def test_plain_files_are_limited_per_person_too(worker):
    async def go():
        gate = asyncio.Event()
        worker.work = gate.wait
        tasks = [(await worker.start(1, TXT))[1] for _ in range(6)]
        assert len(worker.reading) == 3 and len(worker.queue.back) == 3
        gate.set()
        await asyncio.gather(*tasks)
    asyncio.run(go())
    assert not w._files_now


def test_a_file_that_never_finishes_ends_as_an_error(worker, monkeypatch):
    monkeypatch.setattr(w, "_FILE_S", 0.01)

    async def go():
        worker.work = lambda: asyncio.sleep(30)
        f, task = await worker.start(1, PDF)
        await task
        return f
    assert asyncio.run(go()).upload_status == "error"
    assert not w._documents_now and not w._files_now


def test_a_failure_is_tried_again_and_gives_the_turn_back(worker):
    async def fail():
        raise RuntimeError("no database")

    async def go():
        worker.work = fail
        f, task = await worker.start(1, PDF)
        with pytest.raises(Retry):
            await task
        assert f.upload_status == "processing" and not w._documents_now
        f, task = await worker.start(1, PDF, attempt=4)
        await task
        assert f.upload_status == "error"
    asyncio.run(go())


def test_waiting_neither_uses_up_tries_nor_gives_new_ones(worker):
    async def go():
        w._files_now[1] = 3
        await worker.start(1, TXT, attempt=3)
        *args, failed, waited, delay = worker.queue.back.pop()
        assert (failed, waited, delay) == (2, 1, 3)
        await w.process_file_job({"redis": worker.queue, "job_try": 1}, *args[1:], failed, 50)
        assert worker.queue.back.pop()[-3:] == (2, 51, 30)

        async def fail():
            raise RuntimeError("no database")
        w._files_now.clear()
        worker.work = fail
        fid = uuid.UUID(args[1])
        await w.process_file_job({"redis": worker.queue, "job_try": 2}, *args[1:], failed, waited)
        assert worker.files[fid].upload_status == "error"
    asyncio.run(go())


def test_a_deleted_file_is_left_alone(worker):
    asyncio.run(w.process_file_job({"redis": worker.queue}, str(uuid.uuid4()), *PDF))
    assert not worker.reading and not worker.queue.back
