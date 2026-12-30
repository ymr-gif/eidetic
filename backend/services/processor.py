import asyncio
import base64
import logging
import re
import uuid
import zipfile
from pathlib import Path

from sqlalchemy import delete

from core.db import AsyncSessionLocal
from llm.embeddings import embed_many
from models import File, FileChunk
from observability.file_metrics import record_chunks
from services import extract

import config

logger = logging.getLogger("processor")

CHUNK_SIZE    = 1600
CHUNK_OVERLAP = 200
_PROGRESS_TTL = 300   # Redis key TTL in seconds
_EMBED_S      = 400   # for one file; pieces left over get their numbers later
_PICTURE_BYTES = 10 * (1 << 20)   # the local reader takes no more
_reading_here = asyncio.Semaphore(1)  # files read in this program, when the queue is down
_PDF_OCR_MAX_PAGES = 20  # scanned-PDF OCR page cap

# .docx and .xlsx are zip files. Reading one takes many times its unpacked size
# in memory, so the size is checked before anything is opened.
_OFFICE_MAX_XML_BYTES   = 40 * 1024 * 1024
_OFFICE_MAX_TOTAL_BYTES = 200 * 1024 * 1024
_OFFICE_MAX_PARTS       = 10_000
# How a picture or video inside such a file starts. Everything else counts as XML:
# the reader goes by the file's own list of parts, not by their names.
_MEDIA_STARTS = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\x00", b"MM\x00*",
                 b"RIFF", b"\x01\x00\x00\x00", b"\xd7\xcd\xc6\x9a")

# One long text can be used by thousands of cells, so a small sheet can still
# become a huge text. Reading stops at these limits.
_OFFICE_MAX_CHARS = 5_000_000
_OFFICE_MAX_CELLS = 20_000_000
_CUT_NOTE         = "[This file is very long. The rest of it was not read.]"


def _office_file_too_big(path: Path) -> bool:
    xml = total = 0
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return False  # not a zip: the reader itself reports what is wrong
    except Exception as e:
        logger.warning("[processor] could not check path=%s err=%s", path, e)
        return True
    try:
        with z:
            parts = z.infolist()
            total = sum(p.file_size for p in parts)
            if len(parts) <= _OFFICE_MAX_PARTS and total <= _OFFICE_MAX_TOTAL_BYTES:
                if total <= _OFFICE_MAX_XML_BYTES:
                    return False
                for p in parts:
                    with z.open(p) as fh:
                        if not fh.read(8).startswith(_MEDIA_STARTS):
                            xml += p.file_size
                if xml <= _OFFICE_MAX_XML_BYTES:
                    return False
    except Exception as e:  # a broken part, packed in a way we can't read, a password
        logger.warning("[processor] could not check path=%s err=%s", path, e)
        return True
    logger.warning("[processor] refused, unpacked size too big path=%s xml=%d total=%d", path, xml, total)
    return True


class _Budget:
    """Counts what was read of one Word, Excel or PDF file."""

    def __init__(self):
        self.chars, self.cells = _OFFICE_MAX_CHARS, _OFFICE_MAX_CELLS

    def take(self, texts: list[str]) -> bool:
        """True when these texts still fit."""
        self.chars -= sum(len(t) + 3 for t in texts)
        self.cells -= len(texts) + 1  # an empty row costs time too
        return self.chars >= 0 and self.cells >= 0


_WORD_TYPES  = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/msword")
_EXCEL_TYPES = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/vnd.ms-excel")
_READ_S      = 60   # the longest an upload is read; pictures of pages take longer
_READ_OCR_S  = 240


def is_document(storage_path: str, mime_type: str) -> bool:
    return ((mime_type or "").lower() in ("application/pdf", *_WORD_TYPES, *_EXCEL_TYPES)
            or Path(storage_path).suffix.lower() in (".pdf", ".docx", ".doc", ".xlsx", ".xls"))


async def _upload_text(storage_path: str, mime_type: str) -> str:
    """Text of a new upload. Word, Excel and PDF files are read by a program of its own,
    pictures by the local reader."""
    if (mime_type or "").lower().startswith("image/") and config.PICTURE_READER_URL:
        return await _read_picture(Path(storage_path))
    if (mime_type or "").lower().startswith("image/") or not is_document(storage_path, mime_type):
        return await asyncio.to_thread(extract_text, storage_path, mime_type)
    async with extract.running:
        try:
            return await extract.run_extract(
                storage_path, mime_type, _READ_OCR_S if config.IMAGE_OCR_ENABLED else _READ_S)
        except extract.CannotRead as e:
            logger.warning("[processor] upload not read path=%s: %s", storage_path, e)
            return ""


