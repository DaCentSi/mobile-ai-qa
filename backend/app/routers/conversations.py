"""会话接口：创建/列表/查看（含消息历史）/删除聊天会话。

会话绑定一个知识库；消息历史存在服务端，换手机登录也能看到。
"""

# APIRouter 子路由；Depends 依赖注入（自动准备参数）。
from fastapi import APIRouter, Depends
# select 构造查询语句。
from sqlalchemy import select
# Session 类型标注：数据库会话。
from sqlalchemy.orm import Session

# 从上一级包的 deps 导入：归属校验、当前用户、会话与响应组装工具。
from ..deps import (
    conversation_out,
    get_current_user,
    get_db,
    get_owned_conversation,
    get_owned_kb,
    message_out,
)
# 数据模型：Conversation 会话、Message 消息、User 用户。
from ..models import Conversation, Message, User
# 创建会话的请求体结构。
from ..schemas import ConversationCreate

# 本模块路由器：统一前缀 /api/v1/conversations。
router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


# 装饰器注册接口：POST 前缀本身（路径为空串），即创建会话。
@router.post("")
# 创建会话。body 请求体，user 当前登录用户，db 数据库会话，均自动注入。
def create_conversation(
    body: ConversationCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 先校验知识库归属：不是你的知识库直接 404，防越权绑定。
    kb = get_owned_kb(db, user, body.knowledge_base_id)
    # 创建会话对象：绑定用户和知识库。
    conv = Conversation(
        owner_id=user.id,
        knowledge_base_id=kb.id,
        # or 兜底：没传标题给默认标题 New chat。
        title=body.title or "New chat",
    )
    # add 加入会话 -> commit 落库 -> refresh 读回数据库生成的 id/时间。
    db.add(conv)
    db.commit()
    db.refresh(conv)
    # 返回组装好的会话 dict。
    return conversation_out(conv)


# 列表接口：GET 前缀本身，可选按知识库过滤。
@router.get("")
def list_conversations(
    # 查询参数 knowledge_base_id：str | None = None 表示可传可不传，
    # URL 形如 /conversations?knowledge_base_id=xxx。
    knowledge_base_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 先构造基础查询：只查当前用户的会话。stmt 是 statement（查询语句）的缩写。
    stmt = select(Conversation).where(Conversation.owner_id == user.id)
    # 传了知识库 id 才加过滤条件（动态拼查询的常见写法）。
    if knowledge_base_id:
        # 过滤前先校验该知识库归属，防用别人的 kb_id 探测。
        get_owned_kb(db, user, knowledge_base_id)
        # 在原查询上再叠加一个 where 条件（SQLAlchemy 查询可链式组合）。
        stmt = stmt.where(Conversation.knowledge_base_id == knowledge_base_id)
    # db.scalars 执行查询取对象列表；order_by 按更新时间倒序（最近聊的在前）；
    # .desc() 是降序，.all() 把结果全部取成 list。
    convs = db.scalars(stmt.order_by(Conversation.updated_at.desc())).all()
    # 列表推导式把每个会话对象转成 dict，包一层 items 返回（契约约定）。
    return {"items": [conversation_out(c) for c in convs]}


# 详情接口：GET /{conversation_id}，花括号是路径参数占位符。
@router.get("/{conversation_id}")
    # conversation_id 自动从 URL 路径里提取并传进来。
def get_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 归属校验：不是你的会话 404。
    conv = get_owned_conversation(db, user, conversation_id)
    # 查该会话全部消息：where 按会话过滤，order_by 按创建时间正序，
    # 再按 id 兜底排序，保证同一时刻的消息顺序稳定。
    messages = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at, Message.id)
    ).all()
    # {**a, 'messages': [...]} 字典展开合并：会话字段 + 消息列表拼成一个 dict。
    return {**conversation_out(conv), "messages": [message_out(m) for m in messages]}


# 删除接口：DELETE /{conversation_id}。
@router.delete("/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 先归属校验，确认是你的会话才删。
    conv = get_owned_conversation(db, user, conversation_id)
    # db.delete 标记删除；关联消息靠外键级联一并删（见 models 定义）。
    db.delete(conv)
    # commit 提交后删除才真正生效。
    db.commit()
    # 返回删除成功标记。
    return {"deleted": True}
