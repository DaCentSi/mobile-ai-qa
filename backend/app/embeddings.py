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

向量是什么？
把一句话变成 1024 个数字，相当于给这句话在"语义空间"里定一个坐标。
意思相近的话坐标也相近（如「蓝牙断开」和「BLE 连接中断」），
于是"找相关资料"就变成"找坐标最近的切片"，这是纯数学运算。
真实模型是神经网络算出坐标；Mock 版用哈希凑坐标，只能按字面词重叠
判断远近，够演示流程，不够生产效果。
"""

# hashlib：标准库哈希算法（MD5 等），Mock 向量用它把词映射到维度。
import hashlib
# math：标准库数学函数，这里用 sqrt 开平方算向量长度。
import math
# re：正则表达式，提取英文单词和中文字符。
import re

# httpx：第三方 HTTP 客户端库（类似移动端的 Dio/OkHttp），
# 用来调用云端 Embedding 接口。需 pip install，见 requirements.txt。
import httpx

# 本项目的配置类（.env 里的 Key、模型名、维度等都在里面）。
from .config import Settings

# 英文/数字词正则：匹配连续的小写字母和数字（如 "ble"、"220v"）。
# 调用前会先把文本转小写，所以这里只写小写。
_WORD_RE = re.compile(r"[a-z0-9]+")
# 中日韩字符正则：匹配单个汉字/假名/韩文字符（Unicode 区间写法）。
_CJK_RE = re.compile(r"[㐀-鿿぀-ヿ가-힯]")


# 提取文本特征词：英文单词 + 中文单字 + 中文双字组合。
# 双字组合（如「蓝牙」「断开」）比单字更能表达中文语义，是 Mock 向量和
# 关键词打分共同的基础。
# 参数 text 是任意文本，返回特征词列表（可重复，重复代表出现次数多）。
def extract_terms(text: str) -> list[str]:
    """Terms used for both mock embedding and keyword-overlap scoring."""
    # 先统一转小写，英文大小写不敏感。
    lowered = text.lower()
    # findall 找出所有匹配的英文/数字词，如 ["ble", "disconnect"]。
    terms = _WORD_RE.findall(lowered)
    # 找出所有中文字符（逐字列表），如 ["蓝", "牙", "断", "开"]。
    cjk = _CJK_RE.findall(lowered)
    # 把单字全部加入特征（extend 是逐个加入列表元素）。
    terms.extend(cjk)  # unigrams
    # 相邻两字拼成双字词加入：zip(cjk, cjk[1:]) 把列表和它错一位的
    # 自己配对，得到 (蓝,牙)(牙,断)(断,开)，a+b 拼成「蓝牙」「牙断」「断开」。
    # 生成器表达式 a + b for a, b in... 逐个产出拼接结果。
    terms.extend(a + b for a, b in zip(cjk, cjk[1:]))  # bigrams carry meaning
    return terms


# 向量化失败时抛的自定义异常（如云端接口报错、维度对不上）。
class EmbeddingError(Exception):
    pass


# Mock 向量化：特征哈希。每个词哈希到一个维度上累加（带正负号减少冲突），
# 最后 L2 归一化（向量长度变 1），这样余弦相似度就等于点积，算得快。
# 类比：给每个词发一个"座位号"（哈希决定），文本向量就是每个座位上
# 累积的权重；两段文本共享的词越多，向量方向越接近。
class MockEmbedder:
    # 类属性：模型名，/health 接口会展示它，方便确认当前是 Mock 模式。
    name = "mock-embedding"

    # 构造函数：创建对象时调用，dim 是向量维度（默认 1024）。
    # self 代表对象本身，self.dim 把维度存到对象上供后续方法使用。
    def __init__(self, dim: int):
        self.dim = dim

    # 批量向量化入口：输入文本列表，输出向量列表（一一对应）。
    # 列表推导式对每段文本调用 _embed_one。
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    # 把单段文本变成一个向量。
    def _embed_one(self, text: str) -> list[float]:
        # 先建一个全 0 向量：[0.0] * dim 表示重复 dim 次的列表。
        vec = [0.0] * self.dim
        # 逐个特征词往向量里累加权重。
        for term in extract_terms(text):
            # 把词编码成字节后算 MD5 哈希，digest() 得到 16 字节结果。
            # 同一个词永远哈希出同样结果，这是映射稳定的关键。
            digest = hashlib.md5(term.encode()).digest()
            # 取哈希前 4 字节转成整数，再对维度取余，得到座位号（0~dim-1）。
            # int.from_bytes 把字节按小端序解释成整数；% 是取余运算符。
            index = int.from_bytes(digest[:4], "little") % self.dim
            # 用哈希第 5 字节的奇偶决定正负号：不同词撞到同一座位时
            # 正负相抵，减少"假相似"（特征哈希的经典技巧）。
            # 三元表达式：条件成立取 1.0，否则取 -1.0。
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            # 中文双字组合和英文单词比单个汉字更能代表语义，权重给高一点。
            # len(term)==1 且是中文字符 -> 单字，权重 0.5；否则权重 1.0。
            weight = 0.5 if len(term) == 1 and _CJK_RE.match(term) else 1.0
            # 在座位上累加带符号的权重。
            vec[index] += sign * weight
        # 算向量长度（L2 范数）：各分量平方和再开根号，勾股定理的推广。
        # sum(v * v for v in vec) 是生成器求和。
        norm = math.sqrt(sum(v * v for v in vec))
        # 空文本向量全 0，长度为 0，直接返回避免除以零。
        if norm == 0:
            return vec
        # 归一化：每个分量除以长度，得到长度为 1 的单位向量。
        # 归一化后比较相似度只看方向不看长短，长短文本可比。
        return [v / norm for v in vec]


# 真实向量化：批量调用云端 /embeddings 接口。分批是因为各家接口对单次
# 输入条数有限制（通义 text-embedding-v4 单批最多 10 条）。
class OpenAICompatibleEmbedder:
    # 构造函数：保存配置，模型名取配置里的 embedding_model。
    def __init__(self, settings: Settings):
        # 前导下划线表示"内部属性"，外部别直接改。
        self._settings = settings
        self.name = settings.embedding_model

    # 批量向量化：输入文本列表，输出向量列表（与真实模型维度一致）。
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        # 给配置起个短别名 s，后面少打字。
        s = self._settings
        # 拼接口地址：rstrip("/") 去掉末尾斜杠再拼路径，防双斜杠。
        url = s.embedding_base_url.rstrip("/") + "/embeddings"
        # HTTP 请求头：Authorization 带 API Key（Bearer 令牌格式），
        # Content-Type 声明请求体是 JSON。
        headers = {
            "Authorization": f"Bearer {s.effective_embedding_api_key}",
            "Content-Type": "application/json",
        }
        # 收集所有批次结果的列表。
        results: list[list[float]] = []
        # try/except 包住网络调用，网络层错误统一转成 EmbeddingError。
        try:
            # with 语句管理 HTTP 客户端：用完自动关闭连接（上下文管理器）。
            # timeout 是超时秒数，防止接口卡死拖垮入库任务。
            with httpx.Client(timeout=s.ai_timeout_seconds) as client:
                # 按批次切分：range(0, 总数, 步长) 产生每批的起始下标。
                for start in range(0, len(texts), s.embedding_batch_size):
                    # 切片取本批文本。
                    batch = texts[start : start + s.embedding_batch_size]
                    # POST 请求：json= 参数会自动把字典序列化成 JSON 发送。
                    resp = client.post(
                        url,
                        headers=headers,
                        json={"model": s.embedding_model, "input": batch},
                    )
                    # HTTP 状态码不是 200（成功）就报错，并带上响应前 500 字便于排查。
                    if resp.status_code != 200:
                        raise EmbeddingError(
                            f"Embedding provider returned HTTP {resp.status_code}: "
                            f"{resp.text[:500]}"
                        )
                    # 解析响应 JSON 的 data 数组，并按 index 排序，
                    # 保证向量顺序与输入文本顺序一致（接口不保证返回顺序）。
                    # sorted 的 key=lambda d: d["index"] 指定按 index 字段排；
                    # lambda 是匿名小函数。
                    data = sorted(resp.json()["data"], key=lambda d: d["index"])
                    # 把每条的 embedding 向量逐个加入结果。
                    results.extend(d["embedding"] for d in data)
        except httpx.HTTPError as exc:
            # 连接失败/超时等网络错误，转成业务异常并保留错误链。
            raise EmbeddingError(f"Cannot reach embedding provider: {exc}") from exc
        # 校验每个向量的维度与数据库列配置一致：
        # 换模型时维度可能变（如 1024 -> 1536），不一致必须立刻报错，
        # 否则存库时才失败更难排查。
        for vec in results:
            if len(vec) != s.embedding_dim:
                raise EmbeddingError(
                    f"Embedding dimension {len(vec)} != configured "
                    f"EMBEDDING_DIM {s.embedding_dim}. Pick a model with "
                    f"{s.embedding_dim}-dim output or change the column."
                )
        return results


# 工厂函数：根据配置决定用 Mock 还是真实向量化。
# 调用方只管 build_embedder(settings)，不用关心具体实现——
# 这是"依赖倒置"：上层依赖统一接口（都有 embed_texts 方法）。
def build_embedder(settings: Settings):
    # 没配 Embedding Key 时配置会判定为 Mock 模式。
    if settings.use_mock_embedding:
        return MockEmbedder(settings.embedding_dim)
    return OpenAICompatibleEmbedder(settings)
