"""知识库与文档接口：建库、上传文档、查入库状态、删文档、检索调试。

【这个文件在整个工程中的位置】
后端按"路由层 -> 业务层 -> 数据层"分层，本文件是路由层：
只负责接收 HTTP 请求、校验参数、调用业务函数、返回 JSON，
真正的解析/切分/向量化在 ingestion.py，检索在 retrieval.py。
main.py 启动时会把本文件的 router 注册到 FastAPI 应用上，
于是下面每个函数就变成一个可被 App 调用的接口。

【谁调用这些接口】Flutter App（mobile/lib/services/api_client.dart）。
每个函数头顶的 @router.xxx(...) 决定了请求方法和 URL 路径，
例如 @router.post("/knowledge-bases") 表示：
App 发 POST 请求到 /api/v1/knowledge-bases 时，执行下面这个函数
（/api/v1 前缀来自下面创建 APIRouter 时的 prefix 参数）。

上传接口只做三件事：校验文件类型和大小、存原件、把入库任务
丢到后台（BackgroundTasks 或 Celery），然后立刻返回文档对象
（状态 pending）。App 轮询文档列表，直到状态变 ready 或 failed。
search 接口是检索调试口：不经过大模型，直接看检索召回了什么、
分数多少，调 RAG 效果时先看这里。
"""

# mimetypes：Python 标准库，根据文件名猜测文件类型（MIME type），
# 例如 "a.pdf" -> "application/pdf"。上传时如果 App 没带类型就用它兜底。
import mimetypes

# 从 fastapi 框架导入本文件用到的零件，逐个说明：
# - APIRouter：路由分组器，把一组相关接口打包，最后注册到主应用。
# - BackgroundTasks：FastAPI 内置的后台任务，响应返回后在同一进程里
#   继续执行耗时操作（本项目轻量模式用它做文档入库）。
# - Depends：依赖注入声明。写 user = Depends(get_current_user) 的意思是
#   "执行本函数前，先自动调用 get_current_user 并把结果传进来"，
#   类似 Android 的 Hilt/Dagger 注入，只是更轻量。
# - File：声明某个参数来自上传表单的文件字段。
# - HTTPException：抛出后 FastAPI 自动转成对应状态码的错误响应，
#   例如 raise HTTPException(404, "...")，App 就收到 404 和错误信息。
# - Request：原始 HTTP 请求对象，用来拿 app.state 里存的全局配置等。
# - UploadFile：上传文件的类型，带 filename/content_type 和异步 read()。
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Request,
    UploadFile,
)
# select：SQLAlchemy 的查询构造器，select(表类).where(条件) 相当于
# 写 SQL 的 SELECT ... WHERE ...，但用 Python 代码拼，不用手写 SQL 字符串。
from sqlalchemy import select
# Session：数据库会话，一次请求一个，用来查/增/删数据（类似 Room 的 DAO+事务）。
from sqlalchemy.orm import Session

# 下面都是本工程自己的模块。".." 表示上一级包（app 包），
# 因为本文件在 app/routers/ 里，".." 就是 app/ 目录。
# storage：文件存储抽象（本地磁盘或 MinIO 对象存储，见 app/storage.py）。
from .. import storage
# deps.py 里放的是各接口共用的"依赖函数"和输出格式化函数：
# - document_out / kb_out：把数据库对象转成接口返回的 dict（JSON）。
# - get_current_user：解析请求头里的 JWT 令牌，查出当前登录用户；
#   没登录或令牌失效时它会直接抛 401，接口函数根本不会执行。
# - get_db：为本次请求创建一个数据库 Session，请求结束自动关闭。
# - get_owned_kb / get_owned_document：按 id 查知识库/文档，并校验
#   它属于当前用户（别人的资源一律当不存在，返回 404 防越权）。
from ..deps import (
    document_out,
    get_current_user,
    get_db,
    get_owned_document,
    get_owned_kb,
    kb_out,
)
# ingest_document：文档入库流水线（解析->切分->向量化->存库），
# 在 app/ingestion.py 里实现，本文件只负责把它丢到后台执行。
from ..ingestion import ingest_document
# models.py 里定义的数据库表对应的 Python 类（一行数据 = 一个对象）：
# Conversation 会话、Document 文档、KnowledgeBase 知识库、User 用户。
from ..models import Conversation, Document, KnowledgeBase, User
# retrieval.py 的两个函数：
# - search：混合检索（向量相似度 + 关键词），返回相关切片列表。
# - public_sources：把内部检索结果整理成可返回给 App 的引用来源格式。
from ..retrieval import public_sources, search
# schemas.py 里定义的请求体模型（Pydantic）：App 发来的 JSON 会先被
# 校验并转成这些对象，字段缺失/类型不对时 FastAPI 自动返回 422。
# - KnowledgeBaseCreate：建知识库的请求体（name、description）。
# - SearchRequest：检索调试的请求体（query、top_k）。
from ..schemas import KnowledgeBaseCreate, SearchRequest

