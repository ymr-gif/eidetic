import ipaddress
import logging
import socket
import ssl
import zlib
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger("tools.fetch_url")

_MAX_BYTES   = 1_000_000  # hard byte cap before HTML parsing
_MAX_HOPS    = 5
_ALLOWED_PORTS = {80, 443, None}  # None = scheme default
_ALLOWED_CT  = frozenset({"text/html", "text/plain", "application/xhtml+xml"})


class BlockedURL(Exception):
    """The address is not a public web page, so it must not be fetched."""


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for addresses on the public internet.

    `is_global`, unlike `is_private`, also refuses 100.64.0.0/10. The extra flags cover ranges
    Python still calls global (multicast, reserved, site-local IPv6).
    """
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not (
        ip.is_multicast or ip.is_reserved or ip.is_unspecified
        or getattr(ip, "is_site_local", False)
    )


def _resolve_and_validate(hostname: str) -> tuple[str | None, str | None]:
    """Resolve hostname, reject any non-public IP. Returns (error, first_ip)."""
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        return f"Rejected: could not resolve '{hostname}': {e}", None
    for info in infos:
        raw = info[4][0]
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if not _is_public(ip):
            return f"Rejected: '{hostname}' resolves to non-public address {raw}", None
    if not infos:
        return f"Rejected: no addresses resolved for '{hostname}'", None
    return None, infos[0][4][0]


def _validate_url(url: str) -> tuple[str | None, str | None]:
    """Validate scheme, port, and hostname IP. Returns (error, validated_ip)."""
    try:
        parsed = urlparse(url)
        parsed.port
    except ValueError as e:
        return f"Rejected: invalid address: {e}", None
    if parsed.scheme not in {"http", "https"}:
        return f"Rejected: scheme '{parsed.scheme}' not allowed (only http/https)", None
    if not parsed.hostname:
        return "Rejected: missing hostname", None
    if parsed.port not in _ALLOWED_PORTS:
        return f"Rejected: port {parsed.port} not allowed (only 80 or 443)", None
    return _resolve_and_validate(parsed.hostname)


async def _read_capped(resp: httpx.Response, max_bytes: int) -> bytes:
    """The unpacked body, never more than max_bytes.

    httpx unpacks a whole piece before handing it over, so the limit is on the unpacking."""
    encoding = resp.headers.get("content-encoding", "").strip().lower()
    if encoding in ("", "identity"):
        unpack = None
    elif encoding in ("gzip", "x-gzip", "deflate"):
        unpack = zlib.decompressobj(wbits=47)  # reads both the gzip and the zlib header
    else:
        raise BlockedURL(f"Rejected: page is packed in a way that is not supported ({encoding[:40]})")

    body, taken = bytearray(), 0
    async for chunk in resp.aiter_raw():
        taken += len(chunk)
        room   = max_bytes - len(body)
        body  += unpack.decompress(chunk, room) if unpack else chunk[:room]
        if len(body) >= max_bytes or taken >= max_bytes or (unpack and unpack.eof):
            break
    return bytes(body)


async def _pinned_fetch(
    url: str, hostname: str, ip: str, max_bytes: int = _MAX_BYTES,
) -> tuple[httpx.Response, bytes]:
    """
    Connect directly to pre-resolved IP to close DNS rebinding TOCTOU gap.
    - sni_hostname extension passes original hostname to SSL so cert verification
      and SNI use the domain name, not the IP literal.
    - Body is streamed and capped at max_bytes (byte-level) to prevent memory
      exhaustion; Content-Length is checked before reading when present.
    """
    parsed = urlparse(url)
    scheme = parsed.scheme
    port   = parsed.port or (443 if scheme == "https" else 80)
    ip_host = f"[{ip}]" if ":" in ip else ip
    path   = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    target = f"{scheme}://{ip_host}:{port}{path}"

    ssl_ctx = ssl.create_default_context() if scheme == "https" else None

    async with httpx.AsyncClient(
        verify=ssl_ctx if ssl_ctx is not None else True,
        follow_redirects=False,
        timeout=httpx.Timeout(15.0),
    ) as client:
        req = client.build_request(
            "GET", target,
            headers={"Host": hostname, "User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"},
        )
        # Pin SSL SNI + cert verification to original hostname, not the IP literal
        if scheme == "https":
            req.extensions["sni_hostname"] = hostname.encode("ascii")

        resp = await client.send(req, stream=True)
        try:
            # Redirects: return with empty body; caller re-validates the new URL
            if resp.is_redirect:
                return resp, b""

            # Reject oversized responses before reading
            cl = resp.headers.get("content-length")
            if cl:
                try:
                    if int(cl) > max_bytes:
                        return resp, b""
                except (ValueError, TypeError):
                    pass

            return resp, await _read_capped(resp, max_bytes)
        finally:
            await resp.aclose()


async def fetch_public(url: str, max_bytes: int = _MAX_BYTES) -> tuple[str, httpx.Response, bytes]:
    """Fetch a page from the public internet only. Returns (final_url, response, body).

    Every hop, redirects included, is resolved, checked and then pinned to the
    checked address. Raises BlockedURL when any hop is not public, and
    httpx.HTTPStatusError on an error status.
    """
    current_url = url
    for hop in range(_MAX_HOPS):
        err, ip = _validate_url(current_url)
        if err:
            logger.warning("[fetch_url] blocked url=%s reason=%s", current_url, err)
            raise BlockedURL(err if hop == 0 else f"Rejected redirect: {err}")
        resp, body = await _pinned_fetch(current_url, urlparse(current_url).hostname, ip, max_bytes)
        if not resp.is_redirect:
            resp.raise_for_status()
            return current_url, resp, body
        current_url = urljoin(current_url, resp.headers.get("location", ""))
    raise BlockedURL("Rejected: too many redirects")


async def run_fetch_url(url: str) -> str:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return "Error: beautifulsoup4 not installed"

    try:
        current_url, resp, body = await fetch_public(url)

        if not body:
            return f"Could not extract content from {url} (empty or oversized response)"

        ct = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if ct and ct not in _ALLOWED_CT:
            return f"Rejected: content type '{ct}' not supported (expected HTML or plain text)"

        soup = BeautifulSoup(body, "lxml")
        title_tag  = soup.find("title")
        title_text = title_tag.get_text(strip=True) if title_tag else ""
        for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
            tag.decompose()
        text = soup.get_text(separator="\n", strip=True)

        if not text.strip():
            return f"Could not extract text content from {current_url}"

        header = (
            f"Title: {title_text}\nURL: {current_url}\n\n"
            if title_text and title_text != current_url
            else f"URL: {current_url}\n\n"
        )
        return header + text[:8000]

    except BlockedURL as e:
        return str(e)
    except httpx.HTTPStatusError as e:
        return f"HTTP error fetching {url}: {e.response.status_code}"
    except Exception as e:
        logger.warning("[fetch_url] fetch failed url=%s err=%s", url, e)
        return f"Error fetching {url}: {e}"
