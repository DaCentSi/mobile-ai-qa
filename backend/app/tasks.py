"""Celery 异步任务入口（完整 Docker 模式专用）。

文档入库是耗时任务：完整模式下上传接口只把任务投递到 Redis 队列，
由独立的 worker 进程（docker-compose 里的 worker 服务）慢慢处理，
API 进程不被堵住，worker 还可以多开几个并行处理。
lite 模式不用它，入库走 BackgroundTasks。
启动 worker：celery -A app.tasks worker --loglevel=info
"""

from celery import Celery

from .config import get_settings
from .db import init_db, make_engine, make_session_factory
from .ingestion import ingest_document

settings = get_settings()
celery_app = Celery(
    "mobile_ai_qa",
    broker=settings.redis_url or "redis://localhost:6379/0",
    backend=settings.redis_url or "redis://localhost:6379/0",
)
celery_app.conf.task_serializer = "json"
celery_app.conf.accept_content = ["json"]


@celery_app.task(name="ingest_document")
def ingest_document_task(document_id: str) -> None:
    engine = make_engine(settings)
    init_db(engine, settings)
    ingest_document(make_session_factory(engine), settings, document_id)
