"""数据库连接与建表。

在 RAG 流水线中的位置：数据层入口。负责根据 DATABASE_URL 创建引擎
（SQLite 或 PostgreSQL），启动时自动建表；PostgreSQL 还会启用 pgvector
扩展并尝试创建 HNSW 向量索引（加速相似度检索）。

v1 阶段用 create_all 自动建表，简单可靠；表结构以后要演进时再用
alembic/ 目录里的迁移脚本（已备好骨架和初始迁移）。
"""

import logging
import os

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings
from .models import Base

logger = logging.getLogger("mobile-ai-qa.db")


def make_engine(settings: Settings) -> Engine:
    url = settings.database_url
    if url.startswith("sqlite"):
        # SQLite 是文件数据库，先确保它所在目录存在，免得启动报错。
        path = url.split("sqlite:///", 1)[-1]
        if path and path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):  # noqa: ANN001
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    return create_engine(url, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# 启动时建表。PostgreSQL 必须先启用 pgvector 扩展，否则 Vector 类型的
# 列建不出来；HNSW 索引建失败只警告不中断（没索引也能查，只是慢）。
def init_db(engine: Engine, settings: Settings) -> None:
    if settings.database_kind == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    if settings.database_kind == "postgresql":
        # HNSW 近似最近邻索引：切片多了以后，找最相似向量不用全表扫描。
        try:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw "
                        "ON chunks USING hnsw (embedding vector_cosine_ops)"
                    )
                )
        except Exception as exc:  # index is an optimization, not a requirement
            logger.warning("Could not create HNSW index: %s", exc)
