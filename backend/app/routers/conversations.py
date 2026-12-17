"""会话接口：创建/列表/查看（含消息历史）/删除聊天会话。

会话绑定一个知识库；消息历史存在服务端，换手机登录也能看到。
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import (
    conversation_out,
    get_current_user,
    get_db,
    get_owned_conversation,
    get_owned_kb,
    message_out,
)
from ..models import Conversation, Message, User
from ..schemas import ConversationCreate

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


@router.post("")
def create_conversation(
    body: ConversationCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = get_owned_kb(db, user, body.knowledge_base_id)
    conv = Conversation(
        owner_id=user.id,
        knowledge_base_id=kb.id,
        title=body.title or "New chat",
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conversation_out(conv)


@router.get("")
def list_conversations(
    knowledge_base_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Conversation).where(Conversation.owner_id == user.id)
    if knowledge_base_id:
        get_owned_kb(db, user, knowledge_base_id)
        stmt = stmt.where(Conversation.knowledge_base_id == knowledge_base_id)
    convs = db.scalars(stmt.order_by(Conversation.updated_at.desc())).all()
    return {"items": [conversation_out(c) for c in convs]}


@router.get("/{conversation_id}")
def get_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = get_owned_conversation(db, user, conversation_id)
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at, Message.id)
    ).all()
    return {**conversation_out(conv), "messages": [message_out(m) for m in messages]}


@router.delete("/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = get_owned_conversation(db, user, conversation_id)
    db.delete(conv)
    db.commit()
    return {"deleted": True}
