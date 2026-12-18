# 项目结构与执行流程说明（小白版）

本文回答三个问题：**代码都放在哪、程序从哪个入口开始运行、一次请求进来后
按什么顺序执行**。配合 [小白导读](BEGINNER_GUIDE.md)（讲概念）和
[部署手册](DEPLOYMENT.md)（讲上云）一起看。

---

## 一、整体结构：两个工程，一个仓库

```
mobile-ai-qa/
├── mobile/              # Flutter 移动端 App（iOS / Android / macOS）
├── backend/             # Python 云端服务（FastAPI）
├── docker-compose.yml   # 完整模式一键部署（数据库/Redis/MinIO/后端/Worker）
└── docs/                # 文档（你正在看的这篇也在里面）
```

App 和后端是**两个独立程序**，通过 HTTP 接口通信：
App 只负责界面和交互，所有 AI 相关工作（存文档、检索、调大模型）
都在后端。API Key 只存在后端，App 里永远不出现。

---

## 二、后端结构（backend/）

```
backend/
├── pyproject.toml       # ★ 项目配置 + 依赖清单（uv 读取，类似 pubspec.yaml）
├── uv.lock              # ★ 依赖版本锁（类似 pubspec.lock，保证所有人装到相同版本）
├── .python-version      # ★ 指定 Python 版本（3.12），uv 会自动下载
├── .env.example         # 配置模板（复制为 .env 后填 API Key 等）
├── Dockerfile           # 打包成 Docker 镜像的配方
├── requirements.txt     # 旧式依赖清单（保留兼容，日常以 pyproject.toml 为准）
│
├── app/                 # ★ 后端全部业务代码都在这个包里
│   ├── main.py          # ★★ 程序入口：组装应用、挂载路由（见第三节）
│   ├── config.py        # 读取 .env 配置（模型、数据库、阈值等全部开关）
│   ├── db.py            # 数据库连接、建表、会话工厂
│   ├── models.py        # 数据库表定义（用户/知识库/文档/切片/会话/消息）
│   ├── schemas.py       # 接口的请求/响应数据格式定义（Pydantic 校验）
│   ├── security.py      # 密码哈希、JWT 登录令牌
│   ├── deps.py          # 依赖注入：每个请求如何拿到数据库会话、当前登录用户
│   │
│   ├── parsing.py       # RAG 第 1 步：文档解析（PDF/Word/MD/TXT → 纯文本，保留页码）
│   ├── chunking.py      # RAG 第 2 步：文本切片（长文切成 ~900 字小段，带重叠）
│   ├── embeddings.py    # RAG 第 3 步：向量化（文本 → 1024 维数字向量）
│   ├── ingestion.py     # 入库流水线编排：解析 → 切片 → 向量化 → 存库
│   ├── retrieval.py     # RAG 第 4 步：混合检索（向量相似度 + 关键词，排序取前几名）
│   ├── llm_client.py    # RAG 第 5 步：调用大模型，流式生成回答
│   ├── storage.py       # 文档原件存储（本地磁盘 / MinIO 对象存储）
│   ├── tasks.py         # Celery 异步任务（完整模式：入库丢给后台 Worker）
│   │
│   └── routers/         # 接口层：URL 路径 → 处理函数的映射
│       ├── auth.py            # 注册 / 登录 / 当前用户
│       ├── knowledge_bases.py # 知识库与文档的增删查、上传、检索调试
│       ├── conversations.py   # 对话历史
│       └── chat.py            # ★ 流式问答接口：整个 RAG 的汇合点
│
├── scripts/
│   └── seed_demo.py     # 演示数据初始化脚本（建演示账号+示例知识库）
├── tests/
│   └── test_api.py      # 自动化测试（9 例，lite 模式离线可跑）
└── alembic/             # 数据库结构迁移脚本（表结构变更时用，进阶内容）
```

### 怎么读代码（推荐顺序）

1. `app/main.py` —— 先看入口，知道程序怎么组装起来的（61 行，很短）
2. `app/routers/chat.py` —— 问答主流程，RAG 的全貌
3. `app/ingestion.py` —— 入库主流程
4. `parsing → chunking → embeddings → retrieval → llm_client` —— 五个核心模块
5. `app/models.py` —— 数据长什么样
6. 其余文件按需查阅

