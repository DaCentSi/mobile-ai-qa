"""后端程序入口：组装 FastAPI 应用、挂载各路由、提供 /health 健康检查。

运行方式：uvicorn app.main:app --port 8000
两种模式共用同一份代码，区别全在 .env 配置：
- lite 模式（默认）：SQLite + 进程内入库 + Mock 模型，零基础设施；
- 完整模式：PostgreSQL/pgvector + Redis/Celery + MinIO（docker-compose）。
接口契约见仓库根目录 docs/API.md。
"""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings, get_settings
from .db import init_db, make_engine, make_session_factory
from .embeddings import build_embedder
from .llm_client import build_llm
from .routers import auth, chat, conversations, knowledge_bases

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings)
    init_db(engine, settings)

    app = FastAPI(title="Mobile AI Knowledge-Base Q&A API", version="1.0.0")
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "model": build_llm(settings).name,
            "embedding_model": build_embedder(settings).name,
            "mock": settings.use_mock_llm or settings.use_mock_embedding,
            "database": settings.database_kind,
        }

    app.include_router(auth.router)
    app.include_router(knowledge_bases.router)
    app.include_router(conversations.router)
    app.include_router(chat.router)
    return app


app = create_app()
