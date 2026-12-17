"""Embedding（向量化）：把文本变成一串数字向量，语义越接近向量越接近。

在 RAG 流水线中的位置：入库时把每个文档切片向量化存入数据库；
提问时把问题向量化，再去库里找最接近的切片——这是整个知识库问答
能"按意思找资料"而不是"按关键词匹配"的核心。

两种实现：
- OpenAICompatibleEmbedder：调用云端 /embeddings 接口（默认通义
  text-embedding-v4，中文效果好，1024 维）。任何 OpenAI 兼容服务都行。
- MockEmbedder：离线模拟实现。用特征哈希（feature hashing）把词和
  中文双字组合哈希进 1024 维向量。共享词汇越多余弦相似度越高，
  所以离线也能演示"按主题检索"；但它不懂同义词，不等于真实语义。
"""

import hashlib
import math
import re

import httpx

from .config import Settings

_WORD_RE = re.compile(r"[a-z0-9]+")
_CJK_RE = re.compile(r"[㐀-鿿぀-ヿ가-힯]")


# 提取文本特征词：英文单词 + 中文单字 + 中文双字组合。
# 双字组合（如「蓝牙」「断开」）比单字更能表达中文语义，是 Mock 向量和
# 关键词打分共同的基础。
def extract_terms(text: str) -> list[str]:
    """Terms used for both mock embedding and keyword-overlap scoring."""
    lowered = text.lower()
    terms = _WORD_RE.findall(lowered)
    cjk = _CJK_RE.findall(lowered)
    terms.extend(cjk)  # unigrams
    terms.extend(a + b for a, b in zip(cjk, cjk[1:]))  # bigrams carry meaning
    return terms


class EmbeddingError(Exception):
    pass


# Mock 向量化：特征哈希。每个词哈希到一个维度上累加（带正负号减少冲突），
# 最后 L2 归一化（向量长度变 1），这样余弦相似度就等于点积，算得快。
class MockEmbedder:
    name = "mock-embedding"

    def __init__(self, dim: int):
        self.dim = dim

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for term in extract_terms(text):
            digest = hashlib.md5(term.encode()).digest()
            index = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            # 中文双字组合和英文单词比单个汉字更能代表语义，权重给高一点。
            weight = 0.5 if len(term) == 1 and _CJK_RE.match(term) else 1.0
            vec[index] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            return vec
        return [v / norm for v in vec]


# 真实向量化：批量调用云端 /embeddings 接口。分批是因为各家接口对单次
# 输入条数有限制（通义 text-embedding-v4 单批最多 10 条）。
class OpenAICompatibleEmbedder:
    def __init__(self, settings: Settings):
        self._settings = settings
        self.name = settings.embedding_model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        s = self._settings
        url = s.embedding_base_url.rstrip("/") + "/embeddings"
        headers = {
            "Authorization": f"Bearer {s.effective_embedding_api_key}",
            "Content-Type": "application/json",
        }
        results: list[list[float]] = []
        try:
            with httpx.Client(timeout=s.ai_timeout_seconds) as client:
                for start in range(0, len(texts), s.embedding_batch_size):
                    batch = texts[start : start + s.embedding_batch_size]
                    resp = client.post(
                        url,
                        headers=headers,
                        json={"model": s.embedding_model, "input": batch},
                    )
                    if resp.status_code != 200:
                        raise EmbeddingError(
                            f"Embedding provider returned HTTP {resp.status_code}: "
                            f"{resp.text[:500]}"
                        )
                    data = sorted(resp.json()["data"], key=lambda d: d["index"])
                    results.extend(d["embedding"] for d in data)
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"Cannot reach embedding provider: {exc}") from exc
        for vec in results:
            if len(vec) != s.embedding_dim:
                raise EmbeddingError(
                    f"Embedding dimension {len(vec)} != configured "
                    f"EMBEDDING_DIM {s.embedding_dim}. Pick a model with "
                    f"{s.embedding_dim}-dim output or change the column."
                )
        return results


def build_embedder(settings: Settings):
    if settings.use_mock_embedding:
        return MockEmbedder(settings.embedding_dim)
    return OpenAICompatibleEmbedder(settings)
