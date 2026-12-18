"""账号安全：密码哈希 + JWT 登录令牌。

密码绝不能明文存库：这里用 Python 标准库的 PBKDF2-HMAC-SHA256
加随机盐哈希（故意算得慢，拖慢暴力破解），不用 passlib/bcrypt 是
为了避免其在新版 Python 上的兼容坑。
JWT 是登录后发给 App 的令牌，之后每次请求带上它证明身份；
令牌里只放用户 id 和过期时间，不放敏感信息。
"""

# base64：把二进制（盐/摘要）编码成可存数据库的文本。
import base64
# hashlib：标准库哈希工具，这里用它的 PBKDF2 密码哈希算法。
import hashlib
# hmac：提供 compare_digest 安全比较函数（防时序攻击，见下面）。
import hmac
# os.urandom 生成加密级随机字节，用作密码盐。
import os
# datetime/timedelta/timezone：算令牌的签发与过期时间。
from datetime import datetime, timedelta, timezone

# jwt 是 PyJWT 库：负责 JWT 令牌的签发（encode）和校验（decode）。
import jwt

# 相对导入配置类（取签名密钥、过期时长）。
from .config import Settings

# PBKDF2 迭代次数：越大越安全也越慢。20 万次是安全与登录速度的平衡。
# 数字里的下划线 200_000 只是方便人读，值就是 200000。
_ITERATIONS = 200_000


# 密码哈希：随机盐 + PBKDF2 迭代 20 万次。存库格式 方案$迭代次数$盐$摘要，
# 校验时用同样的盐重算比对。明文密码任何地方都不保存。
# 把明文密码哈希成可存库的字符串。参数 password 明文，返回 方案$迭代$盐$摘要。
def hash_password(password: str) -> str:
    # 随机盐：每个用户不同，这样相同密码存库结果也不同，防彩虹表破解。
    salt = os.urandom(16)
    # pbkdf2_hmac(算法, 密码字节, 盐, 迭代次数)：故意算 20 万轮拖慢暴力破解。
    # password.encode() 把字符串转成字节（bytes），哈希函数只接受字节。
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    # 拼存库格式：把方案名、迭代次数、盐、摘要用 $ 连起来，
    # 校验时拆开就能还原参数。format 的 {} 是占位符。
    return "pbkdf2_sha256${}${}${}".format(
        _ITERATIONS,
        # 盐是二进制，先 base64 编码成文本再存；decode() 把字节转回字符串。
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


# 校验密码：用存库的盐和迭代次数重算摘要，与存库摘要比对。返回 True/False。
def verify_password(password: str, stored: str) -> bool:
    # try/except：存库格式损坏时不崩溃，直接判定校验失败。
    try:
        # split('$') 按 $ 拆成 4 段并解包赋值；_scheme 下划线表示这个值用不到。
        _scheme, iterations, salt_b64, digest_b64 = stored.split("$")
        # 把 base64 文本还原成盐的原始字节。
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    # except (A, B)：同时捕获两种异常。ValueError=格式不对，TypeError=类型不对。
    except (ValueError, TypeError):
        return False
    # 用同样的参数对用户输入的密码重算摘要。
    actual = hashlib.pbkdf2_hmac(
        # int(iterations)：拆出来的迭代次数是字符串，要转回整数。
        "sha256", password.encode(), salt, int(iterations)
    )
    # compare_digest 是恒定时间比较：普通 == 会在第一个不同字节就返回，
    # 攻击者能靠响应时间逐字节猜摘要；这个函数杜绝该问题。
    return hmac.compare_digest(actual, expected)


# 签发 JWT：sub=用户id，exp=过期时间。服务端不存会话，靠签名防伪造，
# 所以 JWT_SECRET 泄露等于谁都能伪造登录，生产环境必须改掉默认值。
# 签发 JWT 令牌。参数 settings 配置、user_id 用户 id，返回令牌字符串。
def create_access_token(settings: Settings, user_id: str) -> str:
    # 取当前 UTC 时间（带时区），避免服务器时区不同导致过期判断错乱。
    now = datetime.now(timezone.utc)
    # payload 是令牌里装的数据（任何人都能解码看，所以不放敏感信息）：
    # sub=主题（这里放用户 id），iat=签发时间，exp=过期时间，都是 JWT 标准字段。
    payload = {
        "sub": user_id,
        "iat": now,
        # timedelta 表示时间间隔：现在 + 配置的有效分钟数 = 过期时刻。
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    # 用密钥签名生成令牌字符串；没密钥的人改不了 payload（改了签名就对不上）。
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


# 解析校验 JWT。成功返回用户 id，令牌无效/过期返回 None。
def decode_access_token(settings: Settings, token: str) -> str | None:
    """Return the user id, or None if the token is invalid/expired."""
    # try 包住解码：签名不对、过期、格式错误都会抛 PyJWTError。
    try:
        # jwt.decode 同时验签名和过期时间，algorithms 限定只接受配置的算法，
        # 防止攻击者用 alg=none 等手法绕过签名校验。
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    # 捕获所有 JWT 相关异常，统一返回 None，调用方据此回 401。
    except jwt.PyJWTError:
        return None
    # dict.get('sub')：取不到返回 None 而不是报错，比 payload['sub'] 更安全。
    return payload.get("sub")
