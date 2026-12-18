"""Celery 异步任务入口（完整 Docker 模式专用）。

文档入库是耗时任务：完整模式下上传接口只把任务投递到 Redis 队列，
由独立的 worker 进程（docker-compose 里的 worker 服务）慢慢处理，
API 进程不被堵住，worker 还可以多开几个并行处理。
lite 模式不用它，入库走 BackgroundTasks。
启动 worker：celery -A app.tasks worker --loglevel=info
"""

# Celery 是分布式任务队列框架：把耗时任务发到 Redis，由 worker 进程异步执行。
from celery import Celery

# 相对导入：配置、数据库初始化、真正的入库函数。
from .config import get_settings
from .db import init_db, make_engine, make_session_factory
from .ingestion import ingest_document

# 模块加载时读一次配置（worker 进程启动时执行到这里）。
settings = get_settings()
# 创建 Celery 应用：broker 是任务队列地址（Redis），backend 存任务结果。
celery_app = Celery(
    "mobile_ai_qa",
    # or 兜底：没配 REDIS_URL 时默认连本机 Redis（仅完整模式才会真用到）。
    broker=settings.redis_url or "redis://localhost:6379/0",
    backend=settings.redis_url or "redis://localhost:6379/0",
)
    # 任务参数用 JSON 序列化：只传 document_id 这种简单数据，安全且跨语言。
celery_app.conf.task_serializer = "json"
    # 只接受 JSON 格式的任务，拒绝 pickle 等不安全序列化（防远程代码执行）。
celery_app.conf.accept_content = ["json"]


# 装饰器把普通函数注册成 Celery 任务，name 是任务名，投递时按名找它。
@celery_app.task(name="ingest_document")
# 入库任务：参数只有文档 id，具体数据去数据库里查（队列里不放大对象）。
def ingest_document_task(document_id: str) -> None:
    # worker 是独立进程，要自己建数据库引擎（不能共用 API 进程的）。
    engine = make_engine(settings)
    # 确保表存在（幂等），避免 worker 比 API 先启动时表还没建。
    init_db(engine, settings)
    # 调用真正的入库流水线：解析->切片->向量化->存库，状态回写文档行。
    ingest_document(make_session_factory(engine), settings, document_id)
