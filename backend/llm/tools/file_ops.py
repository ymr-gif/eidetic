import asyncio
import logging
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import ConversationFile, File as FileModel
from services.file_service import CannotRead, append_content, patch_content, readable_text, write_content
from storage.storage_manager import StorageManager, bad_name

logger = logging.getLogger("tools")

MAX_FILE_READ = 100_000


async def _list_files(db: AsyncSession, conv_id: uuid.UUID, user_id: int) -> str:
    result = await db.execute(
        select(FileModel.id, FileModel.filename, FileModel.size_bytes, FileModel.upload_status)
        .join(ConversationFile, ConversationFile.file_id == FileModel.id)
        .where(ConversationFile.conversation_id == conv_id)
    )
    rows = result.all()
    if not rows:
        result2 = await db.execute(
            select(FileModel.id, FileModel.filename, FileModel.size_bytes, FileModel.upload_status)
            .where(FileModel.user_id == user_id, FileModel.upload_status == "ready")
        )
        rows = result2.all()
    if not rows:
        return "No files available."
    lines = [
        f"- {r.filename} (id={r.id}, size={r.size_bytes} bytes, status={r.upload_status})"
        for r in rows
    ]
    logger.info("[tools] list_files conv=%s count=%d", conv_id, len(rows))
    lines.append(f"[{len(rows)} file(s) total. This list is complete — use search_in_file or read_file to access content.]")
    return "\n".join(lines)


async def _read_file(db: AsyncSession, user_id: int, file_id: uuid.UUID) -> str:
    f = await db.get(FileModel, file_id)
    if not f or f.user_id != user_id:
        return "Error: file not found or access denied."
    await db.commit()  # give the connection back: reading can take a while
    try:
        content, _ = await readable_text(f, MAX_FILE_READ + 1)
        truncated  = len(content) > MAX_FILE_READ
        content    = content[:MAX_FILE_READ]
        logger.info("[tools] read_file file_id=%s chars=%d truncated=%s", file_id, len(content), truncated)
        if truncated:
            content += f"\n\n[File truncated at {MAX_FILE_READ:,} characters — use search_in_file to find specific sections]"
        else:
            content += f"\n\n[Complete file — {len(content):,} chars. No further reads needed.]"
        return content
    except CannotRead as e:
        return f"Error: {e}"
    except Exception as e:
        logger.warning("[tools] read_file failed file_id=%s err=%s", file_id, e)
        return "Error: the file could not be read."


async def _write_file(db: AsyncSession, user_id: int, file_id: uuid.UUID, content: str) -> str:
    return await write_content(db, user_id, file_id, content)


async def _create_file(
    db:      AsyncSession,
    user_id: int,
    conv_id: uuid.UUID,
    name:    str,
    content: str,
) -> str:
    from services.processor import process_file_async
    name = name.strip()
    if bad_name(name):
        return "Error: this file name can't be used. Choose a plain name such as notes.txt."
    storage_path = None
    try:
        storage_path, size_bytes, sha256 = await StorageManager().save_text(content, name)
        f = FileModel(
            user_id       = user_id,
            filename      = name,
            mime_type     = "text/plain",
            size_bytes    = size_bytes,
            storage_path  = storage_path,
            upload_status = "uploaded",
            sha256_hash   = sha256,
        )
        async with db.begin_nested():  # a failure here must not take the person's message with it
            db.add(f)
            await db.flush()
            db.add(ConversationFile(conversation_id=conv_id, file_id=f.id))
        await db.commit()
        asyncio.create_task(process_file_async(f.id, storage_path, "text/plain"))
        logger.info("[tools] create_file file_id=%s name=%s", f.id, name)
        return f"File '{name}' created and attached to conversation (id={f.id}). Processing in background."
    except Exception as e:
        logger.warning("[tools] create_file failed name=%s err=%s", name, e)
        if storage_path:
            Path(storage_path).unlink(missing_ok=True)
        return "Error: the file could not be created."


async def _append_to_file(db: AsyncSession, user_id: int, file_id: uuid.UUID, content: str) -> str:
    return await append_content(db, user_id, file_id, content)


async def _patch_file(
    db:       AsyncSession,
    user_id:  int,
    file_id:  uuid.UUID,
    old_text: str,
    new_text: str,
) -> str:
    return await patch_content(db, user_id, file_id, old_text, new_text)
