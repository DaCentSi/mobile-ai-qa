"""大模型调用层（LLM）：把检索到的资料 + 问题发给大模型，流式收回答。

在 RAG 流水线中的位置：最后一步生成。提示词（prompt）由 chat 路由
组装好（包含编号来源），这里只负责传输：调用 OpenAI 兼容的
/chat/completions 接口，逐段转发 SSE 流式增量，让 App 有打字机效果。

MockLLM 是离线模拟：直接摘录最相关切片拼成带 [1] 引用的回答，
没配 API Key 时也能完整演示。注意 API Key 只存在服务端.env，
移动端永远接触不到——这正是需要后端的主要原因之一。

流式输出和 SSE 是什么？
大模型生成回答是逐字蹦出来的（像人打字），如果等它全部写完
再返回，用户要盯着空白等十几秒。流式输出就是边生成边推送，
App 边收边显示，打字机效果。
SSE（Server-Sent Events）是实现推送的一种 HTTP 协议：
服务端保持连接不关闭，一行行发 "data: {...}" 格式的事件。
本文件负责"从大模型厂商收 SSE"，chat 路由再转发给 App。
"""

# asyncio：标准库异步编程框架；Mock 模型用 asyncio.sleep 模拟逐字延迟
# （异步等待不阻塞其他请求，类似移动端的协程 delay）。
import asyncio
# json：标准库 JSON 编解码，解析厂商 SSE 里每行的数据。
import json
# re：正则表达式，判断问题是不是中文。
import re
# AsyncIterator：类型标注，表示"异步迭代器"——
# 能用 async for 逐个取值的东西，流式函数的返回类型。
from collections.abc import AsyncIterator

# httpx：HTTP 客户端库，这里用它的异步版发流式请求。
import httpx

# 项目配置（API Key、模型名、接口地址）。
from .config import Settings

# 中文字符正则（基本汉字区），判断提问语言用。
_CJK_RE = re.compile(r"[㐀-鿿]")


# 判断文本是否含中文：search 找到任一汉字就返回匹配对象，
# bool() 把"找到/没找到"转成 True/False。
def is_chinese(text: str) -> bool:
    return bool(_CJK_RE.search(text))


# 检索不到相关资料时的标准回复。按提问语言返回中/英文，
# 明确告诉用户知识库里没有，而不是让大模型凭自身知识回答。
# 这是防"幻觉"（AI 一本正经瞎编）的关键：没资料就直说没资料。
def not_found_answer(question: str) -> str:
    # 中文问题回中文。
    if is_chinese(question):
        return "知识库中没有找到与这个问题相关的信息，无法基于现有文档回答。你可以换个问法，或先上传相关文档。"
    # 英文问题回英文；相邻字符串字面量会自动拼接成一整句。
    return (
        "The knowledge base does not contain information relevant to this "
        "question. Try rephrasing, or upload a relevant document first."
    )


# 大模型调用失败时抛的自定义异常（网络错误、厂商报错等）。
class LLMError(Exception):
    pass


# Mock 大模型：摘录最相关切片拼成带引用编号的回答，离线演示完整链路。
# 它和真实模型有相同的 stream_chat 接口，上层代码不用区分。
class MockLLM:
    # 模型名，/health 和问答 meta 事件里展示。
    name = "mock"

    # 流式回答：async def 定义异步函数；函数里有 yield，
    # 所以它不是普通函数而是"异步生成器"——调用后用 async for
    # 逐段取值，每 yield 一段上层就立刻收到一段（打字机效果）。
    # 参数：messages 对话消息列表（Mock 不用）、sources 检索来源、
    # question 用户问题。逐段产出回答文本片段。
    async def stream_chat(
        self, messages: list[dict], sources: list[dict], question: str
    ) -> AsyncIterator[str]:
        # 没有来源：直接用"没找到"标准回复。
        if not sources:
            reply = not_found_answer(question)
        else:
            # 取相关度最高的第一条来源。
            top = sources[0]
            # 摘要压平空白：split() 按空白切词再用单个空格 join，
            # 去掉换行和多余空格；截取前 220 字。
            snippet = " ".join(top["snippet"].split())[:220]
            # 中文问题拼中文回答。
            if is_chinese(question):
                # f-string 把文件名和摘要嵌进模板，[1] 是引用编号。
                reply = (
                    f"根据知识库中的《{top['filename']}》[1]：{snippet}"
                )
                # 有第二条来源就再补充一段，引用编号 [2]。
                if len(sources) > 1:
                    second = " ".join(sources[1]["snippet"].split())[:140]
                    # += 在原字符串后追加；\n\n 是空行分段。
                    reply += f"\n\n另外，相关内容还提到 [2]：{second}"
                # 附上说明：这是 Mock 回答，配 Key 后换真实模型。
                reply += (
                    "\n\n（这是离线 Mock 模型基于检索片段生成的示例回答；"
                    "在 backend/.env 配置 AI_API_KEY 后将由真实大模型生成。）"
                )
            else:
                # 英文问题拼英文回答，结构同上。
                # \" 是转义的双引号（字符串本身用双引号包裹）。
                reply = f"According to \"{top['filename']}\" in the knowledge base [1]: {snippet}"
                if len(sources) > 1:
                    second = " ".join(sources[1]["snippet"].split())[:140]
                    reply += f"\n\nRelated content also notes [2]: {second}"
                reply += (
                    "\n\n(Mock model answer composed from retrieved snippets; "
                    "set AI_API_KEY in backend/.env for a real LLM.)"
                )
        # 切成小段逐段推送，模拟真实模型的逐字流式输出。
        # range(0, 总长, 4) 每 4 个字一段；yield 把这一段交给上层；
        # await asyncio.sleep(0.01) 异步等 10 毫秒再发下一段，
        # 等待期间服务器能处理其他请求（不阻塞）。
        for i in range(0, len(reply), 4):
            yield reply[i : i + 4]
            await asyncio.sleep(0.01)


