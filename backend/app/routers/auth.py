"""账号接口：注册 / 登录 / 查看当前用户。

注册和登录成功都直接返回 JWT 令牌，App 保存令牌后，
后续请求在 Authorization 头里带 Bearer <token>。
"""

# APIRouter 是子路由集合；Depends 依赖注入；HTTPException 抛 HTTP 错误；Request 请求对象。
from fastapi import APIRouter, Depends, HTTPException, Request
# select 构造查询语句（SQLAlchemy 2.0 风格，类似写 SQL 但用 Python 对象）。
from sqlalchemy import select
# Session 类型标注：数据库会话。
from sqlalchemy.orm import Session

# .. 表示上一级包（routers 的上一级是 app）：导入依赖与响应组装工具。
from ..deps import get_current_user, get_db, user_out
# User 数据模型（对应 users 表）。
from ..models import User
# 请求体结构定义，FastAPI 按它校验入参。
from ..schemas import LoginRequest, RegisterRequest
# 密码哈希/校验与 JWT 签发函数（见 security.py）。
from ..security import create_access_token, hash_password, verify_password

# 创建本模块路由器：prefix 是统一路径前缀，tags 用于 /docs 文档分组。
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# 内部工具：组装登录成功响应（令牌+用户信息），注册和登录共用。
def _token_response(request: Request, user: User) -> dict:
    # 返回 dict，FastAPI 自动转 JSON。
    return {
        # 现场签发 JWT，App 之后带它访问业务接口。
        "access_token": create_access_token(request.app.state.settings, user.id),
        "token_type": "bearer",
        "user": user_out(user),
    }


# 装饰器注册接口：POST /api/v1/auth/register（前缀+这里的路径）。
@router.post("/register")
# 注册接口。body 是校验后的请求体，request 是原始请求，
# db 由 Depends(get_db) 自动注入会话。参数顺序与类型标注决定 FastAPI 如何传参。
def register(body: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    # 邮箱规范化：去首尾空格并转小写，避免 A@x.com 和 a@x.com 注册两个账号。
    email = body.email.strip().lower()
    # 最基本的邮箱格式检查：必须含 @（更严格的校验可换 EmailStr）。
    if "@" not in email:
        # raise HTTPException：直接以 422 状态码返回错误 JSON，函数到此结束。
        raise HTTPException(status_code=422, detail="Invalid email address")
    # db.scalar 执行查询取第一个结果：查这个邮箱是否已被注册。
    existing = db.scalar(select(User).where(User.email == email))
    # is not None 表示查到了，即邮箱已被占用。
    if existing is not None:
        # 409 Conflict：资源冲突（邮箱重复）是 HTTP 语义上的标准状态码。
        raise HTTPException(status_code=409, detail="Email already registered")
    # 创建 User 对象（此时还没进数据库，只是内存对象）。
    user = User(
        email=email,
        # 密码只存哈希，绝不存明文（见 security.py）。
        password_hash=hash_password(body.password),
        # or 兜底：没填昵称就用邮箱 @ 前面的部分。split('@')[0] 取第一段。
        display_name=body.display_name or email.split("@")[0],
    )
    # db.add 把对象加入会话（标记为待插入）。
    db.add(user)
    # db.commit 提交事务，真正写进数据库。
    db.commit()
    # db.refresh 把数据库生成的值（如自增/默认 id、创建时间）读回对象。
    db.refresh(user)
    # 返回令牌响应，注册即登录，少一步操作。
    return _token_response(request, user)


# 登录接口：POST /api/v1/auth/login。
@router.post("/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    # 按规范化邮箱查用户，查不到返回 None。
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    # or 短路：用户不存在就不验密码了；两种失败统一回同一句错误，
    # 防止攻击者靠错误信息区分“邮箱不存在”还是“密码错”来枚举账号。
    if user is None or not verify_password(body.password, user.password_hash):
        # 401 Unauthorized：身份验证失败。
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return _token_response(request, user)


# 查看当前用户：GET /api/v1/auth/me。
@router.get("/me")
    # user 由 Depends(get_current_user) 注入：先验令牌，验不过根本进不了函数体。
def me(user: User = Depends(get_current_user)):
    # 返回用户信息 dict（不含密码哈希）。
    return user_out(user)
