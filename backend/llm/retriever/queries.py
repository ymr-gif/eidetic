import logging
import uuid

from sqlalchemy import func, literal_column, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.db import AsyncSessionLocal
from llm.graph_memory import _STOPWORDS, search_words
from models import FileChunk, MessageEmbedding

logger = logging.getLogger("retriever")


async def _bm25_file_chunks(
    db:       AsyncSession,
    file_ids: list[uuid.UUID],
    query:    str,
    limit:    int,
) -> list[tuple]:
    result = await db.execute(
        select(
            FileChunk.id, FileChunk.file_id, FileChunk.content,
            func.coalesce(
                func.ts_rank(text("content_tsv"), func.websearch_to_tsquery('simple', text(":q"))),
                0.0
            ).label("rank")
        )
        .where(FileChunk.file_id.in_(file_ids))
        .where(text("content_tsv @@ websearch_to_tsquery('simple', :q)"))
        .order_by(text("ts_rank(content_tsv, websearch_to_tsquery('simple', :q)) DESC"))
        .limit(limit)
        .params(q=query)
    )
    return [(r.id, r.file_id, r.content, float(r.rank)) for r in result.all()]


async def _bm25_message_embeddings(
    db:    AsyncSession,
    where: list,
    query: str,
    limit: int,
) -> list[tuple]:
    result = await db.execute(
        select(
            MessageEmbedding.id, MessageEmbedding.conversation_id, MessageEmbedding.content_snippet,
            func.coalesce(
                func.ts_rank(text("content_tsv"), func.websearch_to_tsquery('simple', text(":q"))),
                0.0
            ).label("rank")
        )
        .where(*where)
        .where(text("content_tsv @@ websearch_to_tsquery('simple', :q)"))
        .order_by(text("ts_rank(content_tsv, websearch_to_tsquery('simple', :q)) DESC"))
        .limit(limit)
        .params(q=query)
    )
    return [(r.id, r.conversation_id, r.content_snippet, float(r.rank)) for r in result.all()]


def _any_word(text_: str) -> str:
    """A text as a search for any of its words, also as the start of a longer one: "kiln:* | glaze:*"."""
    words = (w[:-1] if len(w) > 4 and w.endswith("s") else w
             for w in search_words(text_.replace("_", " "), _STOPWORDS).split())
    return " | ".join(f"{w}:*" for w in dict.fromkeys(words))


async def _by_words(db: AsyncSession, model, source, content, where: list, query: str, limit: int) -> list[tuple]:
    """(id, source, content, rank) of rows holding any query word, best first. Used without
    embeddings: _bm25_* need every word, so a question finds nothing."""
    words = _any_word(query)
    if not words:
        return []
    ts   = func.to_tsquery("simple", words)
    tsv  = literal_column(f"{model.__tablename__}.content_tsv")
    rank = func.ts_rank(tsv, ts)
    result = await db.execute(
        select(model.id, source, content, rank).where(*where, tsv.op("@@")(ts))
        .order_by(rank.desc(), model.id).limit(limit)
    )
    return [(r[0], r[1], r[2], float(r[3])) for r in result.all()]


async def files_by_words(db: AsyncSession, file_ids: list[uuid.UUID], query: str, limit: int,
                         *, only_unread: bool = False) -> list[tuple]:
    """only_unread: just the pieces that have no numbers yet, which a search by meaning misses."""
    where = [FileChunk.file_id.in_(file_ids)]
    if only_unread:
        where.append(FileChunk.embedding.is_(None))
    return await _by_words(db, FileChunk, FileChunk.file_id, FileChunk.content, where, query, limit)


async def messages_by_words(db: AsyncSession, where: list, query: str, limit: int) -> list[tuple]:
    return await _by_words(db, MessageEmbedding, MessageEmbedding.conversation_id,
                           MessageEmbedding.content_snippet, where, query, limit)


async def get_relevance_scores(
    db:              AsyncSession,
    conversation_id: uuid.UUID,
    query_embedding: list[float],
    message_ids:     list | None = None,
) -> dict[uuid.UUID, float]:
    try:
        q = (
            select(
                MessageEmbedding.message_id,
                (1.0 - MessageEmbedding.embedding.cosine_distance(query_embedding)).label("sim"),
            )
            .where(MessageEmbedding.conversation_id == conversation_id, MessageEmbedding.embedding.isnot(None))
        )
        if message_ids:
            q = q.where(MessageEmbedding.message_id.in_(message_ids))
        result = await db.execute(q)
        return {row.message_id: float(row.sim) for row in result}
    except Exception as e:
        logger.warning("[retriever] get_relevance_scores failed conv=%s err=%s", conversation_id, e)
        return {}


async def store_exchange(
    message_id:      uuid.UUID,
    conversation_id: uuid.UUID,
    user_text:       str,
    assistant_text:  str,
    embedding:       list[float] | None,
) -> None:
    snippet = f"User: {user_text[:300]}\nAssistant: {assistant_text[:400]}"
    async with AsyncSessionLocal() as db:
        try:
            db.add(MessageEmbedding(
                message_id      = message_id,
                conversation_id = conversation_id,
                content_snippet = snippet,
                embedding       = embedding,
            ))
            await db.commit()
            logger.debug("[retriever] stored embedding msg=%s", message_id)
        except IntegrityError:
            # Benign race: the message/conversation was deleted before this async
            # embed committed (FK violation). Roll back quietly — not an error.
            await db.rollback()
            logger.debug("[retriever] store_exchange skipped — message %s no longer exists", message_id)
        except Exception:
            await db.rollback()
            logger.exception("[retriever] store_exchange failed msg=%s", message_id)