每个文件顶部有中文说明职责，关键行有中文注释解释作用和原因。

---

## 三、程序入口：从哪开始运行？

后端有**三个入口**，对应三种启动方式：

### 入口 1：Web 服务（主入口，最常用）

```bash
cd backend
uv run uvicorn app.main:app --port 8000
```

拆解这条命令（小白重点看这里）：

- `uv run` —— 在本项目的虚拟环境里运行后面的命令（环境隔离见第五节）
- `uvicorn` —— Web 服务器程序，负责监听 8000 端口、接收 HTTP 请求
- `app.main:app` —— 告诉 uvicorn 去哪找应用：`app` 文件夹下 `main.py` 文件里的
  名为 `app` 的变量。冒号前是"文件路径"（点号代替斜杠），冒号后是"变量名"
- 所以真正的代码入口是 **`backend/app/main.py` 最后一行 `app = create_app()`**：
  Python 加载这个文件时执行它，`create_app()` 把配置、数据库、路由组装成
  一个 FastAPI 应用对象，uvicorn 拿到它就开始对外提供服务

### 入口 2：演示数据脚本

```bash
uv run python scripts/seed_demo.py
```

直接用 Python 运行这个脚本文件，从文件顶部的 `main()` 函数开始执行
（文件末尾 `if __name__ == "__main__":` 是 Python 的固定写法，
意思是"这个文件被直接运行时才执行下面的代码，被 import 时不执行"）。

### 入口 3：异步 Worker（仅完整/Docker 模式）

```bash
uv run celery -A app.tasks worker --loglevel=info
```

Celery 是任务队列程序，入口是 `app/tasks.py` 里定义的任务。
Docker 模式下它由 docker-compose 自动启动，你不用手动敲。

### 移动端入口

Flutter App 入口是 `mobile/lib/main.dart` 的 `main()` 函数，
和所有 Flutter 项目一样。启动后先读本地存的服务器地址和登录令牌，
决定进登录页还是知识库列表页。

---

## 四、执行流程：一次请求进来发生了什么

### 流程 A：服务启动时（只发生一次）

```
uvicorn 启动
  → 加载 app/main.py，执行 create_app()
    → config.py 读取 .env 配置（没填 Key 就自动用 Mock 模型）
    → db.py 连接数据库、自动建表（完整模式还会启用 pgvector 扩展和向量索引）
    → 把 auth / knowledge_bases / conversations / chat 四组路由挂到应用上
  → 开始监听 8000 端口，等待请求
```

### 流程 B：用户上传一篇文档（入库）

```
App 选择文件 → POST /api/v1/knowledge-bases/{id}/documents
  → routers/knowledge_bases.py 校验登录、知识库归属、文件类型
  → storage.py 保存原件（lite: 本地磁盘 / 完整: MinIO），数据库记一条文档记录（状态 pending）
  → 触发入库：lite 模式在本进程后台线程跑，完整模式丢进 Redis 队列由 Worker 跑
    → ingestion.py 编排：
      parsing.py   抽出纯文本（PDF 保留每页页码）
      chunking.py  切成 ~900 字一片、相邻重叠 120 字
      embeddings.py 每片文本向量化成 1024 维数字
      写入数据库 chunks 表（文本 + 向量 + 来源文档 + 页码）
    → 文档状态更新为 ready（失败则 failed 并记录原因）
  → App 每 3 秒轮询文档列表，看到 ready 就显示可提问
```

### 流程 C：用户提问（问答，核心流程）

