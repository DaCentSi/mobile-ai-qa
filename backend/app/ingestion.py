"""入库流水线（ingestion）：上传后的文档在这里被加工成可检索的切片。

流程：读原件 -> 解析成文本 -> 切片 -> 批量向量化 -> 切片+向量存库，
同时更新文档状态 pending -> processing -> ready / failed。
这是耗时操作，绝不能堵在上传请求里，所以有三种运行方式：
lite 模式用 FastAPI BackgroundTasks 在进程内后台跑；
完整模式投递到 Celery 队列由独立 worker 进程跑（可横向扩容）；
seed 脚本直接同步调用。

为什么入库要异步？
解析一份大 PDF + 逐段调用向量化接口可能要几十秒。
如果堵在上传请求里，App 会一直转圈甚至超时。
所以上传接口只做"收文件、建记录、标 pending"就立刻返回，
真正的加工在后台慢慢跑，App 轮询状态看进度——
类比移动端把耗时任务丢到后台线程/WorkManager，UI 不卡。
"""

# logging：标准库日志模块，记录入库成功/失败，排查问题靠它
# （比 print 正规：带时间、级别，可配置输出到文件）。
import logging

# delete：SQLAlchemy 的删除语句构造器（重新入库前清旧切片用）。
from sqlalchemy import delete
# Session 是数据库会话类型；sessionmaker 是"会话工厂"类型，
# 调用它能新建一个会话（后台任务里不能复用请求里的会话，要自建）。
from sqlalchemy.orm import Session, sessionmaker

# storage 模块：读写原始文件（本地磁盘或 MinIO，见 storage.py）。
# from. import storage 是导入整个模块，用 storage.函数名 调用。
from . import storage
# 切片函数：逐页文本 -> 切片列表。
from .chunking import chunk_pages
# 项目配置类型。
from .config import Settings
# 向量化工厂。
from .embeddings import build_embedder
# 切片表、文档表模型。
from .models import Chunk, Document
# 文档解析函数：文件字节 -> 逐页文本。
from .parsing import parse_document

# 创建本模块专属的日志记录器，名字带层级方便过滤。
logger = logging.getLogger("mobile-ai-qa.ingestion")


# 入库主函数（同步）。任何一步失败都把文档标 failed 并记录错误原因，
# App 轮询列表时能看到失败原因，而不是永远卡在 processing。
# 参数：session_factory 会话工厂、settings 配置、document_id 文档 id。
# 返回 None（结果通过数据库里的文档状态体现）。
def ingest_document(
    session_factory: sessionmaker[Session], settings: Settings, document_id: str
) -> None:
    # with 语句新建数据库会话，用完自动关闭（释放连接）。
    with session_factory() as db:
        # 按主键查文档；db.get(模型类, id) 是 SQLAlchemy 的快捷查法。
        doc = db.get(Document, document_id)
        # 文档已被删除等情况：记一条警告日志就返回，不抛错。
        if doc is None:
            # %s 是日志占位符，后面参数填进去（比 f-string 省性能）。
            logger.warning("ingest: document %s not found", document_id)
            return
        # 状态改为处理中，清空上次的错误信息。
        doc.status = "processing"
        doc.error = None
        # commit 提交事务：把上面的修改真正写进数据库。
        # 不 commit 的话改动只在内存里，别的请求看不到。
        db.commit()
        # try 包住整个加工流程，任何一步抛异常都走 except 标 failed。
        try:
            # 第 1 步：按 storage_key 读回原始文件字节。
            data = storage.read_file(settings, doc.storage_key)
            # 第 2 步：解析成逐页文本 [(页码, 文本),...]。
            pages = parse_document(data, doc.filename)
            # 第 3 步：切片（大小/重叠从配置读，默认 900/120 字）。
            chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
            # 切不出任何文本（空文档）视为失败，抛错走 except。
            if not chunks:
                raise ValueError("No text could be extracted from the document")
            # 第 4 步：批量向量化。列表推导式取出每个切片的文字，
            # 一次调用得到等长的向量列表（顺序一一对应）。
            embedder = build_embedder(settings)
            vectors = embedder.embed_texts([c.content for c in chunks])

            # 先删旧切片再写新的：重复入库结果一致（幂等），不会越积越多。
            # delete(Chunk).where(...) 生成 DELETE 语句，db.execute 执行。
            db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
            # 批量插入新切片：add_all 接受一个可迭代对象。
            # 这里用生成器表达式逐个构造 Chunk 对象：
            # enumerate(zip(chunks, vectors)) 同时给出序号 i 和
            # (切片, 向量) 配对，保证文字和向量对齐。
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
            # 状态改为就绪，记录切片数，清空错误。
            doc.status = "ready"
            doc.chunk_count = len(chunks)
            doc.error = None
            # 一次提交：删旧+写新+状态更新要么全成功要么全回滚（事务原子性）。
            db.commit()
            # 记录成功日志：文件名和切片数。
            logger.info("ingested %s: %d chunks", doc.filename, len(chunks))
        except Exception as exc:
            # 出错先回滚未提交的改动，避免数据库留半成品数据。
            db.rollback()
            # 重新查一遍文档（回滚后之前那个 doc 对象状态不可靠）。
            doc = db.get(Document, document_id)
            # 文档还在就标失败并存错误原因（截断到 1000 字防超长）。
            if doc is not None:
                doc.status = "failed"
                doc.error = str(exc)[:1000]
                doc.chunk_count = 0
                db.commit()
            # logger.exception 会连同完整堆栈一起记录，方便定位哪一步挂的。
            logger.exception("ingestion failed for %s", document_id)
