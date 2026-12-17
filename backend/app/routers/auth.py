"""账号接口：注册 / 登录 / 查看当前用户。

注册和登录成功都直接返回 JWT 令牌，App 保存令牌后，
后续请求在 Authorization 头里带 Bearer <token>。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db, user_out
from ..models import User
from ..schemas import LoginRequest, RegisterRequest
from ..security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _token_response(request: Request, user: User) -> dict:
    return {
        "access_token": create_access_token(request.app.state.settings, user.id),
        "token_type": "bearer",
        "user": user_out(user),
    }


@router.post("/register")
def register(body: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=422, detail="Invalid email address")
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name or email.split("@")[0],
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return _token_response(request, user)


@router.post("/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return _token_response(request, user)


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_out(user)
