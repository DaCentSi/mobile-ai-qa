# 小白导读：知识库问答到底是怎么回事

写给 Python 和 AI 知识库零基础的你。读完这篇，你能把每个概念对应到代码文件，
也能在面试里讲清整条链路。

## 一句话原理

大模型本身不知道你文档里的内容。知识库问答（RAG，Retrieval-Augmented
Generation，检索增强生成）的做法是：**先从你的文档里找出和问题最相关的几段话，
把它们连同问题一起发给大模型，并要求它只根据这些段落回答、标注出处。**

所以整个系统就两条流水线：**入库**（把文档变成可检索的片段）和
**问答**（找片段 → 拼提示词 → 生成回答）。

## 入库流水线（上传文档时发生）

1. **解析** `backend/app/parsing.py`
   PDF/Word 不是纯文本，先要把文字抽出来。PDF 用 PyMuPDF 逐页抽，
   保留页码——将来回答引用"第 3 页"就靠它。Word 用 python-docx，MD/TXT 直接读。

2. **切分（Chunking）** `backend/app/chunking.py`
   一篇文档太长，不能整篇发给大模型（贵、超限、还稀释相关性）。
   切成约 900 字一片、相邻片重叠 120 字。重叠是为了防止一句话正好被切在
   边界上、两边都不完整。切分按段落/句子边界走，不硬切。

3. **向量化（Embedding）** `backend/app/embeddings.py`
   把每片文字变成一串 1024 个数字（向量）。神奇之处：意思相近的文字，
   向量在空间里也靠得近。"蓝牙断开"和"BLE 连接中断"字面不同，
   向量却接近——这就是语义检索能超越关键词匹配的原因。
   向量由 Embedding 模型生成（本项目默认通义 text-embedding-v4）。
   没配 Key 时用哈希 Mock 向量冒充，原理演示足够，效果别当真。

4. **存储** `backend/app/models.py` + PostgreSQL/pgvector
   每片文字、它的向量、来源文档、页码，一起存进数据库。
   pgvector 是 PostgreSQL 的向量扩展，让普通数据库能做"找最相似的向量"查询，
   还带 HNSW 索引（一种近似最近邻索引，数据量大时不用逐条比对）。
   这就是为什么本项目不需要 Milvus/Qdrant 这类独立向量数据库：
   百万级片段以内，pgvector 完全够，还少运维一个系统。

5. **异步执行** `backend/app/tasks.py` / `ingestion.py`
   解析+向量化一篇大文档要几十秒，不能让上传接口干等。
   完整模式丢给 Celery Worker 后台跑（Redis 做任务队列），
   App 轮询文档状态 pending → processing → ready。
   轻量模式没有 Redis，就在后端进程内后台跑，接口行为一致。

## 问答流水线（提问时发生）

1. **问题向量化**：用同一个 Embedding 模型把问题变成向量。
   必须同一个模型——不同模型的向量不在一个空间里，没法比。

2. **混合检索** `backend/app/retrieval.py`
   拿问题向量去数据库找最相似的片段（余弦相似度，pgvector 的 `<=>` 运算符），
   同时算关键词重叠分，两者加权（向量 75% + 关键词 25%）。
   为什么混合：向量擅长语义，关键词擅长精确术语/型号/编号，互补。
   取前 5 片，低于阈值的丢掉——宁可说没有，也不拿不相关内容凑数。

3. **拼提示词（Prompt）** `backend/app/routers/chat.py`
   把 5 片内容编号 [1]-[5] 拼进提示词，明确要求大模型：
   只根据这些内容回答、引用标号、没有就直说没有。
   这是防"幻觉"（一本正经胡说）的关键一招。再带上最近 6 条对话历史，
   这样追问"它为什么会这样"也能接上上下文。

4. **流式生成（SSE）** `backend/app/llm_client.py` + `mobile/lib/services/sse_parser.dart`
   大模型逐字生成，服务端用 SSE（Server-Sent Events）逐段推给 App，
   App 打字机式显示。事件顺序：meta（会话信息）→ sources（引用来源先到，
   界面可以先展示）→ delta（文字片段）→ done。
   如果检索不到任何相关片段，服务端根本不调大模型，
   直接回复"知识库中没有相关内容"——从源头杜绝瞎编。

5. **引用展示** `mobile/lib/widgets/`
   回答里的 [1] 对应 sources 里的第 1 条，App 在气泡下方列出
   文件名、页码、相关度分数，点开能看原文片段。这叫"可溯源"，
   是知识库产品能不能被信任的关键。

## 为什么不用 LangChain

LangChain 是把上面这些步骤封装好的框架。问题是：抽象层厚、版本变动快、
出问题难排查，而且用了它你就讲不清原理了。本项目手写流水线总共几百行，
每一步都看得见、参数都可调。等以后做多步 Agent（让 AI 自己决定查什么、
调用工具），再引入 LangGraph 这类编排框架也不迟。

## Python 后端速览（给移动端工程师的对照）

- **FastAPI** ≈ 一个自带接口文档的 Web 框架。函数加个装饰器 `@router.get(...)`
  就变成接口，参数类型标注自动做校验（Pydantic），`/docs` 页面自动生成。
- **虚拟环境 venv** ≈ 给项目单独的依赖目录，类似每个 Flutter 项目自己的
  pubspec 依赖，不污染系统 Python。`source .venv/bin/activate` 就是"进入"它。
- **uvicorn** ≈ 运行 FastAPI 的服务器进程，类似你跑 `flutter run` 起的那个服务。
- **SQLAlchemy** ≈ ORM，Python 类对应数据库表，类似移动端的 Room/Drift。
- **Celery + Redis** ≈ 后台任务队列，类似 Android 的 WorkManager + 一个消息中间件。
- **.env 文件** ≈ 本地配置/密钥，类似 `local.properties`，绝不能提交到 Git。

## 建议阅读顺序

1. `backend/app/routers/chat.py` —— 问答主流程，先看懂全貌
2. `backend/app/ingestion.py` —— 入库主流程
3. `chunking.py` → `embeddings.py` → `retrieval.py` —— 三个核心算法模块
4. `models.py` —— 数据长什么样
5. `mobile/lib/providers/` + `services/sse_parser.dart` —— 前端怎么接流式回答

## 进阶方向（想继续深挖时）

- **重排序 Rerank**：检索出 20 片后用 bge-reranker 精排取 5 片，准确率明显提升
- **查询改写**：先让大模型把口语问题改写成适合检索的表述
- **评估体系**：准备一批标准问答，用 RAGAS 等工具量化检索/回答质量，改参数有依据
- **多模态**：文档里的图片、表格单独解析（OCR / 表格结构化）
- **权限与多租户**：知识库共享、部门级权限（本项目已做用户级隔离，可在此扩展）
