"""原始文件存储：上传的文档原件存哪。

lite 模式存本地磁盘 data/uploads/；完整模式（配了 S3_ENDPOINT）
存 MinIO 对象存储（S3 兼容协议，以后迁到云厂商 OSS/S3 零改动）。
数据库里只存 storage_key（文件路径/对象名），不存文件本身。
"""

import os
import re

from .config import Settings


def make_key(knowledge_base_id: str, document_id: str, filename: str) -> str:
    safe = re.sub(r"[^\w.\-]", "_", filename, flags=re.UNICODE)
    return f"{knowledge_base_id}/{document_id}/{safe}"


def _s3_client(settings: Settings):
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    )


def save_file(settings: Settings, key: str, data: bytes) -> None:
    if settings.s3_endpoint:
        client = _s3_client(settings)
        try:
            client.head_bucket(Bucket=settings.s3_bucket)
        except Exception:
            client.create_bucket(Bucket=settings.s3_bucket)
        client.put_object(Bucket=settings.s3_bucket, Key=key, Body=data)
        return
    path = os.path.join(settings.upload_dir, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def read_file(settings: Settings, key: str) -> bytes:
    if settings.s3_endpoint:
        client = _s3_client(settings)
        return client.get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()
    with open(os.path.join(settings.upload_dir, key), "rb") as fh:
        return fh.read()


def delete_file(settings: Settings, key: str) -> None:
    try:
        if settings.s3_endpoint:
            _s3_client(settings).delete_object(Bucket=settings.s3_bucket, Key=key)
        else:
            os.remove(os.path.join(settings.upload_dir, key))
    except Exception:
        pass  # best effort; DB rows are the source of truth