```
App 输入问题 → POST /api/v1/chat/stream（SSE 流式接口）
  → routers/chat.py：
    1. 校验登录和知识库归属，保存用户消息到数据库
    2. retrieval.py 检索：
       embeddings.py 把问题向量化
       在 chunks 表里找向量最接近的片段（pgvector 余弦相似度）
       再叠加关键词匹配分，混合排序，取前 5 名，低于阈值的丢掉
    3. 先通过 SSE 推送 sources 事件（引用来源：文档名/页码/分数/片段）
    4. 把 5 个片段编号 [1]-[5] 拼进提示词，要求大模型只依据这些内容回答并标注引用
       （一个片段都没找到时不调大模型，直接回复"知识库中没有"，防瞎编）
    5. llm_client.py 调用大模型，回答逐段以 delta 事件推送给 App（打字机效果）
    6. 回答存入数据库（连同引用来源），推送 done 事件结束
  → App 渲染 Markdown 回答，气泡下方展示可展开的引用卡片
```

### 流程 D：登录鉴权（每个业务请求都走）

```
App 请求头带 Authorization: Bearer <令牌>
  → deps.py 的依赖函数先执行：security.py 校验令牌签名和过期时间
  → 校验通过得到当前用户，接口函数里只查这个用户自己的数据
  → 令牌无效返回 401，App 自动跳回登录页
```

---

## 五、环境隔离：用 uv（推荐）

### 什么是环境隔离，为什么需要

每个 Python 项目依赖的库和版本都不同。如果都装到系统 Python 里，
项目 A 要的旧版和项目 B 要的新版会打架。解决办法是给每个项目建一个
**虚拟环境**（`.venv/` 文件夹），依赖只装在里面，互不干扰。
类比：Flutter 每个项目有自己的 pubspec 依赖，Python 的 `.venv` 就是干这个的。

### 工具选型：uv

本项目推荐 **uv**（Astral 公司出品，Rust 编写），它是目前 Python 社区的
新主流，一个工具替代过去的三件套：

| 过去 | 现在 uv 一条命令 |
|---|---|
| pyenv 装 Python 版本 | `uv python install 3.12`（甚至不用手动装，sync 时自动下载） |
| `python -m venv .venv` 建虚拟环境 | `uv sync` 自动建 |
| `pip install -r requirements.txt` 装依赖 | `uv sync` 一并完成 |
| pip-tools 锁版本 | `uv.lock` 自动生成 |
| `source .venv/bin/activate` 激活后才能跑 | `uv run 命令` 直接跑，不用激活 |

对比其他选择：Poetry 功能类似但慢得多；Conda 偏数据科学、体积大；
pip+venv 能用但全手动。**新项目直接用 uv。**

### 本项目的 uv 文件

- `backend/pyproject.toml` —— 依赖清单和项目配置（手写维护，类似 pubspec.yaml）
- `backend/uv.lock` —— 锁定每个依赖的精确版本（自动生成，提交到 Git，
  保证所有人/服务器装到完全相同的版本，类似 pubspec.lock）
- `backend/.python-version` —— 指定 Python 3.12
- `backend/.venv/` —— 虚拟环境本体（自动生成，已在 .gitignore 排除，不提交）

### 日常命令速查（都在 backend/ 目录执行）

```bash
brew install uv                 # 首次：安装 uv（Mac）
uv sync                         # 装齐全部依赖（含自动下载 Python、建 .venv）
uv run uvicorn app.main:app --port 8000   # 启动后端
uv run python scripts/seed_demo.py        # 初始化演示数据
uv run pytest -q                # 跑测试
uv add 包名                      # 新增依赖（自动更新 pyproject.toml 和 uv.lock）
uv sync --no-dev                # 只装运行依赖（部署时用）
```

`requirements.txt` 保留着是为了兼容旧习惯和某些部署平台，
内容与 pyproject.toml 一致；**日常以 uv 为准**，新增依赖用 `uv add`，
不要手动改 requirements.txt。

---

## 六、移动端结构速览（mobile/）

```
mobile/lib/
├── main.dart        # App 入口
├── app.dart         # MaterialApp 根组件、主题
├── models/          # 数据模型（与后端 API 契约一一对应）
├── services/        # API 客户端（dio）、SSE 流式解析、本地存储
├── providers/       # Riverpod 状态管理（登录态、列表、聊天状态机）
├── screens/         # 页面：登录、知识库列表、文档、问答
└── widgets/         # 组件：消息气泡、引用卡片等
```

Flutter 是你的主场，这里不展开；每个文件顶部同样有中文注释。
