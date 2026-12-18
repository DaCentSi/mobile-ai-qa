"""FastAPI 依赖注入与通用工具：取数据库会话、校验登录、查归属、组装响应。

归属校验原则：用户只能访问自己的知识库/文档/会话；访问别人的资源
统一返回 404（而不是 403），避免泄露"这个 id 存在"的信息。
"""

# Iterator 类型标注：表示“可迭代产出值的生成器”，下面 get_db 用 yield 产出会话。
from collections.abc import Iterator
# datetime/timezone：处理时间与时区，响应里的时间统一转成 UTC 的 ISO 字符串。
from datetime import datetime, timezone

# Depends 是 FastAPI 依赖注入的核心：声明“我需要什么”，框架自动准备好传进来；
# HTTPException 是主动抛给前端的 HTTP 错误；Request 是当前请求对象。
from fastapi import Depends, HTTPException, Request
# HTTPBearer 负责解析请求头 Authorization: Bearer <token>。
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
# func 是 SQL 聚合函数（如 count 计数），select 是构造查询语句。
from sqlalchemy import func, select
# Session 类型标注：数据库会话。
from sqlalchemy.orm import Session

# 导入配置类、数据模型、令牌解析函数（相对导入，. 表示当前包）。
from .config import Settings
from .models import Chunk, Conversation, Document, KnowledgeBase, Message, User
from .security import decode_access_token

# 全局单例：解析 Bearer 令牌。auto_error=False 表示没带令牌时不自动报错，
# 而是把 None 交给我们自己处理（这样错误信息格式可控）。
# 变量名下划线开头是约定：表示模块内部使用，外面不要直接引用。
_bearer = HTTPBearer(auto_error=False)


# 依赖函数：从 app.state 取全局配置。接口参数里写 Depends(get_settings_dep) 即可注入。
def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


# 依赖函数：为每个请求提供一个数据库会话，用完自动关闭。
def get_db(request: Request) -> Iterator[Session]:
    # with 管理会话生命周期：退出 with 块自动关闭连接，防泄漏。
    with request.app.state.session_factory() as db:
    # yield 是生成器语法：把会话“交出去”给接口用，接口执行完后
    # 代码回到这里继续走出 with 块完成关闭。这是 FastAPI 依赖的标准写法。
        yield db


# 登录校验：从 Authorization: Bearer <token> 解析用户，
# 没带令牌或令牌失效统一 401。所有业务接口都依赖它。
# 登录校验依赖：校验令牌并返回当前用户对象，失败抛 401。
# 参数 credentials/db 都由 Depends 自动注入，调用方不用手动传。
def get_current_user(
    request: Request,
    # 类型标注 HTTPAuthorizationCredentials | None：解析到的凭据或 None。
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
        # is None 判断“没有值”。注意要用 is 不是 ==，这是 Python 惯例。
    if credentials is None:
        # raise 主动抛异常：FastAPI 会捕获 HTTPException 转成对应状态码的 JSON。
        raise HTTPException(status_code=401, detail="Missing Bearer token")
        # 解析 JWT 拿到用户 id；令牌伪造/过期时 decode 返回 None。
    user_id = decode_access_token(request.app.state.settings, credentials.credentials)
        # 条件表达式：有 user_id 才查库。db.get(模型类, 主键) 是按主键查询的快捷写法。
    user = db.get(User, user_id) if user_id else None
        # 查不到用户（令牌无效或用户已被删）统一 401，不区分原因防探测。
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


# --- 归属校验：别人的资源一律 404，不泄露是否存在 ---
# 归属校验：按 id 查知识库，并确认属于当前用户，否则 404。
def get_owned_kb(db: Session, user: User, kb_id: str) -> KnowledgeBase:
    # db.get 按主键查一行，查不到返回 None。
    kb = db.get(KnowledgeBase, kb_id)
    # or 短路：不存在或不属于你，统一按“找不到”处理（防信息泄露）。
    if kb is None or kb.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return kb


# 文档归属校验：先查文档，再借知识库归属判断（文档属于知识库）。
def get_owned_document(db: Session, user: User, document_id: str) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    # 复用上面的知识库校验，校验不过会在这里抛 404，不会走到 return。
    get_owned_kb(db, user, doc.knowledge_base_id)
    return doc


# 会话归属校验：逻辑同知识库。
def get_owned_conversation(db: Session, user: User, conversation_id: str) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


# 下面一组 *_out 函数：把数据库对象转成接口契约规定的 dict（最终变 JSON）。
# 集中在这里组装，保证所有接口返回形状一致。
# --- 响应组装：把数据库对象转成接口契约里的 JSON 形状 --- ---------------------------------------------------------------
# 时间格式化小工具：datetime 转 ISO 字符串（如 2026-12-17T10:00:00+00:00）。
# 函数名前下划线表示内部工具。
def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    # 数据库里存的时间可能没时区信息（naive），补上 UTC 标记再输出，
    # 否则前端解析时不知道这是哪个时区的时间。
    if dt.tzinfo is None:
        # replace(tzinfo=...) 返回一个新对象（datetime 不可变，不能原地改）。
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


# 用户对象 -> 响应 dict。注意绝不输出 password_hash 等敏感字段。
def user_out(user: User) -> dict:
    return {"id": user.id, "email": user.email, "display_name": user.display_name}


# 知识库对象 -> 响应 dict，附带文档数和切片数两个统计值。
def kb_out(db: Session, kb: KnowledgeBase) -> dict:
    # db.scalar 执行查询并取第一个值；select(func.count(...)) 相当于 SQL 的 COUNT。
    document_count = db.scalar(
        select(func.count(Document.id)).where(Document.knowledge_base_id == kb.id)
    )
    # 同理统计该知识库下的切片总数，App 列表页要展示。
    chunk_count = db.scalar(
        select(func.count(Chunk.id)).where(Chunk.knowledge_base_id == kb.id)
    )
    return {
        "id": kb.id,
        "name": kb.name,
        "description": kb.description,
        # or 0：count 结果为 None 时兜底成 0，避免前端拿到 null。
        "document_count": document_count or 0,
        "chunk_count": chunk_count or 0,
        "created_at": _iso(kb.created_at),
        "updated_at": _iso(kb.updated_at),
    }


# 文档对象 -> 响应 dict，含入库状态 status 和错误信息 error。
def document_out(doc: Document) -> dict:
    return {
        "id": doc.id,
        "knowledge_base_id": doc.knowledge_base_id,
        "filename": doc.filename,
        "content_type": doc.content_type,
        "size_bytes": doc.size_bytes,
        "status": doc.status,
        "chunk_count": doc.chunk_count,
        "error": doc.error,
        "created_at": _iso(doc.created_at),
    }


# 会话对象 -> 响应 dict。
def conversation_out(conv: Conversation) -> dict:
    return {
        "id": conv.id,
        "knowledge_base_id": conv.knowledge_base_id,
        "title": conv.title,
        "created_at": _iso(conv.created_at),
        "updated_at": _iso(conv.updated_at),
    }


# 消息对象 -> 响应 dict，sources 是引用来源列表。
def message_out(msg: Message) -> dict:
    return {
        "id": msg.id,
        "role": msg.role,
        "content": msg.content,
        # sources 可能为 None（用户消息没有引用），兜底成空列表 []。
        "sources": msg.sources or [],
        "created_at": _iso(msg.created_at),
    }