# 创建本文件的路由器：prefix 表示下面所有接口路径都以 /api/v1 开头，
# tags 是给自动生成的接口文档（/docs 页面）分组用的标签。
router = APIRouter(prefix="/api/v1", tags=["knowledge-bases"])

# 允许上传的文件扩展名集合（set，用 {} 表示，判断"在不在里面"很快）。
# 只有这几种格式后端能解析：PDF、Word、Markdown、纯文本。
ALLOWED_EXTENSIONS = {"pdf", "docx", "md", "markdown", "txt"}


# 【接口】创建知识库。App 在知识库列表页点"新建"时调用。
# 请求：POST /api/v1/knowledge-bases，请求体 JSON {"name": "...", "description": "..."}
# 返回：新建知识库的 JSON（含 id、文档数、切片数等，见 kb_out）。
@router.post("/knowledge-bases")  # 装饰器：把下面函数注册为 POST 接口，路径为 prefix + 这里的路径
def create_kb(
    # body：请求体，FastAPI 自动把 JSON 校验后转成 KnowledgeBaseCreate 对象。
    body: KnowledgeBaseCreate,
    # user：依赖注入，框架先执行 get_current_user 验证登录并传入当前用户。
    # 注意参数顺序：有默认值的 Depends 参数必须写在无默认值的 body 后面。
    user: User = Depends(get_current_user),
    # db：依赖注入的数据库会话，本次请求专用。
    db: Session = Depends(get_db),
):
    # 用请求参数新建一个知识库对象（此时还没进数据库，只在内存里）。
    # owner_id 记下归属用户，之后所有查询都按它做权限隔离。
    kb = KnowledgeBase(owner_id=user.id, name=body.name, description=body.description)
    db.add(kb)       # 把对象加入会话，标记为"待插入"
    db.commit()      # 提交事务，真正写入数据库（id 等字段此时由数据库生成）
    db.refresh(kb)   # 从数据库重新读一遍，拿到自动生成的 id/创建时间等字段
    return kb_out(db, kb)  # 转成 dict 返回，FastAPI 自动序列化为 JSON 响应


# 【接口】列出当前用户的全部知识库。App 打开知识库列表页时调用。
# 请求：GET /api/v1/knowledge-bases（无参数，靠令牌识别用户）
# 返回：{"items": [知识库, ...]}，按更新时间倒序（最近用的在前）。
@router.get("/knowledge-bases")
def list_kbs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # 构造并执行查询：查 KnowledgeBase 表中 owner_id 等于当前用户的行，
    # 按 updated_at 降序排列。db.scalars(...) 执行查询并取出对象列表，
    # .all() 把结果全部取回变成 Python list。
    kbs = db.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.owner_id == user.id)
        .order_by(KnowledgeBase.updated_at.desc())
    ).all()
    # 列表推导式：对每个 kb 调用 kb_out 转 dict，组装成 {"items": [...]} 返回。
    # [f(x) for x in 列表] 是 Python 的惯用写法，相当于循环逐个转换再收集。
    return {"items": [kb_out(db, kb) for kb in kbs]}


