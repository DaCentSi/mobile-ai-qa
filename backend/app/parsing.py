"""文档解析：把上传的文件变成纯文本。

在 RAG 流水线中的位置：入库第一步。PDF 用 PyMuPDF 逐页提取
（保留页码，回答时能标注"第 X 页"）；DOCX 用 python-docx 提取
段落和表格；MD/TXT 直接按 UTF-8 读。扫描版 PDF（图片）没有
文字层，提取不到文本会明确报错——那需要 OCR，不在本项目范围。

为什么解析的输出是"逐页文本列表"？
返回值形如 [(1, "第一页文字..."), (2, "第二页文字...")]，
每项是 (页码, 该页文本)。保留页码是为了引用溯源：
AI 回答时能告诉用户"这句话出自《手册》第 3 页"。
没有页码概念的格式（Word/MD/TXT）页码填 None（Python 的"空"）。
"""

# io：标准库的输入输出工具，这里用 BytesIO 把"内存里的字节"
# 伪装成"文件对象"，因为有些解析库只接受文件、不接受字节串。
import io
# re：标准库的正则表达式模块，用模式匹配批量清理文本。
import re


# 自定义异常类型：解析失败时抛它，上层（ingestion.py）捕获后
# 把文档标为 failed 并把错误原因显示给用户。
# 继承 Exception 是 Python 自定义异常的标准写法；类体 pass 表示
# 不加额外逻辑，错误信息直接用 Exception 自带的机制传递。
class ParseError(Exception):
    pass


# 清理文本：统一换行、压缩多余空格和空行、去掉首尾空白。
# 参数 text 是原始文本，返回清理后的文本。
# 为什么要清理：PDF 提取的文字常带奇怪的空格和连续空行，
# 清理后切片更规整，向量化效果也更好。
def _clean(text: str) -> str:
    # 把 Windows 换行 \r\n 和旧式 \r 统一成 \n（链式调用 replace 两次）。
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 正则 [ \t]+ 表示"一个或多个空格/制表符"，替换成单个空格。
    text = re.sub(r"[ \t]+", " ", text)
    # 正则 \n{3,} 表示"3 个以上连续换行"，压缩成两个（即一个空行，段落分隔）。
    text = re.sub(r"\n{3,}", "\n\n", text)
    # strip() 去掉首尾空白后返回。
    return text.strip()


# 解析入口：根据文件扩展名分发到对应的解析函数。
# 参数 data 是文件内容的字节串（bytes），filename 是原始文件名。
# 返回 [(页码或 None, 文本),...] 列表。
# list[tuple[int | None, str]] 是类型标注：列表里装的是二元组，
# 第一个元素是整数或 None，第二个是字符串。
def parse_document(data: bytes, filename: str) -> list[tuple[int | None, str]]:
    # 取扩展名：rsplit(".", 1) 从右边按 "." 切一次，[-1] 取最后一段；
    # lower() 转小写（PDF 和 pdf 一视同仁）；文件名没点时扩展名为空串。
    # 这是 Python 的条件表达式：A if 条件 else B。
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    # PDF 走逐页解析。
    if ext == "pdf":
        return _parse_pdf(data)
    # Word 文档走段落+表格解析。
    if ext == "docx":
        return _parse_docx(data)
    # Markdown/纯文本本身就是文本，直接按 UTF-8 解码成字符串；
    # errors="replace" 表示遇到无法解码的字节用 � 代替而不是报错。
    # 返回单元素列表，页码 None。
    if ext in ("md", "markdown", "txt"):
        return [(None, _clean(data.decode("utf-8", errors="replace")))]
    # 不支持的格式：抛自定义异常，f"..." 是 f-string，把变量嵌进字符串。
    raise ParseError(f"Unsupported file type: .{ext} (use PDF, DOCX, MD or TXT)")


# 解析 PDF：逐页提取文字，保留页码。参数是文件字节，返回逐页列表。
def _parse_pdf(data: bytes) -> list[tuple[int | None, str]]:
    import fitz  # PyMuPDF

    # try/except：尝试打开 PDF；失败（如文件损坏）就转成 ParseError 抛出。
    try:
        # stream=data 表示从内存字节打开（不落盘）；filetype 指定格式。
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        # "raise... from exc" 保留原始错误链，方便排查；
        # exc 是捕获到的异常对象。
        raise ParseError(f"Cannot open PDF: {exc}") from exc
    # 收集每页文本的列表，先建空列表。
    pages = []
    # enumerate(doc, start=1)：遍历每一页的同时给出页码（从 1 开始数，
    # 符合人看 PDF 的习惯）。for i, page in... 是元组解包。
    for i, page in enumerate(doc, start=1):
        # get_text() 提取该页文字层文本，再清理。
        text = _clean(page.get_text())
        # 空页（纯图片页）跳过，不产生空切片。
        if text:
            # append 把 (页码, 文本) 二元组加到列表末尾。
            pages.append((i, text))
    # 一页文字都没提取到：大概率是扫描版图片 PDF，明确报错而不是假装成功。
    if not pages:
        raise ParseError("PDF contains no extractable text (scanned image PDF?)")
    return pages


# 解析 DOCX：提取段落和表格文字。Word 没有固定页码概念，页码返回 None。
def _parse_docx(data: bytes) -> list[tuple[int | None, str]]:
    import docx  # python-docx

    try:
        # docx.Document 需要文件对象，io.BytesIO(data) 把字节包装成文件。
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ParseError(f"Cannot open DOCX: {exc}") from exc
    # 列表推导式：遍历所有段落，只保留非空段落的文字。
    # [表达式 for 变量 in 序列 if 条件] 是 Python 的简洁循环写法。
    blocks = [p.text for p in document.paragraphs if p.text.strip()]
    # 表格里的文字也要提取（手册类文档常把关键参数放表格里）。
    for table in document.tables:
        # 逐行处理。
        for row in table.rows:
            # 收集该行每个非空单元格的文字（strip 去首尾空白）。
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            # 整行有内容才保留。
            if cells:
                # 用 " | " 把单元格拼成一行，如「电压 | 220V | 频率 | 50Hz」。
                blocks.append(" | ".join(cells))
    # 所有段落用空行连接成全文，再清理。
    text = _clean("\n\n".join(blocks))
    # 空文档报错。
    if not text:
        raise ParseError("DOCX contains no text")
    # 返回单元素列表：(无页码, 全文)。
    return [(None, text)]