# 真实大模型：流式调用 /chat/completions，逐段转发增量文本（delta）。
# 厂商返回的也是 SSE 格式，这里解析后统一成纯文本增量给上层。
# DeepSeek/通义/OpenAI/Ollama 都兼容这套接口，换厂商只改.env。
class OpenAICompatibleLLM:
    # 构造函数：保存配置，模型名取配置。
    def __init__(self, settings: Settings):
        self._settings = settings
        self.name = settings.ai_model

    # 流式问答：把 messages 发给厂商，逐段 yield 回答增量。
    # sources/question 参数真实模型用不到（资料已拼进 messages），
    # 保留是为了和 MockLLM 接口一致，上层统一调用。
    async def stream_chat(
        self, messages: list[dict], sources: list[dict], question: str
    ) -> AsyncIterator[str]:
        # 配置短别名。
        s = self._settings
        # 拼接口地址（去末尾斜杠防双斜杠）。
        url = s.ai_base_url.rstrip("/") + "/chat/completions"
        # 请求头：Bearer 令牌带 API Key + JSON 内容类型。
        headers = {
            "Authorization": f"Bearer {s.ai_api_key}",
            "Content-Type": "application/json",
        }
        # 请求体：模型名、消息列表、stream=True 开启流式返回。
        payload = {"model": s.ai_model, "messages": messages, "stream": True}
        # try 包住网络调用，网络错误统一转 LLMError。
        try:
            # async with 管理异步 HTTP 客户端，结束自动关连接。
            async with httpx.AsyncClient(timeout=s.ai_timeout_seconds) as client:
                # client.stream 发起流式请求：响应不一次性下载，
                # 而是边到边读，这正是打字机效果的前提。
                async with client.stream(
                    "POST", url, headers=headers, json=payload
                ) as resp:
                    # 状态码非 200：读完错误响应体，抛错带上前 500 字。
                    # await 表示等这个异步操作完成（读响应体需要等网络）。
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", "replace")
                        raise LLMError(
                            f"LLM provider returned HTTP {resp.status_code}: {body[:500]}"
                        )
                    # 逐行读 SSE 流：async for 异步迭代每一行。
                    # 厂商每行形如 data: {"choices":[{"delta":{"content":"你"}}]}
                    async for line in resp.aiter_lines():
                        # 不是 data: 开头的行（空行/心跳）跳过。
                        if not line.startswith("data:"):
                            continue
                        # 去掉 "data:" 前缀（line[5:] 从第 5 个字符起）
                        # 并去掉首尾空白，剩下纯 JSON 或 [DONE]。
                        data = line[5:].strip()
                        # [DONE] 是厂商约定的流结束标记，跳出循环。
                        if data == "[DONE]":
                            break
                        # 解析这一行的 JSON，取出增量文本 delta.content。
                        try:
                            # json.loads 把 JSON 字符串转成 Python 字典。
                            chunk = json.loads(data)
                            # 逐层取值：choices[0] 第一个候选，
                            # ["delta"] 增量对象，.get("content") 取文本
                            # （取不到返回 None，or "" 兜底成空串）。
                            delta = chunk["choices"][0]["delta"].get("content") or ""
                        except (json.JSONDecodeError, KeyError, IndexError):
                            # 某一行格式异常就跳过这一行，不中断整个回答。
                            # except 后括号里是"任一异常都捕获"的写法。
                            continue
                        # 有实际文本才向上层 yield（有些增量是空的，如角色声明）。
                        if delta:
                            yield delta
        except httpx.HTTPError as exc:
            # 网络层错误（连不上/超时）转成业务异常。
            raise LLMError(f"Cannot reach LLM provider: {exc}") from exc


# 工厂函数：按配置决定用 Mock 还是真实大模型（没配 Key 用 Mock）。
def build_llm(settings: Settings):
    if settings.use_mock_llm:
        return MockLLM()
    return OpenAICompatibleLLM(settings)
