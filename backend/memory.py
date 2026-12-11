"""
长期记忆:跨会话记住用户的偏好和稳定事实。

两个动作:
    注入  每次提问前,取该用户(及当前项目)的有效记忆,拼成一段放进历史前面。
    抽取  每轮回答后,让 LLM 从这轮问答里挑出"值得长期记住的信息"存起来(默认关,要多花一次调用)。
作用域:project_id 为空 = 用户级,所有会话都能看到;有 project_id = 只在该项目的会话里生效。
"""
import json
import logging
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlmodel import Session, or_, select

from auth import current_user
from db import engine, get_session
from errors import AppError, forbidden, not_found
from llm import make_llm
from models import MemoryItem, Project, User
from settings import settings

log = logging.getLogger(__name__)
router = APIRouter(tags=["memory"])
KINDS = ("fact", "preference", "summary")


def active_memories(session: Session, user_id: str, project_id: str | None, limit: int = 100) -> list[MemoryItem]:
    stmt = select(MemoryItem).where(MemoryItem.user_id == user_id, MemoryItem.is_active)
    if project_id:  # 项目内:项目记忆 + 用户级记忆
        stmt = stmt.where(or_(MemoryItem.project_id == project_id, MemoryItem.project_id.is_(None)))
    else:           # 没有项目:只看用户级
        stmt = stmt.where(MemoryItem.project_id.is_(None))
    return list(session.exec(stmt.order_by(MemoryItem.created_at.desc()).limit(limit)).all())


def memory_block(session: Session, user_id: str, project_id: str | None) -> str:
    """注入用:拼成一段文字;没有记忆或开关关闭则返回空串。"""
    if not settings.MEMORY_INJECT_ENABLED:
        return ""
    items = active_memories(session, user_id, project_id, limit=settings.MEMORY_MAX_INJECT)
    if not items:
        return ""
    return "【长期记忆(仅供参考)】\n" + "\n".join(f"- {m.content}" for m in items)


def _parse_json_list(raw: str) -> list[dict]:
    """LLM 返回的 JSON 数组,容忍外面包了 ```json 或多说了几句话。"""
    text = re.sub(r"```(?:json)?", "", raw or "").strip()
    for candidate in (text, (re.search(r"\[[\s\S]*\]", text) or [None])[0]):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, list):
            rows = []
            for r in data:
                content = str(r.get("content") or "").strip() if isinstance(r, dict) else ""
                if content:
                    kind = str(r.get("kind") or "fact").lower()
                    rows.append({"content": content[:2000], "kind": kind if kind in KINDS else "fact"})
            return rows
    return []


async def extract_after_turn(*, user_id: str, project_id: str | None, question: str, answer: str,
                             conversation_id: str, max_items: int = 3) -> None:
    """
    抽取记忆。作为后台任务运行(回答已经发完了),所以自己开数据库会话。
    任何失败都静默跳过 —— 记忆是锦上添花,不能影响主流程。
    """
    if not settings.MEMORY_EXTRACT_ENABLED or len(answer.strip()) < 20:
        return
    prompt = (f"从下列问答中抽取适合长期记住的信息(用户偏好、稳定事实、项目结论)。最多 {max_items} 条;没有则返回 []。"
              '只输出 JSON 数组,元素形如 {"kind":"fact|preference|summary","content":"..."}\n\n'
              f"用户:{question[:800]}\n助手:{answer[:1200]}")
    try:
        resp = await make_llm(temperature=0).ainvoke(prompt)
        rows = _parse_json_list(str(resp.content))[:max_items]
        with Session(engine) as session:
            for row in rows:
                session.add(MemoryItem(user_id=user_id, project_id=project_id, kind=row["kind"],
                                       content=row["content"], source_conversation_id=conversation_id))
            session.commit()
    except Exception as e:
        log.warning("记忆抽取失败(已忽略): %s", e)


# ───────────── 路由 ─────────────
class MemoryBody(BaseModel):
    content: str
    kind: str = "fact"
    project_id: str | None = None


def _mem_dict(m: MemoryItem) -> dict:
    return {"id": m.id, "kind": m.kind, "content": m.content, "project_id": m.project_id, "created_at": m.created_at}


@router.get("/memories")
def list_memories(project_id: str | None = None, session: Session = Depends(get_session),
                  user: User = Depends(current_user)):
    return [_mem_dict(m) for m in active_memories(session, user.id, project_id)]


@router.post("/memories")
def create_memory(body: MemoryBody, session: Session = Depends(get_session), user: User = Depends(current_user)):
    content = body.content.strip()
    if not content:
        raise AppError("VALIDATION_ERROR", "记忆内容不能为空")
    if body.project_id:
        p = session.get(Project, body.project_id)
        if not p or p.user_id != user.id:
            raise forbidden("无权写入该项目")
    m = MemoryItem(user_id=user.id, project_id=body.project_id, content=content[:2000],
                   kind=body.kind if body.kind in KINDS else "fact")
    session.add(m)
    session.commit()
    return _mem_dict(m)


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    m = session.get(MemoryItem, memory_id)
    if not m:
        raise not_found("记忆")
    if m.user_id != user.id:
        raise forbidden()
    m.is_active = False  # 软删除:保留记录,只是不再注入
    session.add(m)
    session.commit()
    return {"status": "deleted"}
