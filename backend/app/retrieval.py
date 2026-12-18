"""混合检索（retrieval）：根据问题从知识库里找出最相关的切片。

在 RAG 流水线中的位置：提问时先检索、后生成。检索质量直接决定
回答质量——找错资料，大模型再强也只能答错或瞎编。

打分方式：向量余弦相似度（语义）占 75% + 关键词重叠率占 25%。
纯向量检索对专有名词、编号、错误码这类精确词不敏感，混入关键词
分数能补上这个短板，这叫 hybrid search（混合检索）。
PostgreSQL 上用 pgvector 的 <=> 余弦距离运算符 + HNSW 索引在
数据库内快速找候选；SQLite lite 模式在 Python 里逐个算余弦，
数据量小的时候完全够用。

余弦相似度是什么？
两个向量可以看成空间里两支箭，余弦相似度衡量它们方向有多接近：
1 = 方向完全相同（意思极像），0 = 垂直（不相关），-1 = 方向相反。
只看方向不看长度，所以一句话和一整段话也能比。
检索就是把问题向量和每个切片向量算余弦，取分数最高的几个。
"""

# math：数学函数，算余弦时开平方求向量长度。
import math

# select：SQLAlchemy 的查询构造器（用 Python 代码拼 SELECT 语句）；
# text：写原生 SQL 时用（pgvector 的 <=> 运算符 ORM 表达不了）。
from sqlalchemy import select, text
# Session：数据库会话，一次请求/任务内的数据库操作都通过它进行。
from sqlalchemy.orm import Session

# 项目配置（top_k、分数门槛、数据库类型等）。
from .config import Settings
# 向量化工厂 + 特征词提取（关键词打分用）。
from .embeddings import build_embedder, extract_terms
# 切片表和文档表模型。
from .models import Chunk, Document

# 混合打分权重：向量（语义）0.75 + 关键词（精确词）0.25。
VECTOR_WEIGHT = 0.75
KEYWORD_WEIGHT = 0.25
# 返回给客户端的引用摘要最多 300 字（全文只给大模型，不下发客户端）。
SNIPPET_CHARS = 300


# 关键词重叠率：问题里的特征词有多少出现在切片里，范围 0~1。
# 参数 query_terms 是问题特征词集合，content 是切片全文。
def _keyword_score(query_terms: set[str], content: str) -> float:
    # 问题没有特征词（如纯标点）时直接 0 分，避免除以零。
    if not query_terms:
        return 0.0
    # 切片的特征词集合（set 集合自动去重）。
    content_terms = set(extract_terms(content))
    # & 是集合交集：共同出现的词；交集大小 / 问题词总数 = 重叠率。
    return len(query_terms & content_terms) / len(query_terms)


# 余弦相似度：点积除以两个向量长度的乘积。参数是两个等长浮点列表。
def _cosine(a: list[float], b: list[float]) -> float:
    # 点积：对应分量相乘再求和。zip(a, b) 把两列表逐位配对。
    dot = sum(x * y for x, y in zip(a, b))
    # 向量 a 的长度（各分量平方和开根号）。
    na = math.sqrt(sum(x * x for x in a))
    # 向量 b 的长度。
    nb = math.sqrt(sum(y * y for y in b))
    # 任一向量是零向量（空文本）时相似度定义为 0，避免除以零。
    if na == 0 or nb == 0:
        return 0.0
    # 余弦值 = 点积 / (长度a * 长度b)，范围 -1~1。
    return dot / (na * nb)


# 找候选切片：返回 [(切片对象, 文件名, 向量分数),...]。
# 参数：数据库会话、配置、知识库 id、问题向量、最多取多少个候选。
# 分两种数据库实现：PostgreSQL 在库内用索引快速找；SQLite 在内存算。
def _candidates(
    db: Session, settings: Settings, kb_id: str, query_vec: list[float], limit: int
) -> list[tuple[Chunk, str, float]]:
    """Return (chunk, filename, vector_score) candidates."""
    # 完整模式：PostgreSQL + pgvector。
    if settings.database_kind == "postgresql":
        # 把问题向量拼成 pgvector 能识别的字面量格式 "[0.1,0.2,...]"。
        # repr(float(v)) 保证每个数字完整精度输出；join 用逗号连接。
        vec_literal = "[" + ",".join(repr(float(v)) for v in query_vec) + "]"
        # 执行原生 SQL：
        # c.embedding <=> 向量 是余弦距离（越小越相似，0=完全相同）；
        # 1 - 距离 = 余弦相似度分数（越大越相似）；
        # ORDER BY 距离排序 + LIMIT 只取最近的 limit 个，走 HNSW 索引很快；
        #:vec/:kb/:limit 是参数占位符，值在下面字典里传（防 SQL 注入）。
        rows = db.execute(
            text(
                "SELECT c.id, 1 - (c.embedding <=> CAST(:vec AS vector)) AS score "
                "FROM chunks c WHERE c.knowledge_base_id = :kb "
                "ORDER BY c.embedding <=> CAST(:vec AS vector) LIMIT :limit"
            ),
            {"vec": vec_literal, "kb": kb_id, "limit": limit},
        ).all()
        # 把结果整理成 {切片id: 分数} 字典，方便后面按 id 查分数。
        # 字典推导式 {键: 值 for 变量 in 序列}。
        scores = {row.id: float(row.score) for row in rows}
        # 知识库是空的：直接返回空列表。
        if not scores:
            return []
        # 按 id 批量查出切片对象（scalars 取每行的第一个实体）。
        # Chunk.id.in_(scores) 生成 SQL 的 IN (...) 条件。
        chunks = db.scalars(select(Chunk).where(Chunk.id.in_(scores))).all()
        # 批量查这些切片所属文档的文件名，整理成 {文档id: 文件名}。
        # {c.document_id for c in chunks} 是集合推导式，收集去重后的文档 id。
        filenames = {
            d.id: d.filename
            for d in db.scalars(
                select(Document).where(
                    Document.id.in_({c.document_id for c in chunks})
                )
            ).all()
        }
        # 组装三元组列表返回；filenames.get(..., "") 查不到给空串兜底。
        return [(c, filenames.get(c.document_id, ""), scores[c.id]) for c in chunks]

    # lite 模式（SQLite）：把该知识库全部切片查出来，在 Python 里逐个算余弦。
    # select(Chunk, Document.filename) 同时查切片对象和文档名；
    # join 按 document_id 关联文档表；where 只取本知识库的切片。
    rows = db.execute(
        select(Chunk, Document.filename)
        .join(Document, Chunk.document_id == Document.id)
        .where(Chunk.knowledge_base_id == kb_id)
    ).all()
    # 列表推导式：每行算一次余弦相似度，组装成三元组。
    # list(chunk.embedding)：SQLite 里向量以 JSON 数组存，取出转成列表。
    return [
        (chunk, filename, _cosine(query_vec, list(chunk.embedding)))
        for chunk, filename in rows
    ]


