"""
运营与可解释:点赞/点踩、"这个答案命中了哪些块"、用量统计、最近一次评估结果。

这些都不影响问答本身,是用来"看清系统在干什么、答得好不好"的。
"""
import csv
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from auth import current_user, owned_conversation
from db import get_session
from errors import AppError, not_found
from models import Feedback, Message, RetrievalRun, UsageRecord, User

router = APIRouter(tags=["ops"])
EVAL_DIR = Path(__file__).resolve().parent.parent / "eval" / "results"


# ───────────── 反馈 ─────────────
class FeedbackBody(BaseModel):
    message_id: str
    rating: str  # like / dislike
    comment: str | None = None


@router.post("/feedback")
def submit_feedback(body: FeedbackBody, session: Session = Depends(get_session), user: User = Depends(current_user)):
    """同一用户对同一条回答只保留一条反馈(再次提交 = 修改)。"""
    if body.rating not in ("like", "dislike"):
        raise AppError("VALIDATION_ERROR", "rating 只能是 like 或 dislike")
    msg = session.get(Message, body.message_id)
    if not msg or msg.role != "assistant":
        raise not_found("回答")
    owned_conversation(session, msg.conversation_id, user)
    fb = session.exec(select(Feedback).where(Feedback.message_id == msg.id, Feedback.user_id == user.id)).first()
    if fb:
        fb.rating, fb.comment = body.rating, body.comment
    else:
        fb = Feedback(message_id=msg.id, user_id=user.id, rating=body.rating, comment=body.comment)
    session.add(fb)
    session.commit()
    return {"message_id": msg.id, "rating": fb.rating}


# ───────────── 检索可解释 ─────────────
def _run_dict(r: RetrievalRun) -> dict:
    return {"id": r.id, "message_id": r.message_id, "query_text": r.query_text, "top_k": r.top_k,
            "hit_chunks": r.hit_chunks, "created_at": r.created_at}


@router.get("/conversations/{conv_id}/retrieval-runs")
def conversation_runs(conv_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    owned_conversation(session, conv_id, user)
    runs = session.exec(select(RetrievalRun).where(RetrievalRun.conversation_id == conv_id)
                        .order_by(RetrievalRun.created_at)).all()
    return [_run_dict(r) for r in runs]


@router.get("/messages/{message_id}/retrieval")
def message_retrieval(message_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    run = session.exec(select(RetrievalRun).where(RetrievalRun.message_id == message_id)).first()
    if not run:
        raise not_found("检索记录")
    owned_conversation(session, run.conversation_id, user)
    return _run_dict(run)


# ───────────── 用量统计 ─────────────
@router.get("/ops/usage")
def usage_summary(session: Session = Depends(get_session), user: User = Depends(current_user)):
    """我的问答用量:次数、平均耗时、拒答率、各模式次数、错误分布。"""
    rows = session.exec(select(UsageRecord).where(UsageRecord.user_id == user.id)).all()
    total = len(rows)
    by_error: dict[str, int] = {}
    by_mode: dict[str, int] = {}
    for r in rows:
        by_mode[r.chat_mode] = by_mode.get(r.chat_mode, 0) + 1
        if r.error_code:
            by_error[r.error_code] = by_error.get(r.error_code, 0) + 1
    refused = by_error.get("INSUFFICIENT_RETRIEVAL", 0)
    likes = session.exec(select(func.count()).select_from(Feedback).where(
        Feedback.user_id == user.id, Feedback.rating == "like")).one()
    dislikes = session.exec(select(func.count()).select_from(Feedback).where(
        Feedback.user_id == user.id, Feedback.rating == "dislike")).one()
    return {
        "total_requests": total,
        "avg_latency_ms": int(sum(r.latency_ms for r in rows) / total) if total else 0,
        "refusal_rate": round(refused / total, 3) if total else 0,
        "by_mode": by_mode, "by_error": by_error,
        "feedback": {"like": likes, "dislike": dislikes},
    }


# ───────────── 评估结果 ─────────────
@router.get("/ops/eval/latest")
def latest_eval(user: User = Depends(current_user)):
    """读 eval/results 里最新一份 CSV(由 eval/run_eval.py 生成),返回通过率和明细。"""
    files = sorted(EVAL_DIR.glob("eval_*.csv")) if EVAL_DIR.exists() else []
    if not files:
        return {"available": False}
    with open(files[-1], encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    passed = sum(1 for r in rows if r.get("pass") == "True")
    return {"available": True, "file": files[-1].name, "total": len(rows), "passed": passed,
            "pass_rate": round(passed / len(rows), 3) if rows else 0, "rows": rows}
