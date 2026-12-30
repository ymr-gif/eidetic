import logging

from sqlalchemy import func, select, update

from config import MODEL_EMBEDDING
from core.db import AsyncSessionLocal
from llm.embeddings import embed_many
from models import File, FileChunk, MessageEmbedding, SystemConfig

logger = logging.getLogger("re_embed")

BATCH_SIZE = 100
_EMBED_MODEL_KEY = "embedding_model"
_FILL_AT_ONCE    = 200
_FILL_S          = 240


async def check_and_queue_re_embed() -> None:
    async with AsyncSessionLocal() as db:
        row    = await db.get(SystemConfig, _EMBED_MODEL_KEY)
        stored = row.value if row else None
        if stored == MODEL_EMBEDDING:
            return

        logger.info("[re_embed] model changed %s -> %s; queueing re-embed", stored, MODEL_EMBEDDING)
        if row:
            row.value = MODEL_EMBEDDING
        else:
            db.add(SystemConfig(key=_EMBED_MODEL_KEY, value=MODEL_EMBEDDING))
        await db.commit()

    await _queue_all_batches()


async def queue_re_embed_force() -> int:
    async with AsyncSessionLocal() as db:
        row = await db.get(SystemConfig, _EMBED_MODEL_KEY)
        if row:
            row.value = MODEL_EMBEDDING
        else:
            db.add(SystemConfig(key=_EMBED_MODEL_KEY, value=MODEL_EMBEDDING))
        await db.commit()

    return await _queue_all_batches()


async def _queue_all_batches() -> int:
    from core.arq_pool import get_arq_pool

    async with AsyncSessionLocal() as db:
        chunk_count = (await db.scalar(select(func.count()).select_from(FileChunk))) or 0
        msg_count   = (await db.scalar(select(func.count()).select_from(MessageEmbedding))) or 0

    pool = get_arq_pool()
    if not pool:
        logger.warning("[re_embed] arq pool unavailable, skipping queue")
        return 0

    for offset in range(0, chunk_count, BATCH_SIZE):
        await pool.enqueue_job("re_embed_batch_job", "file_chunk", offset, BATCH_SIZE)

    for offset in range(0, msg_count, BATCH_SIZE):
        await pool.enqueue_job("re_embed_batch_job", "message_embedding", offset, BATCH_SIZE)

    total = chunk_count + msg_count
    logger.info("[re_embed] queued %d items (%d chunks, %d msg embeddings)", total, chunk_count, msg_count)
    return total


async def fill_missing_embeddings() -> int:
    """Give the pieces of files and chats saved while the search model was down their numbers.

    Costs one call per run while the model stays down, none when nothing is missing."""
    filled = 0
    for model, column in ((FileChunk, FileChunk.content), (MessageEmbedding, MessageEmbedding.content_snippet)):
        async with AsyncSessionLocal() as db:
            # In random order, so one text the model refuses can't hold up the others
            rows = (await db.execute(select(model.id, column).where(model.embedding.is_(None))
                                     .order_by(func.random()).limit(_FILL_AT_ONCE))).all()
        if not rows:
            continue
        numbers = await embed_many([r[1] for r in rows], seconds=_FILL_S)
        async with AsyncSessionLocal() as db:
            files = set()
            for (rid, _), emb in zip(rows, numbers):
                if emb:
                    stmt = update(model).where(model.id == rid, model.embedding.is_(None)).values(embedding=emb)
                    if model is FileChunk:
                        files.update((await db.execute(stmt.returning(FileChunk.file_id))).scalars())
                    else:
                        await db.execute(stmt)
                    filled += 1
            for fid in files:
                have, total = (await db.execute(select(func.count(FileChunk.embedding), func.count())
                                                .where(FileChunk.file_id == fid))).one()
                await db.execute(update(File).where(File.id == fid)
                                 .values(chunk_embedded=have, embed_fail_count=total - have))
            await db.commit()
        if not any(numbers):
            break
    if filled:
        logger.info("[re_embed] filled %d missing", filled)
    return filled
