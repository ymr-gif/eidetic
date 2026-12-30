"""picture-reader/: how it opens a picture, and its queue, time limit and unloading.
The models are not loaded here; a stand-in child answers in their place."""
import io
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

sys.path.append(str(Path(__file__).resolve().parents[2] / "picture-reader"))

import read    # noqa: E402
import server  # noqa: E402

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def pillow_limit(monkeypatch):  # load_picture sets it for the whole program
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)


def _png(size=(200, 100), mode="RGB", colour="white") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, "PNG")
    return out.getvalue()


# ── opening a picture ────────────────────────────────────────────────────────
def test_a_picture_is_scaled_down_and_see_through_parts_turn_white():
    assert read.load_picture(_png((5000, 1000))).size == (2000, 400)
    clear = read.load_picture(_png(mode="RGBA", colour=(0, 0, 0, 0)))
    assert clear.mode == "RGB" and clear.getpixel((0, 0)) == (255, 255, 255)


def test_a_picture_with_too_many_pixels_is_refused_before_it_is_opened(monkeypatch):
    monkeypatch.setattr(read, "MAX_PIXELS", 10_000)
    with pytest.raises(read.TooBig):
        read.load_picture(_png((200, 100)))


def test_a_broken_file_is_not_a_picture():
    with pytest.raises(Exception):
        read.load_picture(b"not a picture")


def test_a_thin_strip_gets_white_around_it():
    wide = read.roomy(Image.new("RGB", (2000, 2), "black"))
    assert wide.size == (2000, 500) and wide.getpixel((0, 0)) == (255, 255, 255)
    assert read.roomy(Image.new("RGB", (300, 200))).size == (300, 200)


def test_one_flat_colour_has_nothing_on_it():
    assert read.nothing_on_it(Image.new("RGB", (50, 50), "white"))
    drawn = Image.new("RGB", (50, 50), "white")
    drawn.paste("black", (10, 10, 20, 20))
    assert not read.nothing_on_it(drawn)


def test_words_come_out_in_reading_order_without_the_doubtful_ones():
    def box(x, y):
        return [[x, y], [x + 40, y], [x + 40, y + 20], [x, y + 20]]

    found = [(box(100, 52), "right", 0.9), (box(0, 50), "left", 0.9),
             (box(0, 0), "top", 0.9), (box(0, 100), "??", 0.2)]
    assert read.in_reading_order(found) == "top\nleft right"
    assert read.in_reading_order(None) == ""


def test_words_keep_their_place_across_the_picture():
    def box(x, y):
        return [[x, y], [x + 40, y], [x + 40, y + 20], [x, y + 20]]

    chart = [(box(700, 0), "260", 0.9), (box(100, 50), "40", 0.9),
             (box(100, 100), "Jan", 0.9), (box(700, 100), "Jun", 0.9)]
    top, middle, names = read.in_reading_order(chart, 800).split("\n")
    assert top.index("260") == names.index("Jun") > 40
    assert middle == "40" and names.startswith("Jan ")     # the empty left edge is dropped


def test_a_cut_off_description_ends_at_a_full_sentence():
    assert read.whole_sentences("A red sign. It says that the") == "A red sign."
    assert read.whole_sentences("a sign with no full stop") == "a sign with no full stop"


# ── the queue, the time limit, unloading ─────────────────────────────────────
def _answering(conn):
    """A child that does what the picture's bytes tell it."""
    while True:
        try:
            what = conn.recv_bytes()
        except (EOFError, OSError):
            return
        if what == b"broken":
            conn.send(("error", "unreadable"))
            continue
        if what == b"crash":
            return
        if what != b"silent":
            conn.send(("text", "SALE"))
        if what in (b"silent", b"slow description"):
            time.sleep(60)
        conn.send(("done", None))


@pytest.fixture
def reader():
    made = server.Reader(target=_answering, time_limit=0.5, idle=0, context="fork")
    yield made
    made._stop()


def test_what_the_child_said_comes_back(reader):
    assert reader.read(b"ok") == (200, {"text": "SALE"})
    assert reader.read(b"broken") == (400, {"error": "unreadable"})


def test_a_picture_that_takes_too_long_loses_the_child(reader):
    assert reader.read(b"silent") == (504, {"error": "slow"})
    assert not reader.loaded
    assert reader.read(b"ok")[0] == 200  # and the next one starts a new one


def test_words_already_read_are_kept_when_describing_runs_long(reader):
    assert reader.read(b"slow description") == (200, {"text": "SALE"})


def test_a_child_that_dies_is_a_failure(reader):
    assert reader.read(b"crash") == (500, {"error": "failed"})


def test_the_child_is_let_go_when_idle(reader):
    reader.read(b"ok")
    assert reader.loaded
    reader.unload_if_idle()
    assert not reader.loaded


def test_the_queue_is_short(reader):
    with reader.slot() as one, reader.slot() as two, reader.slot() as three, reader.slot() as four:
        assert (one, two, three, four) == (True, True, True, False)
    with reader.slot() as again:
        assert again


# ── over HTTP ────────────────────────────────────────────────────────────────
@pytest.fixture
def web(reader):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(reader, body_limit=0.5))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def ask(path="/read", data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", data=data)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    ask.port = srv.server_address[1]
    yield ask
    srv.shutdown()
    srv.server_close()


def test_the_answers_over_http(web, monkeypatch):
    assert web("/health") == (200, {"ok": True, "loaded": False})
    assert web(data=b"ok") == (200, {"text": "SALE"})
    monkeypatch.setattr(server, "MAX_BYTES", 4)
    assert web(data=b"too long for it") == (413, {"error": "too_big"})
    assert web("/elsewhere", data=b"ok")[0] == 404


def test_a_sender_that_trickles_is_dropped(web):
    import socket

    with socket.create_connection(("127.0.0.1", web.port), timeout=10) as s:
        s.sendall(b"POST /read HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\nabc")
        started = time.monotonic()
        answer = s.recv(200)
    assert b" 400 " in answer and time.monotonic() - started < 5
