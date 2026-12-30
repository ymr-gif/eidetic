"""Shared file mutation logic used by both the API and AI tool loop."""
import asyncio
import codecs
import hashlib
import logging
import os
import uuid
from collections.abc import Callable
from weakref import WeakValueDictionary

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models import Conversation, File as FileModel, FileChunk, FileVersion, Message, MessageEmbedding
from services import extract
from services.extract import CannotRead
from services.processor import process_file_async
from observability.file_metrics import record_tool_call

logger = logging.getLogger("file_service")


NOT_TEXT = "Error: This kind of file can't be edited as text. Nothing was changed."
_FAILED  = "Error: The change could not be saved. The file is as it was before."


_per_user: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
_WAIT_S = 10   # for a free place
_READ_S = 30   # for the reading itself


async def _extract(path: str, mime: str | None, user_id: int) -> str:
    """Text of a Word, Excel or PDF file for someone who is waiting for it, one per person."""
    lock = _per_user.setdefault(user_id, asyncio.Lock())
    held = []
    try:
        try:
            async with asyncio.timeout(_WAIT_S):
                for gate in (lock, extract.running):
                    await gate.acquire()
                    held.append(gate)
        except TimeoutError:
            raise CannotRead("Other files are being read right now. Try again in a moment.") from None
        return await extract.run_extract(path, mime, _READ_S)
    finally:
        for gate in reversed(held):
            gate.release()


def decode_text(raw: bytes, whole: bool = True) -> str | None:
    """The file as text, or None when it isn't a plain UTF-8 text file (Word, PDF, pictures).

    whole=False: `raw` is only the start of the file, so a character may be cut at its end."""
    if b"\x00" in raw or raw.startswith(b"%PDF-"):
        return None
    try:
        return codecs.getincrementaldecoder("utf-8")().decode(raw, final=whole)
    except UnicodeDecodeError:
        return None


async def readable_text(f: FileModel, max_chars: int | None = None) -> tuple[str, bool]:
    """What a person or the AI should see of a file, and whether it can be edited as text."""
    limit = max_chars * 4 if max_chars else -1  # a character is 4 bytes at most
    raw   = await asyncio.to_thread(_read_bytes, f.storage_path, limit)
    text  = decode_text(raw, whole=limit < 0 or len(raw) < limit)
    if text is None:
        if (f.mime_type or "").startswith("image/"):
            return f.ocr_text or "", False
        text = await _extract(f.storage_path, f.mime_type, f.user_id)
        return text[:max_chars], False
    return text[:max_chars], True


def _read_bytes(path: str, limit: int = -1) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(limit)


def _replace_bytes(path: str, data: bytes) -> None:
    """Write next to the file, then swap. A crash halfway leaves the old file whole."""
    tmp = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


async def save_version(db: AsyncSession, file_id: uuid.UUID, content: str) -> None:
    """Keep the current content as a version before a change."""
    cnt = await db.execute(
        select(func.count()).select_from(FileVersion).where(FileVersion.file_id == file_id)
    )
    db.add(FileVersion(id=uuid.uuid4(), file_id=file_id, version=cnt.scalar_one() + 1, content=content))


async def _change(
    db:      AsyncSession,
    user_id: int,
    file_id: uuid.UUID,
    edit:    Callable[[str], str | None],
    tool:    str,
) -> str | None:
    """Apply `edit` to a text file: old content into a version, new content on disk,
    search pieces dropped and made again. Returns an error text, or None when it worked.

    The database takes the version first, so a file it can't store is never touched on
    disk; if saving fails after that, the old bytes go back."""
    f = await db.get(FileModel, file_id, with_for_update=True)
    if not f or f.user_id != user_id:
        return "Error: file not found or access denied."
    path, mime, before, written = f.storage_path, f.mime_type, b"", False
    try:
        # A savepoint, so a failure here leaves the caller's own session usable.
        async with db.begin_nested():
            before = await asyncio.to_thread(_read_bytes, path)
            old    = decode_text(before)
            if old is None:
                return NOT_TEXT
            new = await asyncio.to_thread(edit, old)
            if new is None:
                return "Error: text not found in file. Use read_file to get the exact text, then retry."
            data = new.replace("\x00", "").encode("utf-8")

            await save_version(db, file_id, old)
            await db.execute(delete(FileChunk).where(FileChunk.file_id == file_id))
            f.upload_status    = "uploaded"
            f.chunk_total      = None
            f.chunk_embedded   = None
            f.embed_fail_count = 0
            f.size_bytes       = len(data)
            f.sha256_hash      = hashlib.sha256(data).hexdigest()
            await db.flush()
            written = True
            await asyncio.to_thread(_replace_bytes, path, data)
        await db.commit()
    except Exception as e:
        logger.warning("[file_service] %s failed file_id=%s err=%s", tool, file_id, e)
        if written:
            await asyncio.to_thread(_replace_bytes, path, before)
        return _FAILED
    asyncio.create_task(process_file_async(file_id, path, mime))
    record_tool_call(tool)
    logger.info("[file_service] %s file_id=%s bytes=%d", tool, file_id, len(data))
    return None


