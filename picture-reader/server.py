"""Eidetic's own picture reader, for when NVIDIA's picture models refuse.

POST /read with the picture's bytes gives back the words in it and one or two
sentences about what it shows. One picture at a time, a short queue, a hard time
limit. The models live in a child process: it is killed when a picture takes too
long and when nothing was asked for a while, which gives its memory back.
Nothing is written to disk and nothing about a picture is logged."""
import json
import logging
import multiprocessing
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import read

logger = logging.getLogger("picture-reader")

PORT = 8100
MAX_BYTES = 10 * 1024 * 1024
WAITING = 2             # pictures that may wait behind the one being read
TIME_LIMIT_S = 30.0     # from asking to answering, waiting included
IDLE_UNLOAD_S = 300.0
BODY_LIMIT_S = 10.0     # to send a picture, however slowly its bytes come
UPLOADS = 4             # pictures being received at once

_STATUS = {"unreadable": 400, "too_big": 413, "failed": 500}


class Reader:
    def __init__(self, target=read.serve, time_limit=TIME_LIMIT_S, idle=IDLE_UNLOAD_S,
                 waiting=WAITING, context="spawn"):
        self._target = target
        self._limit = time_limit
        self._idle = idle
        self._context = multiprocessing.get_context(context)
        self._slots = threading.BoundedSemaphore(waiting + 1)
        self._turn = threading.Lock()
        self._proc = None
        self._conn = None
        self._last_used = 0.0

    @contextmanager
    def slot(self):
        """A place in the queue, or False when the queue is full."""
        got = self._slots.acquire(blocking=False)
        try:
            yield got
        finally:
            if got:
                self._slots.release()

    @property
    def loaded(self) -> bool:
        return self._proc is not None

    def read(self, data: bytes) -> tuple[int, dict]:
        """Call inside a slot."""
        deadline = time.monotonic() + self._limit
        if not self._turn.acquire(timeout=self._limit):
            return 503, {"error": "busy"}
        try:
            return self._ask(data, deadline)
        finally:
            self._last_used = time.monotonic()
            self._turn.release()

    def _start(self):
        if self._proc is not None and self._proc.is_alive():
            return
        self._stop()
        here, there = self._context.Pipe()
        self._proc = self._context.Process(target=self._target, args=(there,), daemon=True)
        self._proc.start()
        there.close()
        self._conn = here

    def _stop(self):
        if self._proc is not None:
            self._proc.kill()
            self._proc.join(5)
            self._conn.close()
        self._proc = self._conn = None

    def _ask(self, data: bytes, deadline: float) -> tuple[int, dict]:
        found: dict = {}

        def gave_up(status: int, error: str):
            self._stop()
            # Words already read are worth keeping when only the description ran out of time.
            return (200, found) if found.get("text") else (status, {"error": error})

        try:
            self._start()
            self._conn.send_bytes(data)
            while True:
                if not self._conn.poll(max(0.0, deadline - time.monotonic())):
                    return gave_up(504, "slow")
                kind, value = self._conn.recv()
                if kind == "done":
                    return 200, found
                if kind == "error":
                    return _STATUS.get(value, 500), {"error": value}
                found[kind] = value
        except (EOFError, OSError):
            return gave_up(500, "failed")

    def unload_if_idle(self):
        if not self._turn.acquire(blocking=False):
            return
        try:
            if self._proc is not None and time.monotonic() - self._last_used >= self._idle:
                self._stop()
        finally:
            self._turn.release()


def make_handler(reader: Reader, body_limit=BODY_LIMIT_S):
    uploads = threading.BoundedSemaphore(UPLOADS)

    class Handler(BaseHTTPRequestHandler):
        timeout = 20  # a sender that stalls must not keep a thread

        def log_message(self, format, *args):
            pass

        def _reply(self, status: int, payload: dict):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/health":
                return self._reply(404, {"error": "not_found"})
            self._reply(200, {"ok": True, "loaded": reader.loaded})

        def _body(self, length: int, keep: bool = True) -> bytes | None:
            """The bytes, or None when they didn't all come in time."""
            deadline = time.monotonic() + body_limit
            parts, left = [], length
            try:
                while left > 0:
                    wait = deadline - time.monotonic()
                    if wait <= 0:
                        return None
                    self.connection.settimeout(wait)
                    chunk = self.rfile.read1(min(left, 65536))
                    if not chunk:
                        return None
                    left -= len(chunk)
                    if keep:
                        parts.append(chunk)
            except OSError:
                return None
            finally:
                self.connection.settimeout(self.timeout)
            return b"".join(parts)

        def do_POST(self):
            if self.path != "/read":
                return self._reply(404, {"error": "not_found"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._reply(411, {"error": "unreadable"})
            if length <= 0:
                return self._reply(400, {"error": "unreadable"})
            if length > MAX_BYTES:
                if length <= 4 * MAX_BYTES:
                    self._body(length, keep=False)
                return self._reply(413, {"error": "too_big"})
            if not uploads.acquire(blocking=False):
                return self._reply(503, {"error": "busy"})
            try:
                data = self._body(length)
            finally:
                uploads.release()
            if data is None:
                return self._reply(400, {"error": "unreadable"})
            with reader.slot() as got:
                if not got:
                    return self._reply(503, {"error": "busy"})
                started = time.monotonic()
                status, payload = reader.read(data)
            logger.info("read status=%d bytes=%d seconds=%.1f", status, length, time.monotonic() - started)
            self._reply(status, payload)

    return Handler


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    reader = Reader()

    def watch():
        while True:
            time.sleep(15)
            reader.unload_if_idle()

    threading.Thread(target=watch, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(reader)).serve_forever()


if __name__ == "__main__":
    main()
