"""混合检索（retrieval）：根据问题从知识库里找出最相关的切片。

在 RAG 流水线中的位置：提问时先检索、后生成。检索质量直接决定
回答质量——找错资料，大模型再强也只能答错或瞎编。

打分方式：向量余弦相似度（语义）占 75% + 关键词重叠率占 25%。
纯向量检索对专有名词、编号、错误码这类精确词不敏感，混入关键词
分数能补上这个短板，这叫 hybrid search（混合检索）。
PostgreSQL 上用 pgvector 的 <=> 余弦距离运算符 + HNSW 索引在
数据库内快速找候选；SQLite lite 模式在 Python 里逐个算余弦，
数据量小的时候完全够用。
"""

import math

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .config import Settings
from .embeddings import build_embedder, extract_terms
from .models import Chunk, Document

VECTOR_WEIGHT = 0.75
KEYWORD_WEIGHT = 0.25
SNIPPET_CHARS = 300


def _keyword_score(query_terms: set[str], content: str) -> float:
    if not query_terms:
        return 0.0
    content_terms = set(extract_terms(content))
    return len(query_terms & content_terms) / len(query_terms)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _candidates(
    db: Session, settings: Settings, kb_id: str, query_vec: list[float], limit: int
) -> list[tuple[Chunk, str, float]]:
    """Return (chunk, filename, vector_score) candidates."""
    if settings.database_kind == "postgresql":
        vec_literal = "[" + ",".join(repr(float(v)) for v in query_vec) + "]"
        rows = db.execute(
            text(
                "SELECT c.id, 1 - (c.embedding <=> CAST(:vec AS vector)) AS score "
                "FROM chunks c WHERE c.knowledge_base_id = :kb "
                "ORDER BY c.embedding <=> CAST(:vec AS vector) LIMIT :limit"
            ),
            {"vec": vec_literal, "kb": kb_id, "limit": limit},
        ).all()
        scores = {row.id: float(row.score) for row in rows}
        if not scores:
            return []
        chunks = db.scalars(select(Chunk).where(Chunk.id.in_(scores))).all()
        filenames = {
            d.id: d.filename
            for d in db.scalars(
                select(Document).where(
                    Document.id.in_({c.document_id for c in chunks})
                )
            ).all()
        }
        return [(c, filenames.get(c.document_id, ""), scores[c.id]) for c in chunks]

    rows = db.execute(
        select(Chunk, Document.filename)
        .join(Document, Chunk.document_id == Document.id)
        .where(Chunk.knowledge_base_id == kb_id)
    ).all()
    return [
        (chunk, filename, _cosine(query_vec, list(chunk.embedding)))
        for chunk, filename in rows
    ]


# 检索主入口：问题向量化 -> 找候选切片 -> 混合打分排序 -> 过门槛 -> 取 top_k。
# apply_threshold=False 时不过滤低分结果，检索调试接口用它看原始排名；
# 正式问答必须开门槛，否则不相关资料也会被塞给大模型诱发瞎编。
def search(
    db: Session,
    settings: Settings,
    knowledge_base_id: str,
    query: str,
    top_k: int | None = None,
    apply_threshold: bool = True,
) -> list[dict]:
    """Return source dicts per docs/API.md, best first, index starting at 1."""
    top_k = top_k or settings.retrieval_top_k
    embedder = build_embedder(settings)
    query_vec = embedder.embed_texts([query])[0]
    query_terms = set(extract_terms(query))

    scored = []
    for chunk, filename, vector_score in _candidates(
        db, settings, knowledge_base_id, query_vec, limit=max(top_k * 4, 20)
    ):
        hybrid = VECTOR_WEIGHT * max(vector_score, 0.0) + KEYWORD_WEIGHT * _keyword_score(
            query_terms, chunk.content
        )
        scored.append((hybrid, chunk, filename))
    scored.sort(key=lambda item: item[0], reverse=True)

    sources = []
    for hybrid, chunk, filename in scored:
        if apply_threshold and hybrid < settings.retrieval_score_threshold:
            continue
        sources.append(
            {
                "index": len(sources) + 1,
                "document_id": chunk.document_id,
                "filename": filename,
                "page": chunk.page,
                "chunk_id": chunk.id,
                "score": round(float(hybrid), 4),
                "snippet": chunk.content[:SNIPPET_CHARS],
                # 内部字段：切片全文，给大模型提示词用；发给客户端前由
                # public_sources() 剥掉，客户端只拿到 snippet 摘要。
                "content": chunk.content,
            }
        )
        if len(sources) >= top_k:
            break
    return sources


def public_sources(sources: list[dict]) -> list[dict]:
    """Strip internal fields, leaving exactly the contract's source shape."""
    return [{k: v for k, v in s.items() if k != "content"} for s in sources]
