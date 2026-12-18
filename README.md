# 移动端知识库问答（Mobile AI Knowledge Base Q&A）

一套完整的知识库问答（RAG）项目：**Flutter 移动端 + Python FastAPI 云端**。
上传 PDF / Word / Markdown / TXT 文档到知识库，然后用自然语言提问，
AI 只根据你的文档回答，并标注引用来源（哪份文档、第几页），查不到就明说查不到，不瞎编。

> 本项目为 Python / AI 知识库小白而写：代码全部中文注释，
> 另有 [小白导读](docs/BEGINNER_GUIDE.md) 把每个概念对应到代码文件。

## 技术栈

| 层 | 技术 | 说明 |
| --- | --- | --- |
| 移动端 | Flutter + Riverpod + Dio | iOS / Android / macOS，SSE 流式打字机、Markdown 渲染、引用展示 |
| 云端 API | Python 3.12 + FastAPI | 异步、流式输出、自动生成接口文档 |
| 数据库 | PostgreSQL + pgvector | 业务数据和向量同库，HNSW 索引做相似度检索 |
| 异步任务 | Redis + Celery | 文档解析、向量化等耗时操作后台执行 |
| 文件存储 | MinIO（S3 兼容） | 存原始文档，可无缝迁到云对象存储 |
| 大模型 | OpenAI 兼容协议 | DeepSeek / 通义千问 / OpenAI / Ollama 改配置即切换 |
| 向量化 | 通义 text-embedding-v4（默认） | 也可换 OpenAI 或本地 bge-m3 |
| RAG 流水线 | 手写实现，不依赖 LangChain | 切分→向量化→混合检索→拼提示词→流式生成，每一步可控可讲 |

没有 API Key 也能跑：内置 Mock 模型 + Mock 向量化，整条链路离线可验证，零成本。

## 架构一览

```
Flutter App ──HTTPS/HTTP + SSE──> FastAPI ──> PostgreSQL+pgvector（向量检索）
                                     │  └──> Redis + Celery（异步入库）
                                     │  └──> MinIO（原始文档）
                                     └─────> 大模型 / Embedding API（Key 只在服务端）
```

文档入库：上传 → 解析（保留页码）→ 切分 → 向量化 → 存入 pgvector
提问问答：问题向量化 → 混合检索最相关片段 → 拼成带编号上下文 → 大模型流式生成 → 回答带 [1][2] 引用

## 在 Mac 上跑起来（两种方式，任选其一）

### 方式 A：轻量模式（推荐先试，5 分钟，不用 Docker）

只需要 uv 和 Flutter（Python 由 uv 自动下载，不用自己装）。用 SQLite 代替 PostgreSQL、进程内任务代替
Celery、本地磁盘代替 MinIO、Mock 模型代替真实 AI——功能完整，适合学习和调试。

```bash
# 1. 拉代码
git clone https://github.com/DaCentSi/mobile-ai-qa.git
cd mobile-ai-qa

# 2. 启动后端（终端 1）
cd backend
brew install uv                  # 首次：安装 uv 环境管理工具（已装跳过）
uv sync                          # 自动下载 Python、建虚拟环境 .venv、装齐依赖（一条命令）
uv run python scripts/seed_demo.py   # 写入演示账号 + 示例知识库（幂等，可重复跑）
uv run uvicorn app.main:app --port 8000  # 启动服务（入口说明见 docs/PROJECT_STRUCTURE.md）
```

看到 `Uvicorn running on http://127.0.0.1:8000` 即成功。
浏览器打开 http://127.0.0.1:8000/health 应返回 `{"status":"ok",...}`；
打开 http://127.0.0.1:8000/docs 可以看到自动生成的接口文档并直接调试。

```bash
# 3. 启动 Flutter（终端 2）
cd mobile
# 首次拉取后执行一次：补齐仓库中未包含的二进制文件（App 图标、Gradle wrapper）。
# 该命令只补缺失文件，不会覆盖已有代码和配置，可放心执行。
flutter create --project-name mobile_ai_qa --org com.jiaweiwu --platforms=ios,android,macos .
flutter pub get
flutter run          # 选 iOS 模拟器 / Android 模拟器 / macOS 均可
```

App 里点「一键填充演示账号」→ 登录（`demo@example.com` / `demo123456`）
→ 打开示例知识库「IoT 设备运维知识库」→ 问答页问一句
**「蓝牙为什么频繁断开？」**，就能看到流式回答和引用来源。

