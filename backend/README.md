# 后端部署说明（小白版）

这是知识库问答（RAG）项目的后端：Python + FastAPI，**没有用 LangChain**，
入库、切片、向量化、检索、拼提示词、流式回答全部是手写代码，每一步都能看懂。
接口契约见仓库根目录 `docs/API.md`；整套项目（含 Flutter 移动端）的运行手册
见根目录 README，本文只讲后端本身。

先搞清楚两个概念，后面就不慌了：

- **LLM（大模型）**：负责"说话"，根据检索到的资料生成回答（如 DeepSeek、通义千问）。
- **Embedding（向量化模型）**：负责"找资料"，把文本变成数字向量，意思越接近向量越接近。
  它和 LLM 是两个不同的模型、两个不同的 API Key，别填混。

## 两种运行模式，先选一个

| | lite 模式（推荐先跑这个） | 完整模式（Docker） |
|---|---|---|
| 需要装什么 | 只要 Python 3.12 | Docker Desktop |
| 数据库 | SQLite 单文件 | PostgreSQL + pgvector 向量库 |
| 文档入库 | 本进程后台执行 | Redis 队列 + Celery worker |
| 文档原件 | 本地磁盘 | MinIO 对象存储 |
| API Key | 不填也能跑（Mock 模拟模型） | 同左，可填真实 Key |
| 适合 | 第一次跑通、本地开发、学习原理 | 模拟真实部署、上云服务器 |

两种模式是同一份代码，区别只在配置。建议先 lite 跑通，再玩 Docker。

---

## 模式一：lite 模式逐步跑（Mac）

### 第 0 步：确认 Python 版本

```bash
python3 --version
```

预期输出类似 `Python 3.12.x`。如果低于 3.10，先去 python.org 装新版，
或用 Homebrew：`brew install python@3.12`。

### 第 1 步：进入 backend 目录，创建虚拟环境并装依赖

虚拟环境就是给这个项目单独隔一间"小房间"装依赖，不污染系统 Python。

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

预期：pip 滚动输出一堆 `Downloading ...`，最后出现
`Successfully installed fastapi-... uvicorn-...` 一长串。
激活虚拟环境后，终端提示符前面会出现 `(.venv)`。
**以后每次新开终端跑后端，都要先 `cd backend && source .venv/bin/activate`。**

### 第 2 步：（可选）准备配置文件

```bash
cp .env.example .env
```

什么都不改也能跑：默认 SQLite 数据库 + Mock 模型（离线模拟，零成本）。
想接真实大模型时，编辑 `.env` 填 `AI_API_KEY` 和 `EMBEDDING_API_KEY`，
每一项的中文说明都在 `.env.example` 里写好了。

### 第 3 步：初始化演示数据

```bash
python scripts/seed_demo.py
```

预期输出（id 那串每人不同）：

```
created demo user demo@example.com
created knowledge base 'IoT 设备运维知识库' (b102595e00e143c786bf6cdba...)
ingested sample document: status=ready, chunks=3

Demo login: demo@example.com / demo123456
Database: sqlite, mock LLM: True, mock embedding: True
```

这一步建好了演示账号、一个知识库，并把示例文档（BLE/IoT 故障排查手册）
切成 3 个切片向量化入库。重复运行不会重复建数据，第二次会提示
`already exists`，属正常现象。

### 第 4 步：启动后端

```bash
uvicorn app.main:app --reload --port 8000
```

预期输出：

```
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
INFO:     Application startup complete.
```

看到这两行就是启动成功了。这个终端窗口会被占用（服务器在前台运行），
**不要关它**，新开一个终端窗口做下一步。停止服务器按 `Ctrl+C`。
`--reload` 表示改代码自动重启，开发时方便；正式部署去掉它。

### 第 5 步：验证后端活着

新开终端：

```bash
curl http://127.0.0.1:8000/health
```

预期输出：

```json
{"status":"ok","model":"mock","embedding_model":"mock-embedding","mock":true,"database":"sqlite"}
```

`mock:true` 表示当前用的是模拟模型（没填 API Key），属正常。
填了真实 Key 后 `model` 会变成你配置的模型名，`mock` 变 `false`。

### 第 6 步：（可选）不用 App，直接用命令体验问答

```bash
# 登录拿令牌
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"demo@example.com","password":"demo123456"}' \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# 查知识库 id
KB=$(curl -s http://127.0.0.1:8000/api/v1/knowledge-bases \
  -H "Authorization: Bearer $TOKEN" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['items'][0]['id'])")

# 提问（流式返回）
curl -N -X POST http://127.0.0.1:8000/api/v1/chat/stream \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"knowledge_base_id\":\"$KB\",\"message\":\"蓝牙为什么频繁断开？\"}"
```

预期：先收到 `event: meta`，再 `event: sources`（引用来源，含文档名和分数），
然后一串 `event: delta`（回答逐段推送，能看到 `[1]` 引用标注），
最后 `event: done`。问一个知识库里没有的问题（如"番茄炒鸡蛋怎么做"），
回答会是"知识库中没有找到相关信息"——这是故意设计的防瞎编。

也可以浏览器打开 http://127.0.0.1:8000/docs ，FastAPI 自动生成的
接口调试页面，所有接口都能在网页上点着试。

---

## 模式二：Docker 完整模式逐步跑

前提：装好 Docker Desktop 并启动（菜单栏鲸鱼图标不闪了就是就绪）。

### 第 1 步：一条命令拉起全部服务

在**仓库根目录**（不是 backend 目录）执行：

```bash
docker compose up --build
```

第一次会下载镜像、构建后端镜像，需要几分钟。预期依次看到 postgres、
redis、minio 变 healthy，backend 和 worker 启动，日志里出现
`Application startup complete` 和 Celery 的 `ready` 字样。
同样这个终端会被占用，新开终端继续。停止按 `Ctrl+C`，
彻底清理容器用 `docker compose down`（数据卷默认保留）。

