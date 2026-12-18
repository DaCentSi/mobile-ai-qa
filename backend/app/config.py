"""全局配置中心：所有可调参数都从环境变量 / backend/.env 读取。

在 RAG 流水线中的位置：最外层。LLM、Embedding、数据库、Redis、MinIO
用哪家、连哪里，全部在这里配置，业务代码里不写死任何厂商信息。
这样换模型（DeepSeek -> 通义 -> OpenAI）只改 .env，不改代码。

小白须知：不填任何 API Key 也能跑——LLM 和 Embedding 会自动切换到
内置 Mock（模拟）实现，整条链路离线可验证，零成本。填了 Key 才走真实模型。
"""

# lru_cache 是标准库的缓存装饰器：函数结果算一次就记住，下次直接返回（见文件末尾）。
from functools import lru_cache

# pydantic-settings：把环境变量/.env 文件自动读进一个带类型校验的配置类，
# 字段写错类型（如把数字填成文字）启动时就会报错，而不是运行时才崩。
from pydantic_settings import BaseSettings, SettingsConfigDict


# 配置类：继承 BaseSettings 后，类属性自动对应环境变量（大写形式），
# 例如 ai_api_key 对应 .env 里的 AI_API_KEY，没填就用这里的默认值。
class Settings(BaseSettings):
    # model_config 是 pydantic 的固定写法：从 .env 读配置，多余的变量忽略不报错。
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- 大模型 LLM：负责根据资料生成回答 ------------------------------------------
    # "auto"：填了 AI_API_KEY 就用真实模型，没填自动用 Mock（离线模拟）。
    ai_provider: str = "auto"
    # 字段写法“名字: 类型 = 默认值”。str=字符串，float=小数，int=整数。
    ai_api_key: str = ""
    ai_base_url: str = "https://api.deepseek.com/v1"
    ai_model: str = "deepseek-chat"
    ai_timeout_seconds: float = 120.0

    # 注意：Embedding（向量化）和 LLM（生成回答）是两个不同模型、两把 Key，
    # 新手最容易混。检索靠 Embedding，答题靠 LLM。
    # --- Embedding 向量化：负责把文本变成向量（和 LLM 是两个不同的模型） ---------------------------------------------------------
    embedding_provider: str = "auto"  # auto | mock | openai_compatible
    embedding_api_key: str = ""
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_model: str = "text-embedding-v4"
    # 向量维度必须和数据库 pgvector 列的维度一致，换模型时两边一起改。
    embedding_dim: int = 1024  # must match the pgvector column dimension
    embedding_batch_size: int = 10

    # --- 数据库 / 任务队列 / 文件存储 ----------------------------------------
    # lite 模式（默认）：SQLite 单文件数据库，不需要 Docker。
    # 完整模式：postgresql+psycopg://用户:密码@postgres:5432/mobile_ai_qa
    # 数据库连接串：sqlite:/// 是文件路径；postgresql+psycopg:// 是网络连接。
    database_url: str = "sqlite:///./data/app.db"
    # 留空 = 入库在本进程后台跑（lite）；填了 = 投递 Celery 队列（完整模式）。
    redis_url: str = ""
    # lite 模式上传文档原件的存放目录（相对 backend/）。
    upload_dir: str = "data/uploads"
    # MinIO/S3 对象存储。留空 = 文档原件存本地磁盘。
    s3_endpoint: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "mobile-ai-qa"
    s3_region: str = "us-east-1"

    # --- 登录鉴权 ----------------------------------------------------------------
    # JWT 签名密钥：生产环境必须在 .env 改成随机长串，泄露等于能伪造登录。
    jwt_secret: str = "dev-only-change-me-in-production"
    jwt_algorithm: str = "HS256"
    # 令牌有效期：60*24*7 分钟 = 7 天。写成乘法是让意图一眼可读。
    jwt_expire_minutes: int = 60 * 24 * 7

    # --- RAG 调参（切片大小、检索条数、相关性门槛） ------------------------------------------------------------
    # 切片大小（字符数）：太大切片语义混杂、太小上下文不足，900 是经验值。
    chunk_size: int = 900  # characters (~500-800 tokens for CJK text)
    chunk_overlap: int = 120
    # 每次提问检索回多少个最相关切片喂给大模型。
    retrieval_top_k: int = 5
    # 切片算作「相关来源」的最低混合分数。不同 Embedding 模型分数分布不同，
    # 换模型后要重新调；Mock 向量的分数整体比真实模型低。
    retrieval_score_threshold: float = 0.10
    # 带进提示词的历史消息条数，让追问能接上上下文，又不至于太长。
    history_limit: int = 6  # past messages included in the chat prompt
    max_upload_mb: int = 20

    # 跨域白名单，逗号分隔；* 是开发期全放行。
    cors_origins: str = "*"  # comma-separated; tighten in production

    # @property 把方法变成“属性”：外面写 settings.use_mock_llm 就能取值，
    # 不用加括号调用。适合“由其他字段推导出来的值”。
    @property
    # 判断 LLM 是否走 Mock：显式指定 mock 就 Mock，显式指定真实就真实，
    # auto 时看有没有填 Key——没填自动 Mock，保证零配置能跑。
    def use_mock_llm(self) -> bool:
        if self.ai_provider == "mock":
            return True
        if self.ai_provider == "openai_compatible":
            return False
        return not self.ai_api_key

    # 计算 Embedding 实际可用的 Key（见下面复用逻辑）。
    @property
    def effective_embedding_api_key(self) -> str:
        # 填了专用 Embedding Key 就直接用它。
        if self.embedding_api_key:
            return self.embedding_api_key
        # 只有 LLM 和 Embedding 指向同一家服务时才复用同一个 Key，
        # 否则会把 DeepSeek 的 Key 发给通义导致报错。
        # rstrip('/') 去掉末尾斜杠再比较，避免地址写法差一个 / 就误判。
        if self.embedding_base_url.rstrip("/") == self.ai_base_url.rstrip("/"):
            return self.ai_api_key
        return ""

    # 同理判断 Embedding 是否走 Mock。
    @property
    def use_mock_embedding(self) -> bool:
        if self.embedding_provider == "mock":
            return True
        if self.embedding_provider == "openai_compatible":
            return False
        return not self.effective_embedding_api_key

    # 从连接串前缀判断数据库类型，其他模块靠它走不同分支。
    @property
    def database_kind(self) -> str:
        # 三元表达式：条件成立取前者，否则取后者，一行版 if/else。
        return "postgresql" if self.database_url.startswith("postgresql") else "sqlite"


# @lru_cache：get_settings() 第一次调用真正读配置，之后都返回缓存的同一对象，
# 全应用共享一份配置，也避免反复读 .env 文件。
@lru_cache
# 全局取配置的唯一入口：其他模块都调 get_settings()，不要自己 new Settings()。
def get_settings() -> Settings:
    return Settings()