# 【接口】查看单个知识库详情。App 进入某个知识库时调用。
# 请求：GET /api/v1/knowledge-bases/{kb_id}，{kb_id} 是路径参数，
#       例如 /api/v1/knowledge-bases/abc123，abc123 会传给下面的 kb_id。
# 返回：该知识库的 JSON；不存在或不属于当前用户时返回 404。
@router.get("/knowledge-bases/{kb_id}")
def get_kb(
    kb_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    # get_owned_kb 负责"查 + 校验归属"，查不到会抛 404，这里不用再判空。
    return kb_out(db, get_owned_kb(db, user, kb_id))


# 【接口】删除知识库（连同其文档、切片、会话、原始文件一起删）。
# App 在知识库列表长按/滑动删除并确认后调用。
# 请求：DELETE /api/v1/knowledge-bases/{kb_id}
# 返回：{"deleted": true}
@router.delete("/knowledge-bases/{kb_id}")
def delete_kb(
    kb_id: str,
    # request：原始请求对象，这里用它拿全局配置 settings（存文件的位置等）。
    # 它不需要 Depends，FastAPI 看到类型是 Request 会自动传入。
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 先查知识库并校验归属（不存在/别人的直接 404）。
    kb = get_owned_kb(db, user, kb_id)
    # request.app 是 FastAPI 应用本身，app.state 是启动时挂的全局状态，
    # settings 是从 .env 读的全部配置（见 app/config.py）。
    settings = request.app.state.settings
    # 遍历该知识库下的所有文档，先删存储里的原始文件，
    # 否则数据库行删了、文件还留在磁盘/MinIO 里变成垃圾。
    for doc in db.scalars(
        select(Document).where(Document.knowledge_base_id == kb.id)
    ).all():
        # storage_key 是文件在存储中的路径；为空说明还没存成功，跳过。
        if doc.storage_key:
            storage.delete_file(settings, doc.storage_key)
    # 遍历并删除该知识库下的所有会话（聊天记录）。
    for conv in db.scalars(
        select(Conversation).where(Conversation.knowledge_base_id == kb.id)
    ).all():
        db.delete(conv)  # 标记删除，commit 时真正执行
    db.delete(kb)  # cascades to documents and chunks（数据库级联删除文档和切片）
    db.commit()    # 一次性提交上面所有删除（事务：要么全成功要么全回滚）
    return {"deleted": True}  # True 是 Python 的布尔真值，序列化为 JSON 的 true


# --- 文档上传 / 列表 / 删除 ---------------------------------------------------------------
# 【接口】上传文档到知识库。App 在文档页选文件后调用（multipart 表单上传）。
# 请求：POST /api/v1/knowledge-bases/{kb_id}/documents，表单字段 file=文件
# 返回：文档 JSON，status 初始为 pending；入库在后台进行，
#       App 轮询文档列表看 status 变 ready（成功）或 failed（失败，带 error）。
@router.post("/knowledge-bases/{kb_id}/documents")
# 上传文档：校验 -> 存原件 -> 后台入库 -> 立刻返回。
# 不等入库完成才返回，否则大文件上传会让 App 长时间转圈甚至超时；
# App 靠轮询文档列表的 status 知道进度。
# async def 表示异步函数：里面可以用 await 等待 I/O（如读上传文件），
# 等待期间服务器能去处理别的请求，不会堵住整个服务。
async def upload_document(
    kb_id: str,
    request: Request,
    # background_tasks：FastAPI 注入的后台任务队列，add_task 登记的任务
    # 会在响应发回 App 之后执行（轻量模式用它跑入库流水线）。
    background_tasks: BackgroundTasks,
    # file：上传的文件。File(...) 里的 ... 表示必填，不传会返回 422。
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 校验知识库存在且属于当前用户。
    kb = get_owned_kb(db, user, kb_id)
    # 拿全局配置（上传大小上限、是否用 Redis 等都在里面）。
    settings = request.app.state.settings
    # 文件名；App 没传文件名时用 "unnamed" 兜底（or 表示左边为空就用右边）。
    filename = file.filename or "unnamed"
    # 取扩展名：rsplit(".", 1) 从右边按 "." 切一刀，[-1] 取最后一段，
    # lower() 转小写统一比较；文件名里没 "." 时扩展名为空字符串。
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    # 扩展名不在白名单里直接拒绝（400 参数错误），detail 会显示给 App。
    # f"..." 是 f-string，{} 里的变量会被替换进字符串。
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: .{ext} (use PDF, DOCX, MD or TXT)",
        )
    # await 表示等文件内容全部读进内存（bytes 字节串）。上传文件一般不大，
    # 一次性读完最简单；超大文件场景才需要分片流式处理。
    data = await file.read()
    # 超过配置的大小上限返回 413（请求体过大）。1024*1024 是把 MB 换算成字节。
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB limit"
        )
    # 空文件直接拒绝，避免后面解析出空内容还占一条记录。
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    # 新建文档记录：先落库拿到 id，后面存文件要用 id 拼存储路径。
    doc = Document(
        knowledge_base_id=kb.id,
        filename=filename,
        # content_type 优先用 App 传的，没有就按文件名猜，再没有用通用二进制类型。
        # 这串 or 链就是"逐个兜底"，取第一个非空值。
        content_type=file.content_type
        or mimetypes.guess_type(filename)[0]
        or "application/octet-stream",
        size_bytes=len(data),   # 文件字节数，App 列表里展示大小用
        status="pending",       # 初始状态：等待入库
    )
    db.add(doc)     # 加入会话待插入
    db.flush()  # assign id before building the storage key
    # flush 是"先把 SQL 发给数据库但不提交事务"，目的是让数据库生成 doc.id，
    # 这样下一步拼存储路径时能用上；commit 才是最终落盘。
    doc.storage_key = storage.make_key(kb.id, doc.id, filename)  # 生成存储路径
    storage.save_file(settings, doc.storage_key, data)           # 把原件存到磁盘/MinIO
    db.commit()     # 提交事务，文档记录正式落库
    db.refresh(doc)  # 刷新对象字段（创建时间等）

    # 决定入库任务在哪跑：配了 Redis（完整模式）就发给 Celery Worker
    # 独立进程执行；没配（轻量模式）就在本进程后台任务里执行。
    if settings.redis_url:
        # 局部 import：只有完整模式才需要 Celery，轻量模式不加载它，
        # 避免没装 Redis 相关依赖时启动报错。
        from ..tasks import ingest_document_task

        # .delay(...) 是 Celery 的"把任务发到队列"写法，Worker 收到后执行
        # ingest_document_task(doc.id)。这里只传 id，Worker 自己查库拿详情。
        ingest_document_task.delay(doc.id)
    else:
        # 登记后台任务：响应返回后调用 ingest_document(会话工厂, 配置, 文档id)。
        # 传 session_factory 而不是当前 db，是因为后台任务执行时本次请求的
        # db 会话已经关闭，需要它自己新建会话。
        background_tasks.add_task(
            ingest_document, request.app.state.session_factory, settings, doc.id
        )
    # 立刻返回文档对象（status=pending），不等入库完成。
    return document_out(doc)


# 【接口】列出知识库下的全部文档。App 文档页打开/下拉刷新/轮询状态时调用。
# 请求：GET /api/v1/knowledge-bases/{kb_id}/documents
# 返回：{"items": [文档, ...]}，按创建时间倒序，每项含 status/chunk_count/error。
@router.get("/knowledge-bases/{kb_id}/documents")
def list_documents(
    kb_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    # 先校验知识库归属，避免越权看别人的文档列表。
    kb = get_owned_kb(db, user, kb_id)
    # 查该知识库下全部文档，新上传的排前面。
    docs = db.scalars(
        select(Document)
        .where(Document.knowledge_base_id == kb.id)
        .order_by(Document.created_at.desc())
    ).all()
    # 逐个转成接口格式返回。
    return {"items": [document_out(d) for d in docs]}


# 【接口】删除单个文档（原始文件 + 数据库记录 + 它的全部切片）。
# App 在文档列表滑动删除时调用。
# 请求：DELETE /api/v1/documents/{document_id}
# 返回：{"deleted": true}
@router.delete("/documents/{document_id}")
def delete_document(
    document_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 查文档并校验它属于当前用户（通过它所属的知识库判断）。
    doc = get_owned_document(db, user, document_id)
    # 先删存储里的原始文件（有路径才删）。
    if doc.storage_key:
        storage.delete_file(request.app.state.settings, doc.storage_key)
    db.delete(doc)  # cascades to chunks（级联删除该文档的全部切片）
    db.commit()     # 提交删除
    return {"deleted": True}


# --- 检索调试（只看召回结果，不调大模型） -----------------------------------------------------------
# 【接口】检索调试：只跑检索、不调大模型，看问题能召回哪些切片、分数多少。
# App 一般不用这个接口，它是给开发者调 RAG 效果用的（也可在 /docs 页面试）。
# 请求：POST /api/v1/knowledge-bases/{kb_id}/search，请求体 {"query": "...", "top_k": 5}
# 返回：{"results": [引用来源, ...]}，含文件名、页码、相关度分数、片段预览。
@router.post("/knowledge-bases/{kb_id}/search")
def search_kb(
    kb_id: str,
    body: SearchRequest,  # 请求体：query 问题文本、top_k 返回条数
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # 校验知识库归属。
    kb = get_owned_kb(db, user, kb_id)
    # 调用混合检索：问题向量化后找最相似切片，再与关键词分数加权排序。
    results = search(
        db,
        request.app.state.settings,
        kb.id,
        body.query,
        top_k=body.top_k,
        apply_threshold=False,  # debug endpoint shows raw ranking
        # 调试接口不做分数阈值过滤，这样能看到原始排名，
        # 方便判断"相关片段是没召回，还是分数太低被过滤了"。
    )
    # 把内部结果整理成公开格式（去掉全文内容，只留预览片段等）后返回。
    return {"results": public_sources(results)}
