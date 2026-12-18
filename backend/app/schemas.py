"""接口请求体的数据结构定义（Pydantic）。

FastAPI 会按这里的定义自动校验请求参数：类型不对、必填缺失、
超长都会直接返回 422，不用在每个接口里手写校验。
字段与 docs/API.md 的接口契约一一对应。
"""

# BaseModel 是 Pydantic 模型基类：子类声明字段后自动获得校验能力；
# Field 用于给字段加约束（长度、范围、默认值）。
from pydantic import BaseModel, Field


# 注册请求体：App POST /auth/register 时发的 JSON 按这个结构校验。
class RegisterRequest(BaseModel):
    # 字段写法“名字: 类型 = 约束”。email 长度 3~255，不合规 FastAPI 直接回 422。
    email: str = Field(min_length=3, max_length=255)
    # 密码至少 6 位、至多 128 位（防超长输入攻击）。
    password: str = Field(min_length=6, max_length=128)
    # default='' 表示可不传，默认空字符串（后面会用邮箱前缀兜底昵称）。
    display_name: str = Field(default="", max_length=120)


# 登录请求体：只有邮箱和密码，无额外约束（校验交给登录逻辑）。
class LoginRequest(BaseModel):
    email: str
    password: str


# 创建知识库请求体。
class KnowledgeBaseCreate(BaseModel):
    # 名称必填且非空（min_length=1），最长 200。
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


# 检索调试请求体：直接查知识库里最相关的切片（不经大模型）。
class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    # top_k 返回条数：默认 5，ge=大于等于 1，le=小于等于 20，防一次查太多。
    top_k: int = Field(default=5, ge=1, le=20)


# 创建会话请求体。
class ConversationCreate(BaseModel):
    knowledge_base_id: str
    # str | None 表示可传字符串或不传（None）；标题不传时服务端给默认标题。
    title: str | None = Field(default=None, max_length=200)


# 提问请求体：流式问答接口的入参。
class ChatRequest(BaseModel):
    knowledge_base_id: str
    # conversation_id 不传 = 新开一个会话；传了 = 在已有会话里追问。
    conversation_id: str | None = None
    # 问题最长 8000 字，防止超长输入把大模型上下文撑爆。
    message: str = Field(min_length=1, max_length=8000)
