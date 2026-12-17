"""大模型调用层（LLM）：把检索到的资料 + 问题发给大模型，流式收回答。

在 RAG 流水线中的位置：最后一步生成。提示词（prompt）由 chat 路由
组装好（包含编号来源），这里只负责传输：调用 OpenAI 兼容的
/chat/completions 接口，逐段转发 SSE 流式增量，让 App 有打字机效果。

MockLLM 是离线模拟：直接摘录最相关切片拼成带 [1] 引用的回答，
没配 API Key 时也能完整演示。注意 API Key 只存在服务端 .env，
移动端永远接触不到——这正是需要后端的主要原因之一。
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator

import httpx

from .config import Settings

_CJK_RE = re.compile(r"[㐀-鿿]")


def is_chinese(text: str) -> bool:
    return bool(_CJK_RE.search(text))


# 检索不到相关资料时的标准回复。按提问语言返回中/英文，
# 明确告诉用户知识库里没有，而不是让大模型凭自身知识回答。
def not_found_answer(question: str) -> str:
    if is_chinese(question):
        return "知识库中没有找到与这个问题相关的信息，无法基于现有文档回答。你可以换个问法，或先上传相关文档。"
    return (
        "The knowledge base does not contain information relevant to this "
        "question. Try rephrasing, or upload a relevant document first."
    )


class LLMError(Exception):
    pass


# Mock 大模型：摘录最相关切片拼成带引用编号的回答，离线演示完整链路。
class MockLLM:
    name = "mock"

    async def stream_chat(
        self, messages: list[dict], sources: list[dict], question: str
    ) -> AsyncIterator[str]:
        if not sources:
            reply = not_found_answer(question)
        else:
            top = sources[0]
            snippet = " ".join(top["snippet"].split())[:220]
            if is_chinese(question):
                reply = (
                    f"根据知识库中的《{top['filename']}》[1]：{snippet}"
                )
                if len(sources) > 1:
                    second = " ".join(sources[1]["snippet"].split())[:140]
                    reply += f"\n\n另外，相关内容还提到 [2]：{second}"
                reply += (
                    "\n\n（这是离线 Mock 模型基于检索片段生成的示例回答；"
                    "在 backend/.env 配置 AI_API_KEY 后将由真实大模型生成。）"
                )
            else:
                reply = f"According to \"{top['filename']}\" in the knowledge base [1]: {snippet}"
                if len(sources) > 1:
                    second = " ".join(sources[1]["snippet"].split())[:140]
                    reply += f"\n\nRelated content also notes [2]: {second}"
                reply += (
                    "\n\n(Mock model answer composed from retrieved snippets; "
                    "set AI_API_KEY in backend/.env for a real LLM.)"
                )
        # 切成小段逐段推送，模拟真实模型的逐字流式输出。
        for i in range(0, len(reply), 4):
            yield reply[i : i + 4]
            await asyncio.sleep(0.01)


# 真实大模型：流式调用 /chat/completions，逐段转发增量文本（delta）。
# 厂商返回的也是 SSE 格式，这里解析后统一成纯文本增量给上层。
class OpenAICompatibleLLM:
    def __init__(self, settings: Settings):
        self._settings = settings
        self.name = settings.ai_model

    async def stream_chat(
        self, messages: list[dict], sources: list[dict], question: str
    ) -> AsyncIterator[str]:
        s = self._settings
        url = s.ai_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {s.ai_api_key}",
            "Content-Type": "application/json",
        }
        payload = {"model": s.ai_model, "messages": messages, "stream": True}
        try:
            async with httpx.AsyncClient(timeout=s.ai_timeout_seconds) as client:
                async with client.stream(
                    "POST", url, headers=headers, json=payload
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", "replace")
                        raise LLMError(
                            f"LLM provider returned HTTP {resp.status_code}: {body[:500]}"
                        )
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                            delta = chunk["choices"][0]["delta"].get("content") or ""
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                        if delta:
                            yield delta
        except httpx.HTTPError as exc:
            raise LLMError(f"Cannot reach LLM provider: {exc}") from exc


def build_llm(settings: Settings):
    if settings.use_mock_llm:
        return MockLLM()
    return OpenAICompatibleLLM(settings)
