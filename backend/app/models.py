"""数据库表结构定义（SQLAlchemy ORM 模型）。

在 RAG 流水线中的位置：数据层。六张表的关系：
用户 User -> 知识库 KnowledgeBase -> 文档 Document -> 切片 Chunk；
用户 -> 会话 Conversation -> 消息 Message（消息里存引用来源 sources）。

关键设计：Chunk.embedding 是向量列。PostgreSQL 上用 pgvector 的
Vector(1024) 类型（可建 HNSW 索引做快速近似检索）；SQLite 上自动
降级为 JSON 存浮点数组（lite 模式免 Docker，检索时在 Python 里算余弦）。
同一份代码两种数据库都能跑，靠的就是 with_variant。

什么是 ORM？
ORM（Object-Relational Mapping，对象关系映射）就是"用 Python 类代表
数据库表、用类的属性代表表的列、用对象代表一行数据"的翻译层。
不用它的话，你要手写 SQL 语句（CREATE TABLE... / INSERT...）；
用了 SQLAlchemy，你只需要定义下面这些类，框架会自动生成 SQL。
类比移动端：它相当于 Android 的 Room / Flutter 的 Drift。

这个文件不"运行"任何流程，它只是"图纸"：
别的模块 import 这些类，用它们往数据库里存数据、查数据。
真正建表发生在 app/db.py 启动时（create_all）。
"""

# uuid：Python 标准库，生成全局唯一 ID（类似移动端用的 UUID）。
import uuid
# datetime/timezone：标准库的日期时间类型；timezone.utc 表示世界协调时，
# 数据库里统一存 UTC 时间，展示时再换算成本地时间，避免时区混乱。
from datetime import datetime, timezone

# Vector：pgvector 扩展提供的向量列类型，让 PostgreSQL 能存向量、
# 能算向量之间的距离、能建 HNSW 索引加速"找最相似向量"。
from pgvector.sqlalchemy import Vector
# 下面这些是 SQLAlchemy 提供的列类型和约束：
# JSON=存 JSON 数据；DateTime=时间；ForeignKey=外键（指向另一张表的 id）；
# Integer=整数；String=定长字符串；Text=长文本。
from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
# DeclarativeBase：所有模型类的共同父类；
# Mapped/mapped_column：声明"这个属性对应数据库的一列"及其类型；
# relationship：声明表与表之间的关联，方便用 kb.documents 这种写法取数据。
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# 从同包（app 文件夹）的 config.py 导入读取配置的函数。
# 前面的点 "." 表示"当前包内"，是 Python 相对导入的写法。
from .config import get_settings

# 向量维度：每个切片的向量有多少个数字，默认 1024。
# 必须和 Embedding 模型输出的维度一致，否则存不进去（见 embeddings.py）。
EMBEDDING_DIM = get_settings().embedding_dim


# 生成一个 32 位十六进制字符串作为主键 id（如 "9f3a..."）。
# 用它做 id 而不用自增整数：多机部署时不会撞号，也不暴露数据总量。
# 函数名前的下划线表示"内部小工具"，约定不给外部模块用。
# "-> str" 是类型标注：声明这个函数返回字符串（不强制，但方便阅读和检查）。
def _uuid() -> str:
    # uuid4() 生成随机 UUID；.hex 取它的十六进制字符串形式（无连字符）。
    return uuid.uuid4().hex


# 返回当前 UTC 时间。给 created_at 等字段做默认值用。
def _now() -> datetime:
    # datetime.now(timezone.utc) = 现在的时刻（带 UTC 时区信息）。
    return datetime.now(timezone.utc)


# 所有模型类的基类。SQLAlchemy 靠它收集"一共有哪几张表"。
# 类体里 pass 表示"什么都不写"（Python 语法不允许空类体，pass 是占位符）。
class Base(DeclarativeBase):
    pass


# 用户表：一行 = 一个注册用户。
class User(Base):
    # __tablename__ 指定数据库里真实的表名（不写的话默认用类名小写）。
    __tablename__ = "users"

    # 主键 id：String(32) 最多 32 字符；primary_key=True 表示主键；
    # default=_uuid 表示新建用户时自动调用 _uuid() 生成 id（注意不带括号，
    # 传的是函数本身，SQLAlchemy 会在插入时调用它）。
    # Mapped[str] 是类型标注：这个属性在 Python 里是字符串类型。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # 邮箱：unique=True 数据库层面禁止重复（防重复注册）；
    # index=True 建索引，让"按邮箱查用户"（登录时）更快。
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # 密码哈希值（不是明文密码！哈希是单向的，见 security.py）。
    password_hash: Mapped[str] = mapped_column(String(255))
    # 显示名，默认空字符串。
    display_name: Mapped[str] = mapped_column(String(120), default="")
    # 创建时间：DateTime(timezone=True) 存带时区的时间；default=_now 自动填。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# 知识库表：一行 = 一个知识库（如「IoT 设备运维知识库」）。
