"""全局配置中心：所有可调参数都从环境变量 / backend/.env 读取。

在 RAG 流水线中的位置：最外层。LLM、Embedding、数据库、Redis、MinIO
用哪家、连哪里，全部在这里配置，业务代码里不写死任何厂商信息。
这样换模型（DeepSeek -> 通义 -> OpenAI）只改 .env，不改代码。

小白须知：不填任何 API Key 也能跑——LLM 和 Embedding 会自动切换到
内置 Mock（模拟）实现，整条链路离线可验证，零成本。填了 Key 才走真实模型。
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- 大模型 LLM：负责根据资料生成回答 ------------------------------------------
    # "auto"：填了 AI_API_KEY 就用真实模型，没填自动用 Mock（离线模拟）。
    ai_provider: str = "auto"
    ai_api_key: str = ""
    ai_base_url: str = "https://api.deepseek.com/v1"
    ai_model: str = "deepseek-chat"
    ai_timeout_seconds: float = 120.0

    # --- Embedding 向量化：负责把文本变成向量（和 LLM 是两个不同的模型） ---------------------------------------------------------
    embedding_provider: str = "auto"  # auto | mock | openai_compatible
    embedding_api_key: str = ""
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_model: str = "text-embedding-v4"
    embedding_dim: int = 1024  # must match the pgvector column dimension
    embedding_batch_size: int = 10

    # --- 数据库 / 任务队列 / 文件存储 ----------------------------------------
    # lite 模式（默认）：SQLite 单文件数据库，不需要 Docker。
    # 完整模式：postgresql+psycopg://用户:密码@postgres:5432/mobile_ai_qa
    database_url: str = "sqlite:///./data/app.db"
    # 留空 = 入库在本进程后台跑（lite）；填了 = 投递 Celery 队列（完整模式）。
    redis_url: str = ""
    upload_dir: str = "data/uploads"
    # MinIO/S3 对象存储。留空 = 文档原件存本地磁盘。
    s3_endpoint: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "mobile-ai-qa"
    s3_region: str = "us-east-1"

    # --- 登录鉴权 ----------------------------------------------------------------
    jwt_secret: str = "dev-only-change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7

    # --- RAG 调参（切片大小、检索条数、相关性门槛） ------------------------------------------------------------
    chunk_size: int = 900  # characters (~500-800 tokens for CJK text)
    chunk_overlap: int = 120
    retrieval_top_k: int = 5
    # 切片算作「相关来源」的最低混合分数。不同 Embedding 模型分数分布不同，
    # 换模型后要重新调；Mock 向量的分数整体比真实模型低。
    retrieval_score_threshold: float = 0.10
    history_limit: int = 6  # past messages included in the chat prompt
    max_upload_mb: int = 20

    cors_origins: str = "*"  # comma-separated; tighten in production

    @property
    def use_mock_llm(self) -> bool:
        if self.ai_provider == "mock":
            return True
        if self.ai_provider == "openai_compatible":
            return False
        return not self.ai_api_key

    @property
    def effective_embedding_api_key(self) -> str:
        if self.embedding_api_key:
            return self.embedding_api_key
        # 只有 LLM 和 Embedding 指向同一家服务时才复用同一个 Key，
        # 否则会把 DeepSeek 的 Key 发给通义导致报错。
        if self.embedding_base_url.rstrip("/") == self.ai_base_url.rstrip("/"):
            return self.ai_api_key
        return ""

    @property
    def use_mock_embedding(self) -> bool:
        if self.embedding_provider == "mock":
            return True
        if self.embedding_provider == "openai_compatible":
            return False
        return not self.effective_embedding_api_key

    @property
    def database_kind(self) -> str:
        return "postgresql" if self.database_url.startswith("postgresql") else "sqlite"


@lru_cache
def get_settings() -> Settings:
    return Settings()
