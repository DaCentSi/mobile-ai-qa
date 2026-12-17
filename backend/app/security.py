"""账号安全：密码哈希 + JWT 登录令牌。

密码绝不能明文存库：这里用 Python 标准库的 PBKDF2-HMAC-SHA256
加随机盐哈希（故意算得慢，拖慢暴力破解），不用 passlib/bcrypt 是
为了避免其在新版 Python 上的兼容坑。
JWT 是登录后发给 App 的令牌，之后每次请求带上它证明身份；
令牌里只放用户 id 和过期时间，不放敏感信息。
"""

import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt

from .config import Settings

_ITERATIONS = 200_000


# 密码哈希：随机盐 + PBKDF2 迭代 20 万次。存库格式 方案$迭代次数$盐$摘要，
# 校验时用同样的盐重算比对。明文密码任何地方都不保存。
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        _ITERATIONS,
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        _scheme, iterations, salt_b64, digest_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, int(iterations)
    )
    return hmac.compare_digest(actual, expected)


# 签发 JWT：sub=用户id，exp=过期时间。服务端不存会话，靠签名防伪造，
# 所以 JWT_SECRET 泄露等于谁都能伪造登录，生产环境必须改掉默认值。
def create_access_token(settings: Settings, user_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(settings: Settings, token: str) -> str | None:
    """Return the user id, or None if the token is invalid/expired."""
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError:
        return None
    return payload.get("sub")
