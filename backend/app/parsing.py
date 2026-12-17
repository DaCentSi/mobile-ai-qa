"""文档解析：把上传的文件变成纯文本。

在 RAG 流水线中的位置：入库第一步。PDF 用 PyMuPDF 逐页提取
（保留页码，回答时能标注"第 X 页"）；DOCX 用 python-docx 提取
段落和表格；MD/TXT 直接按 UTF-8 读。扫描版 PDF（图片）没有
文字层，提取不到文本会明确报错——那需要 OCR，不在本项目范围。
"""

import io
import re


class ParseError(Exception):
    pass


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_document(data: bytes, filename: str) -> list[tuple[int | None, str]]:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "pdf":
        return _parse_pdf(data)
    if ext == "docx":
        return _parse_docx(data)
    if ext in ("md", "markdown", "txt"):
        return [(None, _clean(data.decode("utf-8", errors="replace")))]
    raise ParseError(f"Unsupported file type: .{ext} (use PDF, DOCX, MD or TXT)")


def _parse_pdf(data: bytes) -> list[tuple[int | None, str]]:
    import fitz  # PyMuPDF

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ParseError(f"Cannot open PDF: {exc}") from exc
    pages = []
    for i, page in enumerate(doc, start=1):
        text = _clean(page.get_text())
        if text:
            pages.append((i, text))
    if not pages:
        raise ParseError("PDF contains no extractable text (scanned image PDF?)")
    return pages


def _parse_docx(data: bytes) -> list[tuple[int | None, str]]:
    import docx  # python-docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ParseError(f"Cannot open DOCX: {exc}") from exc
    blocks = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                blocks.append(" | ".join(cells))
    text = _clean("\n\n".join(blocks))
    if not text:
        raise ParseError("DOCX contains no text")
    return [(None, text)]
