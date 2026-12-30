"""Pages are fetched from the public internet only, never from the server's own network."""
import asyncio
import gzip
import ipaddress
import zlib

import httpx
import pytest

from llm.tools import fetch_url
from services import processor

INSIDE = [
    "127.0.0.1", "10.0.0.5", "172.18.0.4", "192.168.1.1", "169.254.169.254",
    "100.64.1.1", "0.0.0.0", "::1", "fd00::1", "fe80::1", "fec0::1",
    "::ffff:127.0.0.1", "::ffff:100.64.1.1",
]


class _Stream(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        yield self.data


def _resolves_to(monkeypatch, table):
    def fake(host, *a, **k):
        return [(2, 1, 6, "", (table.get(host, host), 0))]
    monkeypatch.setattr(fetch_url.socket, "getaddrinfo", fake)


def _serve(monkeypatch, pages):
    """Answer every request from `pages`; record what was asked for."""
    asked = []

    def handler(request):
        asked.append(request.url.host)
        page = pages[request.headers["host"]]
        if hasattr(page, "_content"):  # as a real server sends it: not read yet
            return httpx.Response(page.status_code, headers=page.headers, stream=_Stream(page.content))
        return page

    real = httpx.AsyncClient

    def client(**kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(**kw)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return asked


@pytest.mark.parametrize("ip", INSIDE)
def test_inside_addresses_are_not_public(ip):
    assert not fetch_url._is_public(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "2606:4700::1111"])
def test_internet_addresses_are_public(ip):
    assert fetch_url._is_public(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", INSIDE)
def test_adding_a_web_page_refuses_inside_addresses(monkeypatch, ip):
    _resolves_to(monkeypatch, {"looks-public.example": ip})
    asked = _serve(monkeypatch, {"looks-public.example": httpx.Response(200, html="<p>secret</p>")})
    text, _ = asyncio.run(processor.extract_url_text("http://looks-public.example/"))
    assert text == "" and asked == []


def test_adding_a_web_page_refuses_a_redirect_inside(monkeypatch):
    _resolves_to(monkeypatch, {"public.example": "8.8.8.8", "inside.example": "172.18.0.4"})
    asked = _serve(monkeypatch, {
        "public.example": httpx.Response(302, headers={"location": "http://inside.example/"}),
        "inside.example": httpx.Response(200, html="<p>secret</p>"),
    })
    text, _ = asyncio.run(processor.extract_url_text("http://public.example/"))
    assert text == "" and asked == ["8.8.8.8"]


def test_adding_a_public_web_page_still_works(monkeypatch):
    _resolves_to(monkeypatch, {"public.example": "8.8.8.8"})
    asked = _serve(monkeypatch, {
        "public.example": httpx.Response(200, html="<title>Hello</title><p>Caf\u00e9 menu</p>"),
    })
    text, title = asyncio.run(processor.extract_url_text("http://public.example/a"))
    assert title == "Hello" and "Caf\u00e9 menu" in text
    assert asked == ["8.8.8.8"]


@pytest.mark.parametrize("url", ["http://public.example:99999/", "ftp://public.example/", "http://public.example:5432/"])
def test_odd_addresses_are_refused(monkeypatch, url):
    _resolves_to(monkeypatch, {"public.example": "8.8.8.8"})
    asked = _serve(monkeypatch, {})
    assert asyncio.run(fetch_url.run_fetch_url(url)).startswith("Rejected")
    assert asked == []


@pytest.mark.parametrize("encoding,wbits", [("gzip", 31), ("deflate", 15)])
def test_a_packed_page_is_unpacked_only_up_to_the_limit(monkeypatch, encoding, wbits):
    _resolves_to(monkeypatch, {"big.example": "8.8.8.8"})
    z = zlib.compressobj(9, wbits=wbits)
    packed = z.compress(b"a" * 50_000_000) + z.flush()
    assert len(packed) < 100_000
    biggest = []
    real = zlib.decompressobj

    class Watched:
        def __init__(self, **kw):
            self.z = real(**kw)

        def decompress(self, data, limit):
            out = self.z.decompress(data, limit)
            biggest.append(len(out))
            return out

        eof = property(lambda self: self.z.eof)

    monkeypatch.setattr(fetch_url.zlib, "decompressobj", Watched)
    _serve(monkeypatch, {"big.example": httpx.Response(
        200, headers={"content-encoding": encoding, "content-type": "text/plain"}, stream=_Stream(packed))})
    _, _, body = asyncio.run(fetch_url.fetch_public("http://big.example/", max_bytes=1000))
    assert body == b"a" * 1000
    assert max(biggest) <= 1000


def test_a_page_packed_in_an_unknown_way_is_refused(monkeypatch):
    _resolves_to(monkeypatch, {"odd.example": "8.8.8.8"})
    for encoding in ("br", "gzip, gzip", "zstd"):
        _serve(monkeypatch, {"odd.example": httpx.Response(
            200, headers={"content-encoding": encoding}, stream=_Stream(b"x"))})
        assert asyncio.run(fetch_url.run_fetch_url("http://odd.example/")).startswith("Rejected")


def test_a_packed_page_is_still_read(monkeypatch):
    _resolves_to(monkeypatch, {"ok.example": "8.8.8.8"})
    _serve(monkeypatch, {"ok.example": httpx.Response(
        200, headers={"content-encoding": "gzip", "content-type": "text/html"},
        stream=_Stream(gzip.compress(b"<title>T</title><p>hello there</p>")))})
    assert "hello there" in asyncio.run(fetch_url.run_fetch_url("http://ok.example/"))
