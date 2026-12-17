"""文档切片（chunking）：把长文档切成约 900 字的小段。

为什么要切：1) Embedding 模型对长文本的语义表达会变糊；
2) 提问时只把最相关的几段喂给大模型，省 token、答得准；
3) 引用溯源要能定位到具体段落。

切法：优先按段落切，段落太长再按句子切，最后才硬切字符；
相邻切片之间保留 120 字重叠（overlap），避免一句话正好被切口
劈成两半导致两边都检索不到。切片不跨页，保证 PDF 页码准确。
"""

import re
from dataclasses import dataclass


@dataclass
class TextChunk:
    content: str
    page: int | None


_SENTENCE_RE = re.compile(r"(?<=[。！？.!?；;])\s*")


def _split_long(text: str, chunk_size: int) -> list[str]:
    """Break an over-long block into sentence-sized pieces."""
    pieces: list[str] = []
    for sentence in _SENTENCE_RE.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        while len(sentence) > chunk_size:
            pieces.append(sentence[:chunk_size])
            sentence = sentence[chunk_size:]
        if sentence:
            pieces.append(sentence)
    return pieces


# 单页切片：段落优先拼装，装不下就封存当前切片，并带 overlap 尾巴开新切片。
def chunk_page(text: str, page: int | None, chunk_size: int, overlap: int) -> list[TextChunk]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces: list[str] = []
    for para in paragraphs:
        if len(para) <= chunk_size:
            pieces.append(para)
        else:
            pieces.extend(_split_long(para, chunk_size))

    chunks: list[TextChunk] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}\n\n{piece}" if current else piece
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        if current:
            chunks.append(TextChunk(current, page))
            # 下一切片开头带上本切片尾部 overlap 字（重叠），防止关键句被切口劈开；
            # 尽量从句子边界开始带，避免半句话。
            tail = current[-overlap:] if overlap > 0 else ""
            cut = max(tail.rfind("。"), tail.rfind(". "), tail.rfind("\n"))
            if cut > 0:
                tail = tail[cut + 1 :].strip()
            current = f"{tail}\n\n{piece}" if tail else piece
            if len(current) > chunk_size:  # piece alone is near chunk_size
                current = piece
        else:
            current = piece
    if current.strip():
        chunks.append(TextChunk(current.strip(), page))
    return chunks


# 单页切片：段落优先拼装，装不下就封存当前切片，并带 overlap 尾巴开新切片。
def chunk_pages(
    pages: list[tuple[int | None, str]], chunk_size: int, overlap: int
) -> list[TextChunk]:
    chunks: list[TextChunk] = []
    for page, text in pages:
        chunks.extend(chunk_page(text, page, chunk_size, overlap))
    return chunks