async def _read_picture(path: Path) -> str:
    try:
        if path.stat().st_size > _PICTURE_BYTES:
            return ""
        data = await asyncio.to_thread(path.read_bytes)
    except OSError as e:
        logger.warning("[processor] picture read failed path=%s err=%s", path, e)
        return ""
    from llm import pictures
    return await pictures.read_file(data)


def extract_text(storage_path: str, mime_type: str) -> str:
    path = Path(storage_path)
    mt   = (mime_type or "").lower()

    if mt.startswith("image/"):
        if config.IMAGE_OCR_ENABLED:
            return _extract_image(path)
        return ""

    if mt == "application/pdf" or path.suffix.lower() == ".pdf":
        return _extract_pdf(path)

    if mt in _WORD_TYPES or path.suffix.lower() in (".docx", ".doc"):
        return "" if _office_file_too_big(path) else _extract_docx(path)

    if mt in _EXCEL_TYPES or path.suffix.lower() in (".xlsx", ".xls"):
        return "" if _office_file_too_big(path) else _extract_excel(path)

    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.warning("[processor] text read failed path=%s err=%s", path, e)
        return ""


def _extract_pdf(path: Path) -> str:
    text = ""
    try:
        from pypdf import PdfReader
        budget, pages = _Budget(), []
        for page in PdfReader(str(path)).pages:
            pages.append(page.extract_text() or "")
            if not budget.take(pages[-1:]):
                pages[-1] = _CUT_NOTE
                break
        text = "\n".join(pages)
    except ImportError:
        logger.warning("[processor] pypdf not installed")
    except MemoryError:
        raise  # services/extract.py says the file is too big
    except Exception as e:
        logger.warning("[processor] pdf failed path=%s err=%s", path, e)

    if text.strip() or not config.IMAGE_OCR_ENABLED:
        return text

    # pypdf returned blank and OCR gate is on → scanned-PDF fallback
    try:
        import pypdfium2 as pdfium
        import io
    except ImportError:
        logger.warning("[processor] pypdfium2 not installed, cannot OCR scanned PDF")
        return ""

    try:
        pdf = pdfium.PdfDocument(str(path))
        page_texts = []
        n_pages = min(len(pdf), _PDF_OCR_MAX_PAGES)
        for i in range(n_pages):
            page = pdf[i]
            bitmap = page.render_to_bitmap()
            pil_image = bitmap.to_pil()
            buf = io.BytesIO()
            pil_image.save(buf, format="PNG")
            ocr_text = extract_image_from_bytes(buf.getvalue())
            if ocr_text.strip():
                page_texts.append(ocr_text)
        return "\n\n".join(page_texts)
    except MemoryError:
        raise  # services/extract.py says the file is too big
    except Exception as e:
        logger.warning("[processor] pdf ocr fallback failed path=%s err=%s", path, e)
        return ""


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document
        from docx.table import _Cell
        doc    = Document(str(path))
        parts  = []
        budget = _Budget()

        for p in doc.paragraphs:
            text = p.text
            if text.strip():
                if not budget.take([text]):
                    return "\n\n".join([*parts, _CUT_NOTE])
                parts.append(text)

        for table in doc.tables:
            rows, above = [], {}
            for i, tr in enumerate(table._tbl.tr_lst):
                # The cells as written. `row.cells` repeats a wide cell once per
                # column it says it covers, and a file can say a billion.
                cells, col = [], 0
                for tc in tr.tc_lst:
                    joined = tc.vMerge == "continue" and col in above
                    text   = above[col] if joined else _Cell(tc, table).text.replace("\n", " ").strip()
                    above[col] = text
                    cells.append(text)
                    col += tc.grid_span
                if not budget.take(cells):
                    return "\n\n".join([*parts, "\n".join(rows), _CUT_NOTE])
                if cells:
                    rows.append(" | ".join(cells))
                    if i == 0:
                        rows.append(" | ".join(["---"] * len(cells)))
            if rows:
                parts.append("\n".join(rows))

        return "\n\n".join(parts)
    except ImportError:
        logger.warning("[processor] python-docx not installed")
        return ""
    except MemoryError:
        raise  # services/extract.py says the file is too big
    except Exception as e:
        logger.warning("[processor] docx failed path=%s err=%s", path, e)
        return ""