服务器地址默认值：iOS 模拟器/macOS 为 `http://127.0.0.1:8000`，
Android 模拟器为 `http://10.0.2.2:8000`（模拟器访问宿主机的特殊地址）。
真机调试改成你 Mac 的局域网 IP，如 `http://192.168.1.10:8000`，
并确保后端以 `--host 0.0.0.0` 启动。地址可在 App 登录页右上角修改。

### 方式 B：完整模式（Docker Compose，接近生产环境）

需要先装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)。

```bash
cd mobile-ai-qa
docker compose up --build        # 一键拉起 PostgreSQL+pgvector / Redis / MinIO / 后端 / Worker
```

等日志出现后端启动完成（`Application startup complete`）后，另开终端写入演示数据：

```bash
docker compose exec backend python scripts/seed_demo.py
curl http://127.0.0.1:8000/health   # 验证
```

Flutter 端同方式 A 第 3 步。停止服务：`docker compose down`
（加 `-v` 会连数据卷一起删，慎用）。

各组件端口：后端 8000、PostgreSQL 5432、Redis 6379、MinIO 9000（控制台 9001）。

## 接入真实大模型

复制配置模板并填 Key，然后重启后端（Docker 模式重启容器即可）：

```bash
cp backend/.env.example backend/.env
```

`backend/.env` 关键项（每项都有中文注释，见文件内说明）：

```ini
# 大模型（任选一家，OpenAI 兼容协议）
AI_API_KEY=你的Key
AI_BASE_URL=https://api.deepseek.com/v1   # DeepSeek；通义/OpenAI/Ollama 地址见 .env.example
AI_MODEL=deepseek-chat

# 向量化（决定检索质量，中文推荐通义）
EMBEDDING_API_KEY=你的Key
EMBEDDING_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
EMBEDDING_MODEL=text-embedding-v4
```

注意：换 Embedding 模型后，旧文档的向量与新模型不兼容，
需要删除文档重新上传（或清空数据库重新入库）。

## 项目结构

```
mobile-ai-qa/
├── mobile/            # Flutter App（中文注释，见 mobile/README.md）
│   └── lib/
│       ├── models/    # 数据模型，与 API 契约一一对应
│       ├── services/  # API 客户端、SSE 解析、本地存储
│       ├── providers/ # Riverpod 状态管理
│       ├── screens/   # 登录、知识库列表、文档、问答
│       └── widgets/   # 消息气泡、引用卡片等
├── backend/           # FastAPI 服务端（中文注释，见 backend/README.md）
│   ├── app/
│   │   ├── routers/   # 接口层：auth / knowledge_bases / conversations / chat
│   │   ├── parsing.py     # 文档解析（PDF/Word/MD/TXT，保留页码）
│   │   ├── chunking.py    # 文本切分
│   │   ├── embeddings.py  # 向量化（真实 API + Mock）
│   │   ├── retrieval.py   # 混合检索（向量 + 关键词）
│   │   ├── ingestion.py   # 入库流水线编排
│   │   ├── llm_client.py  # 大模型调用（流式）
│   │   └── models.py      # 数据库表定义
│   ├── scripts/seed_demo.py  # 演示数据
│   └── tests/         # pytest 测试
├── docker-compose.yml # 完整模式一键部署
└── docs/
    ├── PROJECT_STRUCTURE.md # 项目结构、入口与执行流程、uv 环境说明
    ├── BEGINNER_GUIDE.md  # 小白导读：概念 ↔ 代码对照
    ├── DEPLOYMENT.md      # 上云部署完整流程
    └── API.md             # 接口契约
```

## 测试

```bash
cd backend && uv run pytest -q   # 后端 9 例
cd mobile && flutter test                                                  # 前端 16 例
```

## 上云部署

见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)：一台云服务器 + Docker Compose +
Caddy 自动 HTTPS 的完整步骤，含安全清单（改默认密码、JWT 密钥、防火墙）。

## 常见问题

- **App 连不上后端**：先在 Mac 浏览器打开 `http://127.0.0.1:8000/health` 确认后端活着；
  Android 模拟器地址必须是 `10.0.2.2` 不是 `127.0.0.1`；真机用局域网 IP 且后端加 `--host 0.0.0.0`。
- **上传文档一直 processing**：轻量模式看后端终端日志；Docker 模式看
  `docker compose logs worker`。文档状态变 `failed` 时 App 里会显示错误原因。
- **回答说"知识库中没有"**：说明检索没找到相关片段。确认文档状态是 `ready`、
  提问与文档内容相关；Mock 向量化只是演示级，真实效果请配 Embedding API。
- **端口被占用**：`lsof -i :8000` 找到占用进程，或换端口启动并同步改 App 里地址。

## License

MIT
