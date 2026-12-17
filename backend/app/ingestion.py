"""入库流水线（ingestion）：上传后的文档在这里被加工成可检索的切片。

流程：读原件 -> 解析成文本 -> 切片 -> 批量向量化 -> 切片+向量存库，
同时更新文档状态 pending -> processing -> ready / failed。
这是耗时操作，绝不能堵在上传请求里，所以有三种运行方式：
lite 模式用 FastAPI BackgroundTasks 在进程内后台跑；
完整模式投递到 Celery 队列由独立 worker 进程跑（可横向扩容）；
seed 脚本直接同步调用。
"""

import logging

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from . import storage
from .chunking import chunk_pages
from .config import Settings
from .embeddings import build_embedder
from .models import Chunk, Document
from .parsing import parse_document

logger = logging.getLogger("mobile-ai-qa.ingestion")


# 入库主函数（同步）。任何一步失败都把文档标 failed 并记录错误原因，
# App 轮询列表时能看到失败原因，而不是永远卡在 processing。
def ingest_document(
    session_factory: sessionmaker[Session], settings: Settings, document_id: str
) -> None:
    with session_factory() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            logger.warning("ingest: document %s not found", document_id)
            return
        doc.status = "processing"
        doc.error = None
        db.commit()
        try:
            data = storage.read_file(settings, doc.storage_key)
            pages = parse_document(data, doc.filename)
            chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
            if not chunks:
                raise ValueError("No text could be extracted from the document")
            embedder = build_embedder(settings)
            vectors = embedder.embed_texts([c.content for c in chunks])

            # 先删旧切片再写新的：重复入库结果一致（幂等），不会越积越多。
            db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
            db.add_all(
                Chunk(
                    document_id=doc.id,
                    knowledge_base_id=doc.knowledge_base_id,
                    chunk_index=i,
                    content=chunk.content,
                    page=chunk.page,
                    embedding=vector,
                )
                for i, (chunk, vector) in enumerate(zip(chunks, vectors))
            )
            doc.status = "ready"
            doc.chunk_count = len(chunks)
            doc.error = None
            db.commit()
            logger.info("ingested %s: %d chunks", doc.filename, len(chunks))
        except Exception as exc:
            db.rollback()
            doc = db.get(Document, document_id)
            if doc is not None:
                doc.status = "failed"
                doc.error = str(exc)[:1000]
                doc.chunk_count = 0
                db.commit()
            logger.exception("ingestion failed for %s", document_id)
