"""知识库与文档接口：建库、上传文档、查入库状态、删文档、检索调试。

上传接口只做三件事：校验文件类型和大小、存原件、把入库任务
丢到后台（BackgroundTasks 或 Celery），然后立刻返回文档对象
（状态 pending）。App 轮询文档列表，直到状态变 ready 或 failed。
search 接口是检索调试口：不经过大模型，直接看检索召回了什么、
分数多少，调 RAG 效果时先看这里。
"""

import mimetypes

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Request,
    UploadFile,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import storage
from ..deps import (
    document_out,
    get_current_user,
    get_db,
    get_owned_document,
    get_owned_kb,
    kb_out,
)
from ..ingestion import ingest_document
from ..models import Conversation, Document, KnowledgeBase, User
from ..retrieval import public_sources, search
from ..schemas import KnowledgeBaseCreate, SearchRequest

router = APIRouter(prefix="/api/v1", tags=["knowledge-bases"])

ALLOWED_EXTENSIONS = {"pdf", "docx", "md", "markdown", "txt"}


@router.post("/knowledge-bases")
def create_kb(
    body: KnowledgeBaseCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = KnowledgeBase(owner_id=user.id, name=body.name, description=body.description)
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb_out(db, kb)


@router.get("/knowledge-bases")
def list_kbs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    kbs = db.scalars(
        select(KnowledgeBase)
        .where(KnowledgeBase.owner_id == user.id)
        .order_by(KnowledgeBase.updated_at.desc())
    ).all()
    return {"items": [kb_out(db, kb) for kb in kbs]}


@router.get("/knowledge-bases/{kb_id}")
def get_kb(
    kb_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    return kb_out(db, get_owned_kb(db, user, kb_id))


@router.delete("/knowledge-bases/{kb_id}")
def delete_kb(
    kb_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = get_owned_kb(db, user, kb_id)
    settings = request.app.state.settings
    for doc in db.scalars(
        select(Document).where(Document.knowledge_base_id == kb.id)
    ).all():
        if doc.storage_key:
            storage.delete_file(settings, doc.storage_key)
    for conv in db.scalars(
        select(Conversation).where(Conversation.knowledge_base_id == kb.id)
    ).all():
        db.delete(conv)
    db.delete(kb)  # cascades to documents and chunks
    db.commit()
    return {"deleted": True}


# --- 文档上传 / 列表 / 删除 ---------------------------------------------------------------
@router.post("/knowledge-bases/{kb_id}/documents")
# 上传文档：校验 -> 存原件 -> 后台入库 -> 立刻返回。
# 不等入库完成才返回，否则大文件上传会让 App 长时间转圈甚至超时；
# App 靠轮询文档列表的 status 知道进度。
async def upload_document(
    kb_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = get_owned_kb(db, user, kb_id)
    settings = request.app.state.settings
    filename = file.filename or "unnamed"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: .{ext} (use PDF, DOCX, MD or TXT)",
        )
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB limit"
        )
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    doc = Document(
        knowledge_base_id=kb.id,
        filename=filename,
        content_type=file.content_type
        or mimetypes.guess_type(filename)[0]
        or "application/octet-stream",
        size_bytes=len(data),
        status="pending",
    )
    db.add(doc)
    db.flush()  # assign id before building the storage key
    doc.storage_key = storage.make_key(kb.id, doc.id, filename)
    storage.save_file(settings, doc.storage_key, data)
    db.commit()
    db.refresh(doc)

    if settings.redis_url:
        from ..tasks import ingest_document_task

        ingest_document_task.delay(doc.id)
    else:
        background_tasks.add_task(
            ingest_document, request.app.state.session_factory, settings, doc.id
        )
    return document_out(doc)


@router.get("/knowledge-bases/{kb_id}/documents")
def list_documents(
    kb_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    kb = get_owned_kb(db, user, kb_id)
    docs = db.scalars(
        select(Document)
        .where(Document.knowledge_base_id == kb.id)
        .order_by(Document.created_at.desc())
    ).all()
    return {"items": [document_out(d) for d in docs]}


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = get_owned_document(db, user, document_id)
    if doc.storage_key:
        storage.delete_file(request.app.state.settings, doc.storage_key)
    db.delete(doc)  # cascades to chunks
    db.commit()
    return {"deleted": True}


# --- 检索调试（只看召回结果，不调大模型） -----------------------------------------------------------
@router.post("/knowledge-bases/{kb_id}/search")
def search_kb(
    kb_id: str,
    body: SearchRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb = get_owned_kb(db, user, kb_id)
    results = search(
        db,
        request.app.state.settings,
        kb.id,
        body.query,
        top_k=body.top_k,
        apply_threshold=False,  # debug endpoint shows raw ranking
    )
    return {"results": public_sources(results)}