# 检索主入口：问题向量化 -> 找候选切片 -> 混合打分排序 -> 过门槛 -> 取 top_k。
# apply_threshold=False 时不过滤低分结果，检索调试接口用它看原始排名；
# 正式问答必须开门槛，否则不相关资料也会被塞给大模型诱发瞎编。
# 参数：数据库会话、配置、知识库 id、问题文本、
# top_k 取前几条（None 用配置默认值）、是否应用分数门槛。
# 返回来源字典列表（格式见 docs/API.md），按相关度从高到低，index 从 1 起。
def search(
    db: Session,
    settings: Settings,
    knowledge_base_id: str,
    query: str,
    top_k: int | None = None,
    apply_threshold: bool = True,
) -> list[dict]:
    """Return source dicts per docs/API.md, best first, index starting at 1."""
    # 没传 top_k 就用配置默认值（如 5）。or 的短路特性：左边为假取右边。
    top_k = top_k or settings.retrieval_top_k
    # 拿到向量化工具（Mock 或真实，取决于配置）。
    embedder = build_embedder(settings)
    # 把问题向量化：embed_texts 接受列表，传 [query] 后取第 0 个结果。
    # 注意必须和入库时用同一个模型，向量才在同一空间可比。
    query_vec = embedder.embed_texts([query])[0]
    # 问题特征词集合，关键词打分用。
    query_terms = set(extract_terms(query))

    # 收集每个候选的混合分数：[(分数, 切片, 文件名),...]。
    scored = []
    # 先取候选池：比 top_k 多取（4 倍或至少 20 个），
    # 因为混合打分重排后名次会变，池子太小可能漏掉关键词命中的切片。
    # max(a, b) 取较大值。
    for chunk, filename, vector_score in _candidates(
        db, settings, knowledge_base_id, query_vec, limit=max(top_k * 4, 20)
    ):
        # 混合分数 = 0.75*向量分 + 0.25*关键词分；
        # max(vector_score, 0.0) 把负的向量分截断为 0，不让它拉低总分。
        hybrid = VECTOR_WEIGHT * max(vector_score, 0.0) + KEYWORD_WEIGHT * _keyword_score(
            query_terms, chunk.content
        )
        scored.append((hybrid, chunk, filename))
    # 按混合分数从高到低排序：key 指定按元组第 0 个元素（分数）排，
    # reverse=True 表示降序。
    scored.sort(key=lambda item: item[0], reverse=True)

    # 组装最终来源列表。
    sources = []
    for hybrid, chunk, filename in scored:
        # 正式问答时低于门槛的切片直接丢弃（continue 跳过）：
        # 宁可告诉用户"没找到"，也不拿不相关资料凑数。
        if apply_threshold and hybrid < settings.retrieval_score_threshold:
            continue
        # 字典就是一条来源记录，字段与 API 契约一一对应。
        sources.append(
            {
                # 引用编号从 1 开始（回答里的 [1][2] 对应它）。
                "index": len(sources) + 1,
                "document_id": chunk.document_id,
                "filename": filename,
                "page": chunk.page,
                "chunk_id": chunk.id,
                # 分数保留 4 位小数，round 是四舍五入函数。
                "score": round(float(hybrid), 4),
                # 摘要截取前 300 字给客户端展示。
                "snippet": chunk.content[:SNIPPET_CHARS],
                # 内部字段：切片全文，给大模型提示词用；发给客户端前由
                # public_sources() 剥掉，客户端只拿到 snippet 摘要。
                "content": chunk.content,
            }
        )
        # 凑够 top_k 条就停（break 跳出循环）。
        if len(sources) >= top_k:
            break
    return sources


# 剥掉内部字段 content，只保留契约规定的来源格式再发给客户端。
# 参数是 search() 的返回值，返回净化后的新列表（不改原列表）。
def public_sources(sources: list[dict]) -> list[dict]:
    """Strip internal fields, leaving exactly the contract's source shape."""
    # 双层推导式：外层遍历每条来源，内层字典推导式保留除 content 外的键。
    return [{k: v for k, v in s.items() if k != "content"} for s in sources]
