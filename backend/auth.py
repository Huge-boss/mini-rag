"""
登录鉴权。

注册 / 登录后,服务端在签名 Cookie(SessionMiddleware)里存 user_id;
之后每个请求靠 `current_user` 依赖取出当前用户。
下面还有两个"归属校验"小函数,其它模块查知识库/会话前先调它们。
"""
import re

import bcrypt
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlmodel import Session, select

from db import get_session
from errors import AppError, forbidden, not_found
from models import Conversation, KnowledgeBase, User

router = APIRouter(tags=["auth"])
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ── 依赖:当前登录用户 ──
def current_user(request: Request, session: Session = Depends(get_session)) -> User:
    uid = request.session.get("user_id")
    user = session.get(User, uid) if uid else None
    if not user:
        request.session.clear()
        raise AppError("UNAUTHORIZED", "请先登录", 401)
    return user


# ── 归属校验 ──
def owned_kb(session: Session, kb_id: str, user: User) -> KnowledgeBase:
    """知识库存在且属于该用户,否则 404 / 403。"""
    kb = session.get(KnowledgeBase, kb_id)
    if not kb:
        raise not_found("知识库")
    if kb.owner_id != user.id:
        raise forbidden()
    return kb


def owned_conversation(session: Session, conv_id: str, user: User) -> Conversation:
    conv = session.get(Conversation, conv_id)
    if not conv:
        raise not_found("会话")
    if conv.user_id != user.id:
        raise forbidden()
    return conv


# ── 路由 ──
class Credentials(BaseModel):
    email: str
    password: str
    username: str = ""


def _start_session(request: Request, user_id: str) -> None:
    request.session.clear()  # 先清掉旧会话再写入,避免沿用登录前的 cookie 内容(防会话固定)
    request.session["user_id"] = user_id


def _user_dict(u: User) -> dict:
    return {"id": u.id, "email": u.email, "username": u.username}


@router.post("/auth/register")
def register(body: Credentials, request: Request, session: Session = Depends(get_session)):
    email = body.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise AppError("VALIDATION_ERROR", "邮箱格式不正确")
    if not 8 <= len(body.password) <= 128:
        raise AppError("VALIDATION_ERROR", "密码长度需要 8~128 位")
    if session.exec(select(User).where(User.email == email)).first():
        raise AppError("EMAIL_TAKEN", "该邮箱已注册", 409)

    username = body.username.strip()[:100]
    if username and session.exec(select(User).where(User.username == username)).first():
        raise AppError("NAME_CONFLICT", "用户名已被占用", 409)
    if not username:  # 没填就取邮箱前缀;撞了就加后缀,保证唯一
        base, username, n = email.split("@")[0][:90], email.split("@")[0][:90], 1
        while session.exec(select(User).where(User.username == username)).first():
            n += 1
            username = f"{base}{n}"

    user = User(email=email, username=username,
                password_hash=bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode())
    session.add(user)
    session.commit()
    _start_session(request, user.id)
    return _user_dict(user)


@router.post("/auth/login")
def login(body: Credentials, request: Request, session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.email == body.email.strip().lower())).first()
    if not user or not bcrypt.checkpw(body.password.encode(), user.password_hash.encode()):
        raise AppError("AUTH_FAILED", "邮箱或密码错误", 401)
    _start_session(request, user.id)
    return _user_dict(user)


@router.post("/auth/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@router.get("/users/me")
def me(user: User = Depends(current_user)):
    return _user_dict(user)
