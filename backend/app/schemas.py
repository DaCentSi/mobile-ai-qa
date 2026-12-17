"""接口请求体的数据结构定义（Pydantic）。

FastAPI 会按这里的定义自动校验请求参数：类型不对、必填缺失、
超长都会直接返回 422，不用在每个接口里手写校验。
字段与 docs/API.md 的接口契约一一对应。
"""

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=120)


class LoginRequest(BaseModel):
    email: str
    password: str


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class ConversationCreate(BaseModel):
    knowledge_base_id: str
    title: str | None = Field(default=None, max_length=200)


class ChatRequest(BaseModel):
    knowledge_base_id: str
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=8000)
