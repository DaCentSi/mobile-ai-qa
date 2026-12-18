"""数据库连接与建表。

在 RAG 流水线中的位置：数据层入口。负责根据 DATABASE_URL 创建引擎
（SQLite 或 PostgreSQL），启动时自动建表；PostgreSQL 还会启用 pgvector
扩展并尝试创建 HNSW 向量索引（加速相似度检索）。

v1 阶段用 create_all 自动建表，简单可靠；表结构以后要演进时再用
alembic/ 目录里的迁移脚本（已备好骨架和初始迁移）。
"""

# logging：打日志（见 main.py 说明）。
import logging
# os：标准库，处理文件路径、建目录等操作系统相关操作。
import os

# SQLAlchemy 是 Python 最主流的 ORM：用 Python 类/对象操作数据库，
# 不用手写 SQL。create_engine 建连接池，text() 用于执行原生 SQL，
# event 用于监听连接事件（下面给 SQLite 开外键约束就靠它）。
from sqlalchemy import create_engine, event, text
# Engine 类型仅用于类型标注，让读代码的人知道参数是什么。
from sqlalchemy.engine import Engine
# Session 是一次数据库会话（类似一次事务上下文）；sessionmaker 是造 Session 的工厂。
from sqlalchemy.orm import Session, sessionmaker

# 相对导入本包的配置类和数据模型基类。
from .config import Settings
from .models import Base

# 给本模块起个日志名字，日志里能看出是哪块出的问题。
logger = logging.getLogger("mobile-ai-qa.db")


# 根据配置创建数据库引擎。参数 settings 是全局配置，返回 Engine 连接池。
def make_engine(settings: Settings) -> Engine:
    url = settings.database_url
    # startswith 判断连接串前缀，区分 SQLite 还是 PostgreSQL。
    if url.startswith("sqlite"):
        # SQLite 是文件数据库，先确保它所在目录存在，免得启动报错。
        # split('sqlite:///', 1)[-1]：按分隔符切一次取最后一截，即文件路径。
        # [-1] 是 Python 的负索引，表示取最后一个元素。
        path = url.split("sqlite:///", 1)[-1]
        # :memory: 是内存数据库（测试用），没有真实文件，不用建目录。
        if path and path != ":memory:":
            # abspath 转绝对路径，dirname 取所在目录，避免相对路径歧义。
            parent = os.path.dirname(os.path.abspath(path))
            # makedirs 递归建目录，exist_ok=True 表示目录已存在也不报错。
            os.makedirs(parent, exist_ok=True)
        # check_same_thread=False：允许 SQLite 连接跨线程使用。
        # FastAPI 是多线程处理请求的，不关掉这个检查会报错。
        engine = create_engine(url, connect_args={"check_same_thread": False})

        # 装饰器注册事件监听：每次新建数据库连接时自动执行下面函数。
        @event.listens_for(engine, "connect")
        # 回调函数：参数是底层连接和记录对象（下划线开头表示用不到）。
        def _fk_on(dbapi_conn, _record):  # noqa: ANN001
            cursor = dbapi_conn.cursor()
            # SQLite 默认不开外键约束，必须手动 PRAGMA 打开，
            # 否则删知识库时关联的文档/切片不会级联删除，会留垃圾数据。
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    # PostgreSQL 分支：pool_pre_ping=True 表示每次取连接先探活，
    # 避免拿到已被服务端断开的死连接导致偶发报错。
    return create_engine(url, pool_pre_ping=True)


# 造 Session 工厂：之后每次请求调 factory() 拿到一个新会话。
# 语法点：sessionmaker[Session] 是泛型标注，表示“产出 Session 的工厂”。
def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    # autoflush=False：不自动把改动刷进数据库，时机由代码显式控制；
    # expire_on_commit=False：提交后对象属性仍可读（接口组装响应时还要用）。
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# 启动时建表。PostgreSQL 必须先启用 pgvector 扩展，否则 Vector 类型的
# 列建不出来；HNSW 索引建失败只警告不中断（没索引也能查，只是慢）。
# 启动初始化：建扩展、建表、建向量索引。无返回值。
def init_db(engine: Engine, settings: Settings) -> None:
    if settings.database_kind == "postgresql":
        # with 语句：进入时开启事务，退出自动提交/回滚并关连接，防忘记关闭。
        # engine.begin() 就是“开一个事务块”。
        with engine.begin() as conn:
            # 启用 pgvector 扩展（已启用则跳过），之后才能用 vector 类型存向量。
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    # 按 models.py 里定义的类自动建表（表已存在则跳过，不会删数据）。
    Base.metadata.create_all(engine)
    if settings.database_kind == "postgresql":
        # HNSW 近似最近邻索引：切片多了以后，找最相似向量不用全表扫描。
        # try/except：索引建失败只警告不崩溃，因为没索引功能照样可用。
        try:
            with engine.begin() as conn:
                conn.execute(
                    # 原生 SQL 建 HNSW 索引，vector_cosine_ops 表示按余弦距离检索。
                    # 相邻字符串字面量会自动拼接，这是 Python 的隐式拼接语法。
                    text(
                        "CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw "
                        "ON chunks USING hnsw (embedding vector_cosine_ops)"
                    )
                )
        # except Exception as exc：捕获异常并把它命名为 exc 方便打日志。
        except Exception as exc:  # index is an optimization, not a requirement
            # %s 是日志占位符，后面的参数会填进去（比 f-string 更适合日志）。
            logger.warning("Could not create HNSW index: %s", exc)
