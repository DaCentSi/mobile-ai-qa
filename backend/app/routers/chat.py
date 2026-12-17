"""流式问答接口（SSE）：整个 RAG 的汇合点。

一次提问的完整流程：
1. 校验知识库归属，保存用户消息；
2. 检索：问题向量化，在知识库里找最相关的切片（retrieval.py）；
3. 组装提示词：要求大模型只能依据编号来源回答并标注 [1][2] 引用；
4. 流式生成：通过 SSE 依次推送 meta -> sources -> delta... -> done，
   App 先显示引用来源，再逐字显示回答（打字机效果）；
5. 保存助手回答和引用来源到会话历史。

重要防幻觉设计：如果检索不到相关资料，直接回复"知识库中没有
相关信息"，根本不调用大模型——不给它瞎编的机会。
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db, get_owned_conversation, get_owned_kb
from ..llm_client import LLMError, build_llm, not_found_answer
from ..models import Conversation, Message, User
from ..retrieval import public_sources, search
from ..schemas import ChatRequest

logger = logging.getLogger("mobile-ai-qa.chat")
router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

# 系统提示词：RAG 的灵魂。约束大模型只能依据来源回答、必须标注引用、
# 来源里没有就明说没有。提示词写得越死，幻觉（瞎编）越少。
SYSTEM_PROMPT = (
    "You are a knowledge-base assistant. Answer the user's question using "
    "ONLY the numbered sources provided. Cite sources inline as [1], [2], "
    "matching the source numbers. If the sources do not contain the answer, "
    "say clearly that the knowledge base does not contain this information. "
    "Never invent facts beyond the sources. Answer in the same language as "
    "the user's question, clearly and concisely."
)


# 组装发给大模型的对话：系统提示词 + 最近几轮历史 + 本次来源和问题。
# 带历史是为了能追问（「那它怎么解决」里的「它」指上文）；只带最近 6 条
# 是控制 token 成本，太久远的对话对当前问题帮助有限。
def _build_messages(
    history: list[Message], sources: list[dict], question: str
) -> list[dict]:
    source_block = "\n\n".join(
        f"[{s['index']}] ({s['filename']}"
        + (f", page {s['page']}" if s["page"] else "")
        + f")\n{s.get('content', s['snippet'])}"
        for s in sources
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend({"role": m.role, "content": m.content} for m in history)
    messages.append(
        {
            "role": "user",
            "content": f"Sources:\n{source_block}\n\nQuestion: {question}",
        }
    )
    return messages


@router.post("/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    settings = request.app.state.settings
    kb = get_owned_kb(db, user, body.knowledge_base_id)

    if body.conversation_id:
        conv = get_owned_conversation(db, user, body.conversation_id)
        if conv.knowledge_base_id != kb.id:
            raise HTTPException(
                status_code=404, detail="Conversation not found in this knowledge base"
            )
    else:
        title = body.message.strip().replace("\n", " ")[:40] or "New chat"
        conv = Conversation(owner_id=user.id, knowledge_base_id=kb.id, title=title)
        db.add(conv)
        db.commit()
        db.refresh(conv)

    history = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(settings.history_limit)
    ).all()[::-1]

    db.add(Message(conversation_id=conv.id, role="user", content=body.message))
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()

    # 检索是同步操作（查库 + 可能调 Embedding 接口），放线程池跑，
    # 避免堵住异步事件循环影响其他请求。
    def _retrieve() -> list[dict]:
        with request.app.state.session_factory() as session:
            return search(session, settings, kb.id, body.message)

    sources = await run_in_threadpool(_retrieve)
    llm = build_llm(settings)
    conversation_id = conv.id

    def sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def event_stream() -> AsyncIterator[str]:
        yield sse("meta", {"conversation_id": conversation_id, "model": llm.name})
        yield sse("sources", {"sources": public_sources(sources)})
        parts: list[str] = []
        try:
            if not sources:
                reply = not_found_answer(body.message)
                for i in range(0, len(reply), 4):
                    parts.append(reply[i : i + 4])
                    yield sse("delta", {"content": reply[i : i + 4]})
                    await asyncio.sleep(0.01)
            else:
                messages = _build_messages(history, sources, body.message)
                async for delta in llm.stream_chat(messages, sources, body.message):
                    if await request.is_disconnected():
                        logger.info("client disconnected, stop streaming")
                        break
                    parts.append(delta)
                    yield sse("delta", {"content": delta})
        except LLMError as exc:
            yield sse("error", {"message": str(exc)})
            return

        answer = "".join(parts).strip()
        with request.app.state.session_factory() as session:
            msg = Message(
                conversation_id=conversation_id,
                role="assistant",
                content=answer,
                sources=public_sources(sources),
            )
            session.add(msg)
            session.commit()
            session.refresh(msg)
            message_id = msg.id
        yield sse(
            "done", {"conversation_id": conversation_id, "message_id": message_id}
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
