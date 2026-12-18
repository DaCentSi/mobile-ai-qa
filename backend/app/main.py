"""后端程序入口：组装 FastAPI 应用、挂载各路由、提供 /health 健康检查。

运行方式：uvicorn app.main:app --port 8000
两种模式共用同一份代码，区别全在 .env 配置：
- lite 模式（默认）：SQLite + 进程内入库 + Mock 模型，零基础设施；
- 完整模式：PostgreSQL/pgvector + Redis/Celery + MinIO（docker-compose）。
接口契约见仓库根目录 docs/API.md。
"""

# logging 是 Python 标准库的日志工具，比 print 专业：能分级别、带时间戳，
# 线上出问题时靠它定位。标准库就是 Python 自带、无需 pip install 的库。
import logging

# FastAPI 是 Web 框架：负责接收 HTTP 请求、路由到函数、返回 JSON。
# 类比移动端：它像服务端的“网络层 + 路由器”。
from fastapi import FastAPI
# CORSMiddleware 是跨域中间件：浏览器/App 从别的域名调接口时，
# 需要服务端明确放行，否则浏览器会拦截（CORS 安全机制）。
from fastapi.middleware.cors import CORSMiddleware

# 下面 5 行是相对导入：开头的 . 表示“当前包 app 里面”，
# 比如 .config 就是 app/config.py。相对导入只能在包内使用。
from .config import Settings, get_settings
from .db import init_db, make_engine, make_session_factory
from .embeddings import build_embedder
from .llm_client import build_llm
from .routers import auth, chat, conversations, knowledge_bases

# 配置全局日志格式：时间 级别 模块名 消息。%(...)s 是 logging 的占位符语法。
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)


# 工厂函数：创建并组装整个应用。settings 参数可传可不传（默认 None），
# 测试时可以传入测试专用配置，不传就读 .env 里的正式配置。
# 语法点：Settings | None 表示“Settings 类型或 None”；-> FastAPI 是返回值类型标注，
# 只给人和工具看，不影响运行（Python 是动态类型，标注不会强制检查）。
def create_app(settings: Settings | None = None) -> FastAPI:
    # or 短路运算：左边为真用左边，否则用右边。这里即“没传参就现读配置”。
    settings = settings or get_settings()
    # engine 是数据库连接池的入口，整个应用共用一个（见 db.py）。
    engine = make_engine(settings)
    # 启动时建表（已存在的表不会重复建），保证空库也能直接跑。
    init_db(engine, settings)

    # 创建 FastAPI 实例，title/version 会显示在自动生成的 /docs 接口文档页。
    app = FastAPI(title="Mobile AI Knowledge-Base Q&A API", version="1.0.0")
    # app.state 是 FastAPI 提供的全局储物柜：把配置/引擎/会话工厂挂上去，
    # 后面每个请求都能通过 request.app.state 取到，不用传全局变量。
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)

    # 列表推导式：一行完成“遍历+过滤+加工”。这里把逗号分隔的域名串拆开、
    # 去掉空格和空项，得到如 ['https://a.com', 'https://b.com']；默认 '*' 表示全放行。
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    # 挂上跨域中间件：允许的来源/方法/请求头。开发期全放行方便调试，
    # 生产环境应在 .env 里把 CORS_ORIGINS 收紧到自己的域名。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # @app.get 是装饰器：把下面这个普通函数注册成 GET /health 接口。
    # 装饰器本质是“把函数交给框架登记”，函数本身还是普通函数。
    @app.get("/health")
    # 健康检查接口：部署/监控用它探活，顺带告诉前端当前用的什么模型、是不是 Mock。
    def health() -> dict:
        # 返回 dict（字典）即可，FastAPI 会自动转成 JSON 响应。
        return {
            "status": "ok",
            "model": build_llm(settings).name,
            "embedding_model": build_embedder(settings).name,
            # or：LLM 和 Embedding 任意一个是 Mock，就标记 mock=true，提醒这是演示模式。
            "mock": settings.use_mock_llm or settings.use_mock_embedding,
            "database": settings.database_kind,
        }

    # include_router 把各模块的接口挂到主应用上（类似把子路由表拼进来）。
    # auth=账号，knowledge_bases=知识库/文档，conversations=会话，chat=问答。
    app.include_router(auth.router)
    app.include_router(knowledge_bases.router)
    app.include_router(conversations.router)
    app.include_router(chat.router)
    # 返回组装好的应用对象。
    return app


# 模块级代码：import 这个文件时就会执行。uvicorn app.main:app 里的第二个 app
# 指的就是这个变量——uvicorn 启动时导入本文件，拿到它来对外提供服务。
app = create_app()
