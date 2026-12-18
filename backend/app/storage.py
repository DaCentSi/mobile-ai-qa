"""原始文件存储：上传的文档原件存哪。

lite 模式存本地磁盘 data/uploads/；完整模式（配了 S3_ENDPOINT）
存 MinIO 对象存储（S3 兼容协议，以后迁到云厂商 OSS/S3 零改动）。
数据库里只存 storage_key（文件路径/对象名），不存文件本身。
"""

# os：拼文件路径、建目录、删文件。
import os
# re：正则表达式，这里用来清洗文件名里的非法字符。
import re

# 相对导入配置类（判断走本地磁盘还是对象存储）。
from .config import Settings


# 生成存储 key：知识库id/文档id/文件名。按层级分目录方便排查和清理。
def make_key(knowledge_base_id: str, document_id: str, filename: str) -> str:
    # re.sub(模式, 替换, 原串)：把非“单词字符/点/连字符”的字符全换成下划线，
    # 防止文件名带路径符号（如 ../）造成目录穿越。\w 含中文（UNICODE 标志）。
    safe = re.sub(r"[^\w.\-]", "_", filename, flags=re.UNICODE)
    # f-string：字符串前加 f，花括号里直接嵌变量，拼路径最直观。
    return f"{knowledge_base_id}/{document_id}/{safe}"


# 创建 S3 客户端（MinIO 兼容 S3 协议）。函数名下划线开头表示内部使用。
def _s3_client(settings: Settings):
    # 函数内导入 boto3：lite 模式不用对象存储，没装 boto3 也能跑，
    # 延迟到真正需要时才导入，避免无谓的依赖和启动开销。
    import boto3

    # boto3.client('s3', ...) 创建客户端；endpoint_url 指向自建 MinIO 而非 AWS。
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    )


# 保存文件原件。参数 key 是 make_key 生成的路径，data 是文件字节。
def save_file(settings: Settings, key: str, data: bytes) -> None:
    # 配了 S3_ENDPOINT 走对象存储，否则走本地磁盘——两种模式同一接口。
    if settings.s3_endpoint:
        client = _s3_client(settings)
        try:
            # head_bucket 探测桶是否存在，不存在会抛异常进 except 建桶。
            client.head_bucket(Bucket=settings.s3_bucket)
        # except Exception：这里故意宽泛捕获，因为目的只是“没有就建”。
        except Exception:
            client.create_bucket(Bucket=settings.s3_bucket)
        # put_object 上传对象：Bucket=桶名，Key=路径，Body=文件字节。
        client.put_object(Bucket=settings.s3_bucket, Key=key, Body=data)
        # return 提前结束函数，避免继续走下面本地磁盘的逻辑。
        return
    # 本地模式：把上传目录和 key 拼成完整文件路径。
    path = os.path.join(settings.upload_dir, key)
    # 先建好父目录（exist_ok 已存在不报错），否则 open 写文件会失败。
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # with open(..., 'wb')：wb=二进制写入；with 保证写完自动关文件。as fh 是文件句柄。
    with open(path, "wb") as fh:
        # 把文件字节写进磁盘。
        fh.write(data)


# 读取文件原件，返回字节。入库解析时用它把原件读回来。
def read_file(settings: Settings, key: str) -> bytes:
    # 对象存储模式：get_object 取回对象，['Body'].read() 读出全部字节。
    if settings.s3_endpoint:
        client = _s3_client(settings)
        return client.get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()
    # 本地模式：'rb' 二进制读取。
    with open(os.path.join(settings.upload_dir, key), "rb") as fh:
        return fh.read()


# 删除文件原件（删文档时调用）。删失败不抛错，数据库记录才是准绳。
def delete_file(settings: Settings, key: str) -> None:
    # try 包住删除：文件可能已被手动删掉，删除失败不应阻断删文档流程。
    try:
        if settings.s3_endpoint:
            # 对象存储删除：delete_object 按桶+key 删除。
            _s3_client(settings).delete_object(Bucket=settings.s3_bucket, Key=key)
        else:
            # 本地删除：os.remove 删文件，文件不存在会抛异常被下面捕获。
            os.remove(os.path.join(settings.upload_dir, key))
    # except 后 pass：pass 是“什么都不做”的占位语句，表示故意忽略这个异常。
    except Exception:
        pass  # best effort; DB rows are the source of truth
