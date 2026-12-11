"""
会话:侧栏列表、历史详情、删除;以及"把历史拼进 prompt"的小工具。

对话本身(提问→回答→落库)在 chat.py;这里管"回看"。
"""
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlmodel import Session, select

from auth import current_user, owned_conversation, owned_kb
from db import get_session
from models import Conversation, Feedback, Message, RetrievalRun, User
from settings import settings

router = APIRouter(tags=["conversations"])


# ───────────── 历史拼 prompt ─────────────
def history_lines(session: Session, conv_id: str, limit: int = 10) -> list[str]:
    """最近 limit 条消息,按时间正序,每条一行。"""
    msgs = session.exec(select(Message).where(Message.conversation_id == conv_id)
                        .order_by(Message.created_at.desc()).limit(limit)).all()
    return [f"{'用户' if m.role == 'user' else '助手'}:{m.content}" for m in reversed(msgs)]


def format_history(lines: list[str], max_chars: int | None = None, recent_keep: int = 4, older_chars: int = 80) -> str:
    """
    没超预算:原样拼接。
    超预算:最近 recent_keep 条原样;更早的每条截成 older_chars 字放进【更早对话】;
           仍超就先丢最早的摘要,再丢最近区里最旧的(至少留 1 条)。
    预算按字符数算:对中文是保守估计,而且不用下载分词表。
    """
    budget = max_chars or settings.HISTORY_MAX_TOKENS
    if not lines:
        return ""
    full = "\n".join(lines)
    if len(full) <= budget:
        return full

    keep = max(1, min(recent_keep, len(lines)))
    older = [ln[:older_chars] for ln in lines[:-keep]]
    recent = list(lines[-keep:])

    def compose() -> str:
        head = "【更早对话】\n" + "\n".join(older) + "\n【最近对话】\n" if older else ""
        return head + "\n".join(recent)

    while len(compose()) > budget and older:
        older.pop(0)
    while len(compose()) > budget and len(recent) > 1:
        recent.pop(0)
    return compose()


# ───────────── 路由 ─────────────
def _conv_dict(c: Conversation) -> dict:
    return {"id": c.id, "kb_id": c.kb_id, "title": c.title, "scope_type": c.scope_type, "scope_id": c.scope_id,
            "project_id": c.project_id, "created_at": c.created_at, "updated_at": c.updated_at}


def _page(session: Session, stmt, page: int, page_size: int) -> dict:
    total = session.exec(select(func.count()).select_from(stmt.subquery())).one()
    items = session.exec(stmt.order_by(Conversation.updated_at.desc())
                         .offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [_conv_dict(c) for c in items], "total": total, "page": page, "page_size": page_size}


@router.get("/knowledge-bases/{kb_id}/conversations")
def list_kb_conversations(kb_id: str, page: int = 1, page_size: int = 20, scope_type: str | None = None,
                          scope_id: str | None = None, session: Session = Depends(get_session),
                          user: User = Depends(current_user)):
    owned_kb(session, kb_id, user)
    stmt = select(Conversation).where(Conversation.kb_id == kb_id, Conversation.user_id == user.id)
    if scope_type:
        stmt = stmt.where(Conversation.scope_type == scope_type)
    if scope_id:
        stmt = stmt.where(Conversation.scope_id == scope_id)
    return _page(session, stmt, page, page_size)


@router.get("/conversations")
def list_conversations(page: int = 1, page_size: int = 20, project_id: str | None = None,
                       unassigned_only: bool = False, session: Session = Depends(get_session),
                       user: User = Depends(current_user)):
    """跨知识库的全部会话;可按项目筛,或只看未归属项目的。"""
    stmt = select(Conversation).where(Conversation.user_id == user.id)
    if project_id:
        stmt = stmt.where(Conversation.project_id == project_id)
    elif unassigned_only:
        stmt = stmt.where(Conversation.project_id.is_(None))
    return _page(session, stmt, page, page_size)


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    conv = owned_conversation(session, conv_id, user)
    msgs = session.exec(select(Message).where(Message.conversation_id == conv_id).order_by(Message.created_at)).all()
    my_fb = {f.message_id: f.rating for f in session.exec(
        select(Feedback).where(Feedback.user_id == user.id, Feedback.message_id.in_([m.id for m in msgs])))}
    return {**_conv_dict(conv), "messages": [
        {"id": m.id, "role": m.role, "content": m.content, "citations": m.citations or [],
         "created_at": m.created_at, "my_feedback": my_fb.get(m.id)} for m in msgs]}


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    conv = owned_conversation(session, conv_id, user)
    for m in session.exec(select(Message).where(Message.conversation_id == conv_id)):
        for fb in session.exec(select(Feedback).where(Feedback.message_id == m.id)):
            session.delete(fb)
        session.delete(m)
    for r in session.exec(select(RetrievalRun).where(RetrievalRun.conversation_id == conv_id)):
        session.delete(r)
    session.delete(conv)
    session.commit()
    return {"status": "deleted"}