一共 5 个服务：`postgres`（数据库+向量库）、`redis`（任务队列）、
`minio`（文件存储，管理页面 http://127.0.0.1:9001 ，账号密码都是
`minioadmin`）、`backend`（API，8000 端口）、`worker`（后台入库）。

### 第 2 步：初始化演示数据（在容器里执行）

```bash
docker compose exec backend python scripts/seed_demo.py
```

预期输出和 lite 模式类似，最后一行变成
`Database: postgresql, ...`，说明连的是 PostgreSQL。

### 第 3 步：验证

```bash
curl http://127.0.0.1:8000/health
```

预期：`"database":"postgresql"`，其余同 lite。
之后上传文档时，入库任务会进 Redis 队列由 worker 处理，
可以在 `docker compose logs -f worker` 里看到处理日志。

想接真实大模型：在 `backend/.env` 填好 Key 后
`docker compose up -d --build` 重启即可，compose 会自动读取它。

---

## 接真实大模型（两种模式通用）

编辑 `backend/.env`，至少填这两处（去对应厂商开放平台申请 Key）：

```bash
# 大模型：以 DeepSeek 为例
AI_API_KEY=sk-你的key
AI_BASE_URL=https://api.deepseek.com/v1
AI_MODEL=deepseek-chat

# 向量化：以通义千问为例（DeepSeek 没有向量化接口，所以要单独一家）
EMBEDDING_API_KEY=sk-你的key
EMBEDDING_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
EMBEDDING_MODEL=text-embedding-v4
```

改完重启后端，`curl /health` 确认 `mock:false`。
**注意**：换了 Embedding 模型后，旧文档的向量是旧模型算的，和新问题
向量不在一个空间，必须把文档删掉重新上传入库，否则检索结果会乱。

## 常见报错排查

- **`command not found: uvicorn` / `No module named fastapi`**
  没激活虚拟环境。执行 `cd backend && source .venv/bin/activate` 再试，
  提示符前应有 `(.venv)`。
- **`[Errno 48] Address already in use`（端口被占用）**
  8000 端口已有程序在跑（多半是之前没关的后端）。要么找到那个终端
  按 `Ctrl+C`，要么换端口：`uvicorn app.main:app --port 8001`
  （App 里也要相应改服务地址）。
- **curl /health 连不上（Connection refused）**
  后端没启动或已崩溃。回到跑 uvicorn 的终端看日志最后一屏的报错。
- **登录返回 401**
  账号密码不对，或还没跑 seed 脚本。演示账号是
  `demo@example.com / demo123456`；自己注册的账号注意邮箱全小写。
- **上传文档后状态一直 pending / processing**
  lite 模式稍等几秒刷新；完整模式查 worker 日志
  `docker compose logs worker`。状态变 `failed` 时，文档列表的
  `error` 字段会写明原因（常见：扫描版 PDF 没有文字层提取不到文本）。
- **回答总是"知识库中没有相关信息"**
  先确认文档状态是 `ready`；再用检索调试接口
  `POST /api/v1/knowledge-bases/{id}/search` 看召回分数。
  如果分数普遍偏低，适当调小 `.env` 的 `RETRIEVAL_SCORE_THRESHOLD`；
  如果换过 Embedding 模型没重新入库，也会出现这个现象。
- **填了 Key 还是 mock:true**
  `.env` 放在 `backend/` 目录下吗？变量名拼对了吗？改完重启后端了吗？
  Docker 模式改完要 `docker compose up -d --build`。
- **Docker 模式 postgres 起不来 / backend 连不上数据库**
  先 `docker compose ps` 看各服务状态；postgres 的 healthcheck
  通过后 backend 才会启动，第一次拉镜像慢是正常的，等几分钟。
  端口冲突（本机已装 PostgreSQL 占 5432 等）改 `docker-compose.yml`
  里对应服务的宿主机端口（冒号左边那个数字）。

## 代码结构速览（学习路线）

按 RAG 流水线顺序读代码最容易懂：

```
app/parsing.py      文档解析：PDF/DOCX/MD/TXT -> 纯文本（保留页码）
app/chunking.py     切片：长文切成 ~900 字小段，带重叠
app/embeddings.py   向量化：文本 -> 1024 维向量（Mock / 云端接口）
app/ingestion.py    入库流水线：解析 -> 切片 -> 向量化 -> 存库
app/retrieval.py    混合检索：向量相似度 + 关键词，按分数排序
app/llm_client.py   大模型调用：流式生成回答（Mock / 云端接口）
app/routers/chat.py 问答汇合点：检索 -> 拼提示词 -> SSE 流式推送
app/models.py       数据库表结构（向量列在 PG/SQLite 两种形态）
app/config.py       全部配置项（对应 .env）
app/security.py     密码哈希 + JWT 登录
app/storage.py      文档原件存储（本地磁盘 / MinIO）
app/tasks.py        Celery 异步任务（完整模式）
scripts/seed_demo.py 演示数据初始化
tests/              自动化测试（lite 模式，无需网络）
```

每个文件顶部都有中文说明，关键函数有中文注释解释"为什么这样做"。

## 跑测试

```bash
cd backend && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

预期最后一行 `9 passed`。测试用临时 SQLite + Mock 模型，
不联网、不需要 Docker、不花钱。

## 安全提醒

- `.env` 里有 API Key 和 JWT 密钥，**不要提交到 Git**（已在 .gitignore 排除，
  提交前再确认一次）。
- 部署到公网服务器前，必须改 `JWT_SECRET` 为长随机字符串，
  并把 `CORS_ORIGINS` 从 `*` 改成自己的域名。