def _extract_excel(path: Path) -> str:
    try:
        import openpyxl
        wb    = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        parts  = []
        budget = _Budget()
        for sheet in wb.worksheets:
            rows = []
            for i, row in enumerate(sheet.iter_rows(values_only=True)):
                cells = [str(c) if c is not None else "" for c in row]
                if not budget.take(cells):
                    wb.close()
                    return "\n\n".join([*parts, f"## Sheet: {sheet.title}\n\n" + "\n".join(rows), _CUT_NOTE])
                if any(c.strip() for c in cells):
                    rows.append(" | ".join(cells))
                    if i == 0:
                        rows.append(" | ".join(["---"] * len(cells)))
            if rows:
                parts.append(f"## Sheet: {sheet.title}\n\n" + "\n".join(rows))
        wb.close()
        return "\n\n".join(parts)
    except ImportError:
        logger.warning("[processor] openpyxl not installed")
        return ""
    except MemoryError:
        raise  # services/extract.py says the file is too big
    except Exception as e:
        logger.warning("[processor] excel failed path=%s err=%s", path, e)
        return ""


def _extract_image(path: Path) -> str:
    try:
        from paddleocr import PaddleOCR
        ocr = PaddleOCR(use_angle_cls=False, lang="en", show_log=False)
        result = ocr.ocr(str(path))
        lines = []
        for page in result or []:
            for line_info in page or []:
                text = line_info[1][0] if len(line_info) > 1 and line_info[1] else ""
                if text.strip():
                    lines.append(text.strip())
        return "\n".join(lines)
    except ImportError:
        logger.warning("[processor] OCR unavailable — paddlepaddle backend not installed "
                       "(paddleocr needs it; `pip install paddlepaddle`). Returning empty text.")
        return ""
    except Exception as e:
        logger.warning("[processor] image ocr failed path=%s err=%s", path, e)
        return ""


def extract_image_from_bytes(data: bytes) -> str:
    """OCR a raw image byte blob (e.g. from base64 paste). Returns extracted text."""
    try:
        from paddleocr import PaddleOCR
        import numpy as np
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(data))
        # Downscale longest edge to ~2500px to keep PaddleOCR fast
        w, h = img.size
        longest = max(w, h)
        if longest > 2500:
            ratio = 2500.0 / longest
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        ocr = PaddleOCR(use_angle_cls=False, lang="en", show_log=False)
        result = ocr.ocr(np.array(img))
        lines = []
        for page in result or []:
            for line_info in page or []:
                text = line_info[1][0] if len(line_info) > 1 and line_info[1] else ""
                if text.strip():
                    lines.append(text.strip())
        return "\n".join(lines)
    except ImportError:
        logger.warning("[processor] OCR unavailable — paddlepaddle backend not installed "
                       "(paddleocr needs it; `pip install paddlepaddle`). Returning empty text.")
        return ""
    except Exception as e:
        logger.warning("[processor] image bytes ocr failed err=%s", e)
        return ""


