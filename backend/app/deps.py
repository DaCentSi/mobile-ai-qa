"""FastAPI 依赖注入与通用工具：取数据库会话、校验登录、查归属、组装响应。

归属校验原则：用户只能访问自己的知识库/文档/会话；访问别人的资源
统一返回 404（而不是 403），避免泄露"这个 id 存在"的信息。
"""

from collections.abc import Iterator
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import Settings
from .models import Chunk, Conversation, Document, KnowledgeBase, Message, User
from .security import decode_access_token

_bearer = HTTPBearer(auto_error=False)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as db:
        yield db


# 登录校验：从 Authorization: Bearer <token> 解析用户，
# 没带令牌或令牌失效统一 401。所有业务接口都依赖它。
def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    user_id = decode_access_token(request.app.state.settings, credentials.credentials)
    user = db.get(User, user_id) if user_id else None
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


# --- 归属校验：别人的资源一律 404，不泄露是否存在 ---
def get_owned_kb(db: Session, user: User, kb_id: str) -> KnowledgeBase:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None or kb.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return kb


def get_owned_document(db: Session, user: User, document_id: str) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    get_owned_kb(db, user, doc.knowledge_base_id)
    return doc


def get_owned_conversation(db: Session, user: User, conversation_id: str) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


# --- 响应组装：把数据库对象转成接口契约里的 JSON 形状 --- ---------------------------------------------------------------
def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def user_out(user: User) -> dict:
    return {"id": user.id, "email": user.email, "display_name": user.display_name}


def kb_out(db: Session, kb: KnowledgeBase) -> dict:
    document_count = db.scalar(
        select(func.count(Document.id)).where(Document.knowledge_base_id == kb.id)
    )
    chunk_count = db.scalar(
        select(func.count(Chunk.id)).where(Chunk.knowledge_base_id == kb.id)
    )
    return {
        "id": kb.id,
        "name": kb.name,
        "description": kb.description,
        "document_count": document_count or 0,
        "chunk_count": chunk_count or 0,
        "created_at": _iso(kb.created_at),
        "updated_at": _iso(kb.updated_at),
    }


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


def conversation_out(conv: Conversation) -> dict:
    return {
        "id": conv.id,
        "knowledge_base_id": conv.knowledge_base_id,
        "title": conv.title,
        "created_at": _iso(conv.created_at),
        "updated_at": _iso(conv.updated_at),
    }


def message_out(msg: Message) -> dict:
    return {
        "id": msg.id,
        "role": msg.role,
        "content": msg.content,
        "sources": msg.sources or [],
        "created_at": _iso(msg.created_at),
    }
