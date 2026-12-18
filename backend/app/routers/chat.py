"""流式问答接口（SSE）：整个 RAG 的汇合点。

【这个文件在整个工程中的位置】
本文件只有一个接口 POST /api/v1/chat/stream，是 App 提问时调用的。
它把前面所有零件串起来：查会话历史（models）-> 检索相关切片
（retrieval.py）-> 组装提示词 -> 调大模型流式生成（llm_client.py）
-> 以 SSE 事件流逐段推回 App -> 保存回答到历史。
main.py 启动时把本文件的 router 注册到 FastAPI 应用上。

【什么是 SSE】Server-Sent Events，服务器单向推送的文本流协议：
响应不是一次性 JSON，而是不断发"event: 事件名\ndata: JSON\n\n"。
App 边收边显示，就有了打字机效果。本接口的事件顺序固定为
meta（会话信息）-> sources（引用来源）-> delta（回答片段，可多次）
-> done（完成）或 error（出错）。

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

# asyncio：Python 异步编程标准库，这里用 asyncio.sleep 做非阻塞等待
# （等待时不占线程，服务器能处理别的请求）。
import asyncio
# json：把 Python dict 转成 JSON 字符串，SSE 的 data 行需要它。
import json
# logging：打日志的标准库（类似 Android 的 Log），这里记录客户端断开等事件。
import logging
# AsyncIterator：类型标注，表示"异步迭代器"，即能用 async for 逐个取值的对象。
# 下面 event_stream() 就是一个异步生成器，逐段 yield 出 SSE 文本。
from collections.abc import AsyncIterator
# datetime/timezone：生成带时区的当前时间，更新会话的 updated_at 用。
from datetime import datetime, timezone

# 从 fastapi 导入零件：
# - APIRouter：路由分组器，把本文件的接口打包注册到主应用。
# - Depends：依赖注入声明，框架先执行依赖函数再把结果传进来
#   （如 user = Depends(get_current_user) 先验证登录再进函数）。
# - HTTPException：抛出后自动转成对应状态码的错误响应。
# - Request：原始请求对象，拿全局配置、判断客户端是否断开都靠它。
from fastapi import APIRouter, Depends, HTTPException, Request
# run_in_threadpool：把同步阻塞函数放到线程池执行，避免堵住异步事件循环。
from fastapi.concurrency import run_in_threadpool
# StreamingResponse：流式响应，内容逐段产生逐段发送，而不是攒完再发。
from fastapi.responses import StreamingResponse
# select：SQLAlchemy 查询构造器，用 Python 代码拼 SELECT 查询。
from sqlalchemy import select
# Session：数据库会话类型（仅作类型标注，实际对象由 Depends(get_db) 注入）。
from sqlalchemy.orm import Session

# 本工程模块（".." 表示上一级 app 包）：
# deps.py 的共用依赖：get_current_user 验证登录、get_db 给数据库会话、
# get_owned_kb / get_owned_conversation 查资源并校验属于当前用户。
from ..deps import get_current_user, get_db, get_owned_conversation, get_owned_kb
# llm_client.py：build_llm 按配置造大模型客户端（真实 API 或 Mock），
# LLMError 是调用大模型失败时抛的异常，not_found_answer 生成
# "知识库中没有相关信息"的标准回复（按问题语言）。
from ..llm_client import LLMError, build_llm, not_found_answer
# models.py 的表类：Conversation 会话、Message 消息、User 用户。
from ..models import Conversation, Message, User
# retrieval.py：search 做混合检索找相关切片，
# public_sources 把检索结果整理成可发给 App 的引用来源格式。
from ..retrieval import public_sources, search
# schemas.py 的 ChatRequest：提问请求体模型（knowledge_base_id、
# conversation_id 可选、message 问题文本），JSON 先校验再进函数。
from ..schemas import ChatRequest

# 创建本模块的日志记录器，名字会出现在日志里方便定位来源。
logger = logging.getLogger("mobile-ai-qa.chat")
# 创建路由器：本文件接口路径都以 /api/v1/chat 开头，
# tags 是接口文档（/docs）里的分组标签。
router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

# 系统提示词：RAG 的灵魂。约束大模型只能依据来源回答、必须标注引用、
# 来源里没有就明说没有。提示词写得越死，幻觉（瞎编）越少。
# 写法说明：相邻的字符串字面量会自动拼接成一整段（Python 语法特性），
# 这样长文本可以分行写、不用加 + 号。提示词用英文是因为对模型约束更稳，
# 最后一句要求它用提问的语言回答，所以中文提问仍是中文回答。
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
# 参数：history 历史消息对象列表，sources 检索到的来源 dict 列表，
# question 本次问题。返回：大模型接口要求的消息列表，
# 每条是 {"role": 角色, "content": 内容}，role 有 system/user/assistant。
# 函数名前的下划线 _ 表示"内部函数"，只在本文件内用（Python 约定）。
def _build_messages(
    history: list[Message], sources: list[dict], question: str
) -> list[dict]:
    # 把每个来源拼成 "[编号] (文件名, page 页码)\n切片全文" 的文本块，
    # 多个来源之间用空行分隔，组成给大模型看的"资料区"。
    # 这是生成器表达式 + join 的组合：括号里逐个生成每块文本，
    # "\n\n".join(...) 把它们用空行连成一整串。
    source_block = "\n\n".join(
        # f-string：{} 里放变量/表达式，运行时替换进字符串。
        f"[{s['index']}] ({s['filename']}"
        # 有页码（PDF）才拼 ", page X"，没有就拼空字符串。
        # 这是三元表达式：A if 条件 else B，条件成立取 A 否则取 B。
        + (f", page {s['page']}" if s["page"] else "")
        # 优先用切片全文 content，没有就用预览 snippet。
        # dict.get(键, 默认值)：键不存在时返回默认值，不会报错。
        + f")\n{s.get('content', s['snippet'])}"
        for s in sources  # 遍历每个来源生成一块文本
    )
    # 消息列表第一条永远是系统提示词（给大模型的角色与规则设定）。
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    # 把历史消息逐条转成 {role, content} 追加进来（生成器逐个产出）。
    # extend 是把一串元素逐个加到列表末尾（append 是加单个元素）。
    messages.extend({"role": m.role, "content": m.content} for m in history)
    # 最后一条是本次用户消息：资料区 + 问题一起发，
    # 大模型据此只依据资料回答并标注 [编号] 引用。
    messages.append(
        {
            "role": "user",
            "content": f"Sources:\n{source_block}\n\nQuestion: {question}",
        }
    )
    return messages


# 【接口】流式问答。App 在问答页点发送时调用，是本工程最核心的接口。
# 请求：POST /api/v1/chat/stream
#       请求体 {"knowledge_base_id": "...", "conversation_id": "...或不传",
#               "message": "问题文本"}；不传 conversation_id 表示新建会话。
# 返回：SSE 事件流，依次 meta -> sources -> delta（多次）-> done/error。
# async def：异步函数，内部用 await 等待检索和大模型生成，
# 等待期间不堵服务器，其他请求照常处理。
@router.post("/stream")
async def chat_stream(
    body: ChatRequest,  # 请求体，框架已校验并转成 ChatRequest 对象
    request: Request,   # 原始请求：拿配置、检测客户端断开用
    user: User = Depends(get_current_user),  # 依赖注入：先验证登录
    db: Session = Depends(get_db),           # 依赖注入：本次请求的数据库会话
):
    # 全局配置（历史条数、模型配置等），启动时挂在 app.state 上。
    settings = request.app.state.settings
    # 查知识库并校验归属，不存在或别人的直接抛 404。
    kb = get_owned_kb(db, user, body.knowledge_base_id)

    # 分两种情况确定本次会话：传了 conversation_id 是在已有会话里追问，
    # 没传是新开一个会话。
    if body.conversation_id:
        # 查会话并校验属于当前用户。
        conv = get_owned_conversation(db, user, body.conversation_id)
        # 会话必须属于本次提问的知识库，防止拿 A 库的会话问 B 库串话。
        if conv.knowledge_base_id != kb.id:
            raise HTTPException(
                status_code=404, detail="Conversation not found in this knowledge base"
            )
    else:
        # 新会话标题取问题前 40 个字符（去首尾空格、换行换成空格），
        # 问题为空时兜底 "New chat"。[:40] 是切片语法：取前 40 个字符。
        title = body.message.strip().replace("\n", " ")[:40] or "New chat"
        # 新建会话对象并落库，refresh 拿到数据库生成的 id。
        conv = Conversation(owner_id=user.id, knowledge_base_id=kb.id, title=title)
        db.add(conv)
        db.commit()
        db.refresh(conv)

    # 查最近的历史消息作为上下文：按时间倒序取 history_limit 条
    # （默认 6 条），再用 [::-1] 反转回正序（旧的在前、新的在后），
    # 大模型读起来才是正常对话顺序。注意此时本次问题还没存进去，
    # 所以历史里不含本次问题，下面单独保存、组装时单独追加。
    history = db.scalars(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(settings.history_limit)
    ).all()[::-1]

    # 保存本次用户消息到会话历史。
    db.add(Message(conversation_id=conv.id, role="user", content=body.message))
    # 更新会话的更新时间，会话列表按它排序（最近聊的在前）。
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()  # 提交：用户消息和会话时间一起落库

    # 检索是同步操作（查库 + 可能调 Embedding 接口），放线程池跑，
    # 避免堵住异步事件循环影响其他请求。
    # 这里定义一个内部小函数 _retrieve，稍后交给线程池执行；
    # 它用 session_factory 新开一个数据库会话（线程里不能共用请求的 db）。
    # with ... as session 是上下文管理器：用完自动关闭会话，类似 try-with-resources。
    def _retrieve() -> list[dict]:
        with request.app.state.session_factory() as session:
            return search(session, settings, kb.id, body.message)

    # await 等线程池里的检索完成，拿到相关来源列表（可能为空）。
    sources = await run_in_threadpool(_retrieve)
    # 按配置创建大模型客户端（配了 Key 用真实模型，没配用 Mock）。
    llm = build_llm(settings)
    # 把会话 id 存到局部变量：下面的生成器执行时请求可能已结束、
    # db 会话已关闭，不能再靠 conv 对象取 id，提前抄出来最稳妥。
    conversation_id = conv.id

    # 拼一条 SSE 事件文本：格式固定为 "event: 名字\ndata: JSON\n\n"，
    # 结尾的空行是 SSE 协议的事件分隔符，App 靠它切分事件。
    # ensure_ascii=False 让中文直接输出而不是 \uXXXX 转义。
    def sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    # 异步生成器：函数里有 yield，调用它不会立刻执行，
    # 而是每 yield 一段、StreamingResponse 就把那段发给 App，
    # 这正是流式打字机效果的实现方式。
    async def event_stream() -> AsyncIterator[str]:
        # 第一个事件 meta：告诉 App 本次会话 id（新会话时 App 靠它记住）
        # 和实际使用的模型名。
        yield sse("meta", {"conversation_id": conversation_id, "model": llm.name})
        # 第二个事件 sources：先把引用来源发过去，App 可先展示来源卡片，
        # 回答文字随后逐段到达。public_sources 去掉全文只留展示字段。
        yield sse("sources", {"sources": public_sources(sources)})
        # parts 收集回答的每个片段，最后拼成完整回答存历史。
        # list[str] 是类型标注：字符串列表（只给人和工具看，不影响运行）。
        parts: list[str] = []
        try:
            # 防幻觉分支：没检索到相关资料，根本不调大模型，
            # 直接把标准话术切成小段模拟流式发回。
            if not sources:
                reply = not_found_answer(body.message)
                # 每 4 个字符发一段，range(0, 长度, 4) 是步长为 4 的下标序列。
                for i in range(0, len(reply), 4):
                    parts.append(reply[i : i + 4])          # 存一份用于拼完整回答
                    yield sse("delta", {"content": reply[i : i + 4]})  # 发一段给 App
                    await asyncio.sleep(0.01)  # 稍等 10ms，营造打字机节奏且不堵服务器
            else:
                # 正常分支：组装提示词消息（系统词+历史+资料+问题）。
                messages = _build_messages(history, sources, body.message)
                # async for 逐段接收大模型流式生成的文字（delta）。
                # Mock 模型还会用到 sources 和问题来拼演示回答，真实模型忽略后两个参数。
                async for delta in llm.stream_chat(messages, sources, body.message):
                    # App 中途退出/断网就停止生成，省得白耗模型额度。
                    if await request.is_disconnected():
                        logger.info("client disconnected, stop streaming")
                        break
                    parts.append(delta)                        # 收集片段
                    yield sse("delta", {"content": delta})     # 立刻推给 App 显示
        except LLMError as exc:
            # 大模型调用失败（网络/额度/Key 错误等）：发 error 事件后结束，
            # App 收到后提示用户重试。as exc 是把异常对象命名为 exc 取错误信息。
            yield sse("error", {"message": str(exc)})
            return

        # 把收集的片段拼成完整回答并去掉首尾空白。
        answer = "".join(parts).strip()
        # 保存助手回答到历史（连同引用来源，App 重进会话能还原引用卡片）。
        # 用新会话写库，因为生成器执行时请求的 db 可能已关闭。
        with request.app.state.session_factory() as session:
            msg = Message(
                conversation_id=conversation_id,
                role="assistant",
                content=answer,
                sources=public_sources(sources),
            )
            session.add(msg)
            session.commit()
            session.refresh(msg)   # 拿到数据库生成的消息 id
            message_id = msg.id
        # 最后一个事件 done：通知 App 回答结束，带上会话和消息 id。
        yield sse(
            "done", {"conversation_id": conversation_id, "message_id": message_id}
        )

    # 返回流式响应：内容由 event_stream() 逐段产生。
    # media_type 声明这是 SSE 流；Cache-Control 禁止缓存；
    # X-Accel-Buffering: no 是告诉 Nginx 类代理不要攒批转发，
    # 否则打字机效果会被代理缓冲成一次性到达。
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