async def write_content(db: AsyncSession, user_id: int, file_id: uuid.UUID, content: str) -> str:
    err = await _change(db, user_id, file_id, lambda _old: content, "write_file")
    return err or f"File updated ({len(content):,} chars). Re-embedding in background."


async def append_content(db: AsyncSession, user_id: int, file_id: uuid.UUID, content: str) -> str:
    separator = "\n\n" if content and not content.startswith("\n") else ""
    err = await _change(db, user_id, file_id, lambda old: old + separator + content, "append_to_file")
    return err or f"Appended {len(content):,} chars. Re-embedding in background."


def _with_cr(content: str, pos: int) -> int:
    """Where `pos`, counted with \\r\\n as one character, is in the content itself."""
    crs, at = 0, content.find("\r\n")
    while 0 <= at and at - crs < pos:
        crs += 1
        at = content.find("\r\n", at + 2)
    return pos + crs


def _fuzzy_replace(content: str, old_text: str, new_text: str) -> tuple[str, bool]:
    """Exact → normalized line endings → stripped edges."""
    if not old_text:
        return content, False
    split_line_end = "\r\n" in content and old_text.startswith("\n")
    if old_text in content and not split_line_end:
        return content.replace(old_text, new_text, 1), True
    n_old = old_text.replace("\r\n", "\n")
    start = content.replace("\r\n", "\n").find(n_old)
    if start >= 0:
        a, b = _with_cr(content, start), _with_cr(content, start + len(n_old))
        return content[:a] + new_text + content[b:], True
    stripped = old_text.strip()
    if stripped and stripped in content:
        return content.replace(stripped, new_text, 1), True
    return content, False


async def patch_content(
    db:       AsyncSession,
    user_id:  int,
    file_id:  uuid.UUID,
    old_text: str,
    new_text: str,
) -> str:
    def edit(old: str) -> str | None:
        updated, found = _fuzzy_replace(old, old_text, new_text)
        return updated if found else None

    err = await _change(db, user_id, file_id, edit, "patch_file")
    return err or f"Patched: replaced {len(old_text):,} chars with {len(new_text):,} chars. Re-embedding in background."


async def restore_version(
    db:         AsyncSession,
    user_id:    int,
    file_id:    uuid.UUID,
    version_id: uuid.UUID,
) -> str | None:
    """Restore a version. Returns content on success, None on not found.
    Raises ValueError with a plain text when it could not be put back."""
    f = await db.get(FileModel, file_id)
    if not f or f.user_id != user_id:
        return None
    v = await db.get(FileVersion, version_id)
    if not v or v.file_id != file_id:
        return None
    content = v.content
    result  = await write_content(db, user_id, file_id, content)
    if result.startswith("Error"):
        raise ValueError(result)
    return content


async def files_behind(db: AsyncSession, message_ids: list, recalled_ids: list) -> set[str]:
    """Ids of the files that earlier answers, now given to the model again, were read from."""
    if not (message_ids or recalled_ids):
        return set()
    rows = await db.execute(select(Message.render_meta["files_read"]).where(
        Message.render_meta.has_key("files_read"),
        or_(
            Message.id.in_(message_ids),
            Message.id.in_(select(MessageEmbedding.message_id).where(MessageEmbedding.id.in_(recalled_ids))),
        ),
    ))
    return {fid for found in rows.scalars() for fid in found or []}


async def forget_answers(db: AsyncSession, user_id: int, file_id: uuid.UUID) -> None:
    """Cut the answer part from recall copies read from this file. What the person typed and
    the chat itself stay. The caller commits."""
    fid  = str(file_id)
    read = (
        select(Message.id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.user_id == user_id,
            or_(
                Message.render_meta.contains({"files_read": [fid]}),
                Message.render_meta.contains({"provenance": [{"source_id": fid}]}),
            ),
        )
    )
    await db.execute(
        update(MessageEmbedding)
        .where(MessageEmbedding.message_id.in_(read))
        # Without numbers it is found by its words; fill_missing_embeddings adds new ones.
        .values(
            content_snippet=func.split_part(MessageEmbedding.content_snippet, "\nAssistant: ", 1),
            embedding=None,
        )
        .execution_options(synchronize_session=False)
    )