class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # 所属用户 id：ForeignKey("users.id") 表示它指向 users 表的 id 列；
    # ondelete="CASCADE" 表示用户被删时，其知识库自动跟着删（级联删除）；
    # index=True 让"查某用户的所有知识库"更快。
    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # 知识库名称。
    name: Mapped[str] = mapped_column(String(200))
    # 知识库描述，长文本，默认空。
    description: Mapped[str] = mapped_column(Text, default="")
    # 创建时间。
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    # 更新时间：onupdate=_now 表示每次修改这一行时自动刷新为当前时间。
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    # 关联属性（不是数据库列）：kb.documents 直接拿到该知识库下所有文档。
    # back_populates="knowledge_base" 与 Document.knowledge_base 互相对应；
    # cascade="all, delete-orphan" 表示删知识库时连同其文档一起删。
    # Mapped[list["Document"]] 中引号是因为 Document 类还没定义（向前引用）。
    documents: Mapped[list["Document"]] = relationship(
        back_populates="knowledge_base", cascade="all, delete-orphan"
    )


# 文档表：一行 = 用户上传的一份文件（PDF/Word/MD/TXT）。
class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # 所属知识库 id，级联删除同上。
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    # 原始文件名，如「蓝牙故障手册.pdf」。
    filename: Mapped[str] = mapped_column(String(500))
    # 文件的 MIME 类型，如 application/pdf。
    content_type: Mapped[str] = mapped_column(String(200), default="")
    # 文件大小（字节）。
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    # 文档入库状态：pending 待处理 | processing 处理中 | ready 就绪 | failed 失败
    # App 靠轮询这个字段显示"处理中/已就绪"；index 加速按状态查询。
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # 这份文档被切成了多少个切片（入库完成后填）。
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    # 失败原因；Mapped[str | None] 表示可以是字符串或 None（空）；
    # nullable=True 允许数据库里这一列为空。
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 原始文件在存储里的位置标识（本地磁盘路径或 MinIO 对象键，见 storage.py）。
    storage_key: Mapped[str] = mapped_column(String(1000), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    # 反向关联：doc.knowledge_base 拿到所属知识库对象。
    knowledge_base: Mapped[KnowledgeBase] = relationship(back_populates="documents")
    # doc.chunks 拿到该文档的全部切片；删文档时切片一起删。
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


# 切片表：一行 = 文档切出来的一小段文字 + 它的向量。这是检索的最小单位。
class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # 所属文档 id。
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    # 冗余存一份知识库 id：检索时按知识库过滤不用再联表，快且简单。
    # （冗余 = 同一份信息存两处，用空间换查询速度，常见工程取舍。）
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    # 切片在文档中的顺序号（第 0、1、2... 段）。
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    # 切片的文字内容本身（回答时喂给大模型的资料原文）。
    content: Mapped[str] = mapped_column(Text)
    # 来源页码（PDF 才有；MD/TXT 为 None）。引用溯源显示"第 X 页"靠它。
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 向量列：这段文字的"语义坐标"，1024 个浮点数。
    # PostgreSQL 用 pgvector 的 Vector 类型（能建索引、能算距离）；
    # with_variant(JSON, "sqlite") 表示在 SQLite 上改用 JSON 存数组，
    # 这样 lite 模式不用装 PostgreSQL 也能跑。
    embedding: Mapped[list[float]] = mapped_column(
        Vector(EMBEDDING_DIM).with_variant(JSON, "sqlite")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    # 反向关联：chunk.document 拿到所属文档（取文件名做引用展示）。
    document: Mapped[Document] = relationship(back_populates="chunks")


# 会话表：一行 = 一次多轮对话（绑定某个知识库）。
class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # 会话所属用户。
    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # 这个会话在哪个知识库里问答。
    knowledge_base_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    # 会话标题（默认 New chat，实际会用首个问题生成，见 chat 路由）。
    title: Mapped[str] = mapped_column(String(200), default="New chat")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    # conv.messages 拿到全部消息；删会话时消息一起删。
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


# 消息表：一行 = 一条用户提问或一条 AI 回答。
class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    # 所属会话 id。
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    # 角色：user（用户问的）| assistant（AI 答的）。
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    # 消息正文。
    content: Mapped[str] = mapped_column(Text)
    # 引用来源列表（JSON 数组）：AI 回答引用了哪些切片（文件名/页码/分数）。
    # default=list 表示默认空列表（同样传函数本身，每行新建一个空列表，
    # 避免所有行共享同一个列表对象——Python 经典坑）。
    sources: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    # 反向关联：msg.conversation 拿到所属会话。
    conversation: Mapped[Conversation] = relationship(back_populates="messages")