def _split_semantic(text: str) -> list[str]:
    """Paragraph → sentence → word split into atomic units ≤ CHUNK_SIZE."""
    units: list[str] = []
    for para in re.split(r"\n{2,}", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= CHUNK_SIZE:
            units.append(para)
            continue
        for sent in re.split(r"(?<=[.!?])\s+", para):
            sent = sent.strip()
            if not sent:
                continue
            if len(sent) <= CHUNK_SIZE:
                units.append(sent)
                continue
            buf: list[str] = []
            buf_len = 0
            for word in sent.split():
                if buf_len + len(word) + 1 > CHUNK_SIZE and buf:
                    units.append(" ".join(buf))
                    buf, buf_len = [], 0
                buf.append(word)
                buf_len += len(word) + 1
            if buf:
                units.append(" ".join(buf))
    return units


def _merge_with_overlap(units: list[str], size: int, overlap: int) -> list[str]:
    """Greedily merge atomic units into chunks with sentence-aligned overlap tail."""
    chunks: list[str] = []
    buf: list[str]    = []
    buf_len           = 0

    for unit in units:
        sep = 1 if buf else 0
        if buf and buf_len + sep + len(unit) > size:
            chunk = "\n".join(buf)
            chunks.append(chunk)
            tail = chunk[-overlap:] if len(chunk) > overlap else chunk
            m    = re.search(r"(?<=[.!?\n])\s*\S", tail)
            tail = tail[m.start():].strip() if m else tail.strip()
            buf     = [tail] if tail else []
            buf_len = len(tail)
        buf.append(unit)
        buf_len += sep + len(unit)

    if buf:
        chunk = "\n".join(buf).strip()
        if chunk:
            chunks.append(chunk)

    return chunks


def chunk_text(text: str) -> list[str]:
    if not text.strip():
        return []
    return _merge_with_overlap(_split_semantic(text), CHUNK_SIZE, CHUNK_OVERLAP)


_MAX_PAGE_BYTES = 5_000_000


async def extract_url_text(url: str) -> tuple[str, str]:
    """Fetch a public URL, extract readable text. Returns (text, title).

    Goes through `fetch_public`, so an address inside the server's own network
    is refused, also when a public page redirects to one.
    """
    from llm.tools.fetch_url import fetch_public
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        logger.warning("[processor] beautifulsoup4 not installed")
        return "", url

    try:
        _, resp, body = await fetch_public(url, max_bytes=_MAX_PAGE_BYTES)

        soup  = BeautifulSoup(body, "lxml", from_encoding=resp.charset_encoding)
        title = (soup.find("title") or {}).get_text(strip=True) if soup.find("title") else url

        for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
            tag.decompose()

        text = soup.get_text(separator="\n", strip=True)
        return text, title

    except Exception as e:
        logger.warning("[processor] url fetch failed url=%s err=%s", url, e)
        return "", url


async def process_file_async(file_id: uuid.UUID, storage_path: str, mime_type: str) -> None:
    """Hand the file to the background worker, or read it here when the queue can't be reached."""
    from core.arq_pool import get_arq_pool
    pool = get_arq_pool()
    if pool is not None:
        try:
            await pool.enqueue_job("process_file_job", str(file_id), storage_path, mime_type)
            return
        except Exception as e:
            logger.warning("[processor] queue unreachable, reading here file_id=%s err=%s", file_id, e)
    async with _reading_here:
        try:
            async with AsyncSessionLocal() as db:
                await _process(db, file_id, storage_path, mime_type)
        except Exception:
            logger.exception("[processor] failed file_id=%s", file_id)
            async with AsyncSessionLocal() as db:  # the other one may be broken
                row = await db.get(File, file_id)
                if row:
                    row.upload_status = "error"
                    await db.commit()


async def _lock_unchanged(db, file_id: uuid.UUID, content_hash: str | None) -> File | None:
    """The file's row, locked, or None when it was edited or deleted since the run began.

    An edit starts its own run, so an older one must not save its result over it. The
    lock keeps two runs from both adding pieces."""
    row = await db.get(File, file_id, with_for_update=True, populate_existing=True)
    if row and row.sha256_hash == content_hash:
        return row
    await db.rollback()
    logger.info("[processor] file changed or gone, result dropped file_id=%s", file_id)
    return None


async def _process(db, file_id: uuid.UUID, storage_path: str, mime_type: str) -> None:
    row = await db.get(File, file_id)
    if not row:
        return

    row.upload_status = "processing"
    content_hash = row.sha256_hash
    await db.commit()

    is_image = (mime_type or "").lower().startswith("image/")
    text     = (await _upload_text(storage_path, mime_type)).replace("\x00", "")  # Postgres refuses it

    if not text.strip():
        row = await _lock_unchanged(db, file_id, content_hash)
        if not row:
            return
        if is_image:
            row.media_type = "image"
            row.ocr_text = ""
            # No-text image: ready, 0 chunks — never error
            row.upload_status = "ready"
            row.chunk_total = 0
            row.chunk_embedded = 0
            await db.commit()
            logger.info("[processor] image no-text file_id=%s → ready (0 chunks)", file_id)
            return
        row.upload_status = "error"
        await db.commit()
        logger.warning("[processor] empty text file_id=%s", file_id)
        return

    chunks = await asyncio.to_thread(chunk_text, text)
    total  = len(chunks)
    pkey   = f"proc_progress:{file_id}"

    from core.redis_client import get_redis
    redis = None
    try:
        redis = get_redis()
    except Exception:
        pass

    async def progress(count: int) -> None:
        nonlocal redis
        if redis:
            try:
                await redis.setex(pkey, _PROGRESS_TTL, str(round(count / total, 3)))
            except Exception:
                redis = None

    embeddings = await embed_many(chunks, seconds=_EMBED_S, done=progress)

    row = await _lock_unchanged(db, file_id, content_hash)
    if not row:
        return
    if is_image:
        row.media_type = "image"
        row.ocr_text = text[:10000]
    await db.execute(delete(FileChunk).where(FileChunk.file_id == file_id))

    # A piece without its numbers is kept too: search finds it by its words until
    # fill_missing_embeddings() adds them.
    for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
        db.add(FileChunk(
            file_id     = file_id,
            chunk_index = i,
            content     = chunk,
            token_count = len(chunk.split()),
            embedding   = emb,
        ))

    saved = sum(1 for e in embeddings if e)
    row.chunk_total      = total
    row.chunk_embedded   = saved
    row.embed_fail_count = total - saved
    row.upload_status    = "ready"

    await db.commit()
    record_chunks(saved)
    logger.info("[processor] done file_id=%s chunks=%d/%d status=%s", file_id, saved, total, row.upload_status)

    if redis:
        try:
            await redis.delete(pkey)
        except Exception:
            pass
