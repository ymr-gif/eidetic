import hashlib
import re
import uuid
from pathlib import Path

import aiofiles
from fastapi import UploadFile

from config import STORAGE_DIR

BASE_DIR = Path(STORAGE_DIR)
BASE_DIR.mkdir(parents=True, exist_ok=True)


_READ_CHUNK = 1024 * 1024  # 1 MB


def bad_name(name: str | None) -> bool:
    """A file name that points at a folder, holds control characters, or is empty or far too long."""
    name = (name or "").strip()
    return (not name or name in (".", "..") or len(name) > 255
            or any(c in "/\\" or not c.isprintable() for c in name))


def _place(filename: str | None) -> Path:
    """A new path in the storage folder. Only plain characters of the name are used, its ending is kept."""
    plain = re.sub(r"[^\w.\- ]", "_", (filename or "").strip(), flags=re.ASCII)
    end   = Path(plain).suffix[:12]
    stem  = plain[:-len(end)] if end and plain.endswith(end) else plain
    return BASE_DIR / f"{uuid.uuid4()}_{stem[:80] or 'file'}{end}"


class StorageManager:
    async def save_file(self, file: UploadFile) -> tuple[str, str, int, str]:
        storage_path = _place(file.filename)

        hasher     = hashlib.sha256()
        size_bytes = 0
        async with aiofiles.open(storage_path, "wb") as out:
            while True:
                chunk = await file.read(_READ_CHUNK)
                if not chunk:
                    break
                await out.write(chunk)
                hasher.update(chunk)
                size_bytes += len(chunk)

        return str(storage_path), file.filename, size_bytes, hasher.hexdigest()

    async def save_text(self, text: str, filename: str) -> tuple[str, int, str]:
        storage_path = _place(filename)
        content      = text.encode("utf-8")

        async with aiofiles.open(storage_path, "wb") as f:
            await f.write(content)

        sha256 = hashlib.sha256(content).hexdigest()
        return str(storage_path), len(content), sha256
