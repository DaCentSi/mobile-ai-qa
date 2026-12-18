"""文档切片（chunking）：把长文档切成约 900 字的小段。

为什么要切：1) Embedding 模型对长文本的语义表达会变糊；
2) 提问时只把最相关的几段喂给大模型，省 token、答得准；
3) 引用溯源要能定位到具体段落。

切法：优先按段落切，段落太长再按句子切，最后才硬切字符；
相邻切片之间保留 120 字重叠（overlap），避免一句话正好被切口
劈成两半导致两边都检索不到。切片不跨页，保证 PDF 页码准确。

打个比方：整本书不能整本塞给 AI 回答问题，
切片就是把书拆成一张张卡片，每张卡片写一段完整意思。
提问时先找出最相关的几张卡片，再让 AI 根据卡片回答。
卡片太小意思不完整，太大又混入无关内容，900 字是经验平衡值。
"""

# re：正则表达式，用于按段落/句子边界切分文本。
import re
# dataclass：装饰器，自动给类生成 __init__ 等样板代码，
# 适合"只是装数据的类"（类似 Kotlin 的 data class）。
from dataclasses import dataclass


# 一个切片的数据结构：文字内容 + 来源页码。
# @dataclass 放在类上方，Python 会自动生成构造函数，
# 于是 TextChunk("文字", 3) 就能创建对象，.content/.page 取值。
@dataclass
class TextChunk:
    # 切片文字。
    content: str
    # 来源页码（PDF 有，MD/TXT 为 None）。
    page: int | None


# 句子切分正则：在句号/问号/感叹号/分号（中英文）之后切开。
# (?<=...) 是"后顾断言"：切分点在标点之后，但标点本身保留在前一句；
# \s* 表示顺带吃掉标点后的空白。re.compile 预编译正则，重复用更快。
# 变量名全大写表示常量；前导下划线表示模块内部使用。
_SENTENCE_RE = re.compile(r"(?<=[。！？.!?；;])\s*")


# 把超长段落拆成句子大小的碎片。参数：文本、切片上限字数。
# 返回碎片字符串列表，每片都不超过 chunk_size。
def _split_long(text: str, chunk_size: int) -> list[str]:
    """Break an over-long block into sentence-sized pieces."""
    # 收集碎片的空列表；list[str] 标注"字符串列表"。
    pieces: list[str] = []
    # 用句子正则把段落切成一句一句，逐句处理。
    for sentence in _SENTENCE_RE.split(text):
        # 去掉句子首尾空白。
        sentence = sentence.strip()
        # 空句跳过（continue = 跳到下一轮循环）。
        if not sentence:
            continue
        # 极端情况：一句话本身就超长（无标点的长串），只能硬切字符。
        # while 循环：只要还超长，就切下前 chunk_size 字作为一片。
        while len(sentence) > chunk_size:
            # sentence[:chunk_size] 是切片语法：取前 chunk_size 个字符。
            pieces.append(sentence[:chunk_size])
            # sentence[chunk_size:] 取剩余部分，继续判断是否还超长。
            sentence = sentence[chunk_size:]
        # 剩余部分非空则作为一片。
        if sentence:
            pieces.append(sentence)
    return pieces


# 单页切片：段落优先拼装，装不下就封存当前切片，并带 overlap 尾巴开新切片。
# 参数：本页文本、页码、切片上限、重叠字数。返回 TextChunk 列表。
# 思路像装箱：逐个往当前箱子（current）里放段落，放不下就封箱开新箱，
# 新箱开头先放上一箱的尾巴（重叠），保证切口处的意思不断裂。
def chunk_page(text: str, page: int | None, chunk_size: int, overlap: int) -> list[TextChunk]:
    # 按空行切段落：正则 \n\s*\n 表示"换行+可选空白+换行"即空行；
    # 列表推导式同时 strip 并过滤掉空段落。
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    # 把段落整理成"碎片"：不超长的段落整段保留，超长的拆成句子碎片。
    pieces: list[str] = []
    for para in paragraphs:
        # len() 取字符串长度（字符数）。
        if len(para) <= chunk_size:
            pieces.append(para)
        else:
            # extend 把列表里的元素逐个加入（区别于 append 加整个列表）。
            pieces.extend(_split_long(para, chunk_size))

    # 切片结果列表。
    chunks: list[TextChunk] = []
    # current 是"正在拼装的当前切片"文字，初始为空。
    current = ""
    # 逐个碎片尝试装进当前切片。
    for piece in pieces:
        # 试拼：current 非空时用空行连接，否则 candidate 就是 piece 本身。
        # f"{current}\n\n{piece}" 是 f-string 拼接。
        candidate = f"{current}\n\n{piece}" if current else piece
        # 装得下：更新 current，继续下一个碎片。
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        # 装不下：如果 current 已有内容，先把它封存为一个切片。
        if current:
            chunks.append(TextChunk(current, page))
            # 下一切片开头带上本切片尾部 overlap 字（重叠），防止关键句被切口劈开；
            # 尽量从句子边界开始带，避免半句话。
            # current[-overlap:] 取尾部 overlap 个字符（负数下标从末尾数）。
            tail = current[-overlap:] if overlap > 0 else ""
            # 在尾巴里找最后一个句号/换行位置，max 取三者中最大的下标；
            # rfind 从右边找，找不到返回 -1。
            cut = max(tail.rfind("。"), tail.rfind(". "), tail.rfind("\n"))
            # 找到了句子边界：只保留边界之后的部分，避免带半句话。
            if cut > 0:
                tail = tail[cut + 1 :].strip()
            # 新切片 = 重叠尾巴 + 当前碎片（尾巴为空则直接是碎片）。
            current = f"{tail}\n\n{piece}" if tail else piece
            # 若加上尾巴反而超长（碎片本身就接近上限），放弃尾巴只留碎片。
            if len(current) > chunk_size:  # piece alone is near chunk_size
                current = piece
        else:
            # current 为空却装不下（碎片本身超长，理论上已被拆小，兜底处理）。
            current = piece
    # 循环结束，把最后正在拼装的 current 也封存（非空才存）。
    if current.strip():
        chunks.append(TextChunk(current.strip(), page))
    return chunks


# 单页切片：段落优先拼装，装不下就封存当前切片，并带 overlap 尾巴开新切片。
# （注：上面这行注释是历史遗留，本函数实际是"整篇文档切片"入口。）
# 参数：逐页文本列表 [(页码, 文本),...]、切片上限、重叠字数。
# 返回全文档的切片列表。逐页切、不跨页，保证每个切片页码准确。
def chunk_pages(
    pages: list[tuple[int | None, str]], chunk_size: int, overlap: int
) -> list[TextChunk]:
    # 汇总所有页切片的列表。
    chunks: list[TextChunk] = []
    # 逐页处理：for page, text in pages 是元组解包。
    for page, text in pages:
        # 把这一页切出的切片全部并入总列表。
        chunks.extend(chunk_page(text, page, chunk_size, overlap))
    return chunks
