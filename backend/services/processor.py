import asyncio
import base64
import logging
import re
import uuid
from pathlib import Path

from core.db import AsyncSessionLocal
from llm.embeddings import embed
from models import File, FileChunk
from observability.file_metrics import record_chunks

import config

logger = logging.getLogger("processor")

CHUNK_SIZE    = 1600
CHUNK_OVERLAP = 200
_PROGRESS_TTL = 300   # Redis key TTL in seconds
_PDF_OCR_MAX_PAGES = 20  # scanned-PDF OCR page cap


def extract_text(storage_path: str, mime_type: str) -> str:
    path = Path(storage_path)
    mt   = (mime_type or "").lower()

    if mt.startswith("image/"):
        if config.IMAGE_OCR_ENABLED:
            return _extract_image(path)
        return ""

    if mt == "application/pdf" or path.suffix.lower() == ".pdf":
        return _extract_pdf(path)

    if mt in (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/msword",
    ) or path.suffix.lower() in (".docx", ".doc"):
        return _extract_docx(path)

    if mt in (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
    ) or path.suffix.lower() in (".xlsx", ".xls"):
        return _extract_excel(path)

    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.warning("[processor] text read failed path=%s err=%s", path, e)
        return ""


def _extract_pdf(path: Path) -> str:
    text = ""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except ImportError:
        logger.warning("[processor] pypdf not installed")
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
    except Exception as e:
        logger.warning("[processor] pdf ocr fallback failed path=%s err=%s", path, e)
        return ""


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document
        doc   = Document(str(path))
        parts = []

        for p in doc.paragraphs:
            if p.text.strip():
                parts.append(p.text)

        for table in doc.tables:
            rows = []
            for i, row in enumerate(table.rows):
                seen: set[int] = set()
                cells = []
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id not in seen:
                        seen.add(tc_id)
                        cells.append(cell.text.replace("\n", " ").strip())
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
    except Exception as e:
        logger.warning("[processor] docx failed path=%s err=%s", path, e)
        return ""


def _extract_excel(path: Path) -> str:
    try:
        import openpyxl
        wb    = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        parts = []
        for sheet in wb.worksheets:
            rows = []
            for i, row in enumerate(sheet.iter_rows(values_only=True)):
                cells = [str(c) if c is not None else "" for c in row]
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
    """Enqueue via ARQ when pool available; run inline as fallback (scheduler_worker)."""
    from core.arq_pool import get_arq_pool
    pool = get_arq_pool()
    if pool is not None:
        await pool.enqueue_job("process_file_job", str(file_id), storage_path, mime_type)
        return
    async with AsyncSessionLocal() as db:
        try:
            await _process(db, file_id, storage_path, mime_type)
        except Exception:
            logger.exception("[processor] failed file_id=%s", file_id)
            row = await db.get(File, file_id)
            if row:
                row.upload_status = "error"
                await db.commit()


async def _process(db, file_id: uuid.UUID, storage_path: str, mime_type: str) -> None:
    row = await db.get(File, file_id)
    if not row:
        return

    row.upload_status = "processing"
    await db.commit()

    is_image = (mime_type or "").lower().startswith("image/")
    if is_image:
        row.media_type = "image"

    text = await asyncio.to_thread(extract_text, storage_path, mime_type)
    if is_image:
        row.ocr_text = text[:10000] if text else ""

    if not text.strip():
        if is_image:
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
    saved  = 0
    pkey   = f"proc_progress:{file_id}"

    from core.redis_client import get_redis
    redis = None
    try:
        redis = get_redis()
    except Exception:
        pass

    # Embed all chunks concurrently (bounded by MAX_CONCURRENT_REQUESTS semaphore in llm/client.py)
    embeddings = await asyncio.gather(*[embed(c, input_type="passage") for c in chunks])

    fail_count = 0
    for i, (chunk, emb) in enumerate(zip(chunks, embeddings)):
        if emb:
            db.add(FileChunk(
                file_id     = file_id,
                chunk_index = i,
                content     = chunk,
                token_count = len(chunk.split()),
                embedding   = emb,
            ))
            saved += 1
        else:
            fail_count += 1

        if redis and total > 0:
            try:
                await redis.setex(pkey, _PROGRESS_TTL, str(round((i + 1) / total, 3)))
            except Exception:
                redis = None

    row.chunk_total = total
    row.chunk_embedded = saved
    row.embed_fail_count = fail_count

    if saved == 0:
        row.upload_status = "failed"
        await db.commit()
        logger.error("[processor] no chunks saved file_id=%s total=%d", file_id, total)
        return

    if saved < total:
        row.upload_status = "partial"
    else:
        row.upload_status = "ready"

    await db.commit()
    record_chunks(saved)
    logger.info("[processor] done file_id=%s chunks=%d/%d status=%s", file_id, saved, total, row.upload_status)

    if redis:
        try:
            await redis.delete(pkey)
        except Exception:
            pass
