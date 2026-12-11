"""
对话编排 —— 一次提问从进来到答完,按顺序经过这些阶段(每个阶段一个小函数,下面按此顺序排列):

    限流 → ①准备(校验知识库、锁定范围、存用户消息、取历史)
         → ②就绪检查(库空? 索引没好? 范围内没文档? 不满足就直接给提示)
         → ③深度模式:先流式展示"思考过程"
         → ④检索预检(内容类问题检索不到够相似的块 → 【拒答】,不调用 LLM)
         → ⑤Agent 出答(流式)
         → ⑥落库(助手消息 + 引用 + 检索记录)→ 记忆抽取(后台)

对前端输出 SSE 事件(data: {...},字段 event 表示类型):
    meta           会话 id(最早发出,前端可立刻更新地址)
    thinking_chunk 思考过程片段(deep)
    tool_running   "正在检索知识库…"(deep)
    answer_chunk   答案片段;finished=true 的那条带 message_id / citations
    error          出错
"""
import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select

import retrieval
import scope
from agent import AgentContext, run_agent
from auth import current_user
from cache import acquire_chat_slot, release_chat_slot
from conversations import format_history, history_lines
from db import engine
from errors import AppError, forbidden, not_found
from ingest import active_artifact
from llm import make_llm
from memory import extract_after_turn, memory_block
from models import Conversation, Document, IndexJob, KnowledgeBase, Message, Project, RetrievalRun, UsageRecord, User, now
from retrieval import INSUFFICIENT
from settings import settings
from thinking import stream_thinking
from vectorstore import load_index

log = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])
_background: set[asyncio.Task] = set()  # 持有后台任务的引用,防止被垃圾回收


class ChatRequest(BaseModel):
    kb_id: str
    question: str
    conversation_id: str | None = None   # 不传 = 新会话
    document_id: str | None = None       # 新会话时指定范围:单文件
    folder_id: str | None = None         # 新会话时指定范围:文件夹
    project_id: str | None = None
    chat_mode: Literal["fast", "deep"] = "fast"


# ───────────── ① 准备 ─────────────
@dataclass
class Prepared:
    conv: Conversation
    user_msg: Message
    scope_type: str
    scope_id: str | None
    history: str
    project_id: str | None


def _prepare(session: Session, user_id: str, req: ChatRequest) -> Prepared:
    kb = session.get(KnowledgeBase, req.kb_id)
    if not kb:
        raise not_found("知识库")
    if kb.owner_id != user_id:
        raise forbidden()

    conv = session.get(Conversation, req.conversation_id) if req.conversation_id else None
    if conv and (conv.user_id != user_id or conv.kb_id != req.kb_id):
        raise forbidden("无权访问该会话")

    if conv:  # 续聊:沿用会话已锁定的范围
        scope_type, scope_id = conv.scope_type, conv.scope_id
    else:     # 新会话:用本次请求指定的范围
        scope_type, scope_id = scope.scope_from_request(req.document_id, req.folder_id)
    scope.validate_scope(session, req.kb_id, scope_type, scope_id)

    if not conv:
        if req.project_id:
            p = session.get(Project, req.project_id)
            if not p or p.user_id != user_id:
                raise forbidden("无权写入该项目")
        conv = Conversation(kb_id=req.kb_id, user_id=user_id, title=req.question[:30], scope_type=scope_type,
                            scope_id=scope_id, project_id=req.project_id)
        session.add(conv)
        session.flush()

    # 先取历史、再存本次问题,否则历史里会出现当前这句
    history = format_history(history_lines(session, conv.id))
    mem = memory_block(session, user_id, conv.project_id)
    if mem:
        history = f"{mem}\n\n{history}" if history else mem

    user_msg = Message(conversation_id=conv.id, role="user", content=req.question)
    session.add(user_msg)
    session.commit()
    return Prepared(conv, user_msg, scope_type, scope_id, history, conv.project_id)


# ───────────── ② 就绪检查 ─────────────
@dataclass
class Ready:
    store: Any
    doc_filter: scope.DocFilter
    artifact_id: str
    scope_token: str


def _check_ready(session: Session, kb_id: str, p: Prepared) -> Ready | str:
    """能答就返回 Ready;不能答返回一句给用户看的提示。"""
    docs = scope.scope_documents(session, kb_id, p.scope_type, p.scope_id)
    if not session.exec(select(Document.id).where(Document.kb_id == kb_id)).first():
        return "知识库为空,请先上传文档。"
    if not docs:
        return "该文件夹下暂无可检索文档。" if p.scope_type == scope.FOLDER else "当前范围内暂无可检索内容。"
    if p.scope_type == scope.FILE and docs[0].status != "ready":
        return "该文档处理失败,请重新上传。" if docs[0].status == "failed" else "该文档正在处理中,请稍后再试。"

    art = active_artifact(session, kb_id)
    if not art:
        last = session.exec(select(IndexJob).where(IndexJob.kb_id == kb_id).order_by(IndexJob.created_at.desc())).first()
        return "文档处理失败,请重新上传。" if last and last.status == "failed" else "文档正在处理中,请稍后再试。"
    try:
        store = load_index(art.index_path)
    except FileNotFoundError:
        return "索引文件不存在,请重新建立索引。"

    ids = scope.scope_document_ids(session, kb_id, p.scope_type, p.scope_id)
    return Ready(store, scope.build_filter(ids), art.id, scope.cache_token(p.scope_type, p.scope_id))


# ───────────── ⑥ 落库 ─────────────
def _finish(session: Session, p: Prepared, kb_id: str, question: str, text: str, request_id: str,
            citations: list[dict] | None = None, hits: list[dict] | None = None, stream_text: bool = False) -> dict:
    """存助手消息(+检索记录),返回 finished 事件。stream_text=True 表示正文已流式发过,不再重复带 content。"""
    msg = Message(conversation_id=p.conv.id, role="assistant", content=text, citations=citations or [])
    session.add(msg)
    session.flush()
    run_id = None
    if hits:
        run = RetrievalRun(message_id=msg.id, kb_id=kb_id, conversation_id=p.conv.id, query_text=question,
                           top_k=settings.SEARCH_K, hit_chunks=hits)
        session.add(run)
        session.flush()
        run_id = run.id
    p.conv.updated_at = now()
    session.add(p.conv)
    session.commit()
    return {"type": "answer_chunk", "content": "" if stream_text else text, "finished": True,
            "request_id": request_id, "conversation_id": p.conv.id, "message_id": msg.id,
            "question_message_id": p.user_msg.id, "retrieval_run_id": run_id, "citations": citations or []}


# ───────────── 主流程 ─────────────
async def _chat_events(session: Session, user_id: str, req: ChatRequest, rid: str, state: dict) -> AsyncGenerator[dict, None]:
    p = _prepare(session, user_id, req)
    yield {"type": "meta", "request_id": rid, "conversation_id": p.conv.id,
           "question_message_id": p.user_msg.id, "project_id": p.project_id}

    ready = _check_ready(session, req.kb_id, p)
    if isinstance(ready, str):
        state["error"] = "INDEX_NOT_READY"
        yield _finish(session, p, req.kb_id, req.question, ready, rid)
        return

    # ③ 深度模式:先展示思考过程
    if req.chat_mode == "deep":
        n_docs = len(scope.scope_documents(session, req.kb_id, p.scope_type, p.scope_id))
        label = scope.scope_label(session, p.scope_type, p.scope_id)
        async for piece in stream_thinking(req.question, p.history, label, n_docs):
            yield {"type": "thinking_chunk", "content": piece, "request_id": rid, "finished": False}

    # ④ 检索预检:内容类问题一块够相似的都没有 → 拒答。"有几个文件"这类元问题跳过
    preflight: list = []
    k = settings.SEARCH_K
    if not retrieval.is_inventory_question(req.question):
        flt, named = scope.narrow_for_question(session, req.kb_id, p.scope_type, p.scope_id,
                                               ready.doc_filter, req.question)
        preflight = await asyncio.to_thread(
            retrieval.search_cached, ready.store, req.question, kb_id=req.kb_id, artifact_id=ready.artifact_id,
            scope_token=scope.cache_token(p.scope_type, p.scope_id, named), k=k, doc_filter=flt)
        preflight = retrieval.drop_deleted(session, preflight)
        if not preflight:
            state["error"] = "INSUFFICIENT_RETRIEVAL"
            yield _finish(session, p, req.kb_id, req.question, INSUFFICIENT, rid)
            return

    # ⑤ Agent 出答
    ctx = AgentContext(
        session=session, kb_id=req.kb_id, scope_type=p.scope_type, scope_id=p.scope_id, store=ready.store,
        doc_filter=ready.doc_filter, k=k, artifact_id=ready.artifact_id, scope_token=ready.scope_token,
        preflight_question=retrieval.normalize_question(req.question) if preflight else "",
        preflight_docs=preflight)
    parts: list[str] = []
    try:
        async for ev in run_agent(make_llm(), ctx, req.question, p.history, deep=req.chat_mode == "deep"):
            if ev["kind"] == "tool_running":
                yield {"type": "tool_running", "content": ev["content"], "request_id": rid, "finished": False}
            elif ev["content"]:
                parts.append(ev["content"])
                yield {"type": "answer_chunk", "content": ev["content"], "request_id": rid, "finished": False}
    except Exception:
        log.exception("agent 运行失败")
        state["error"] = "RETRIEVAL_FAILED"
        yield _finish(session, p, req.kb_id, req.question, "对话服务暂时不可用,请稍后再试。", rid)
        return

    # ⑥ 落库 + 记忆抽取
    answer = "".join(parts)
    yield _finish(session, p, req.kb_id, req.question, answer, rid, ctx.citations, ctx.hits, stream_text=True)
    if settings.MEMORY_EXTRACT_ENABLED:
        task = asyncio.create_task(extract_after_turn(
            user_id=user_id, project_id=p.project_id, question=req.question, answer=answer,
            conversation_id=p.conv.id))
        _background.add(task)
        task.add_done_callback(_background.discard)


async def run_chat(user_id: str, req: ChatRequest, rid: str) -> AsyncGenerator[dict, None]:
    """包一层:统一把异常变成 error 事件,并在结束时记一条用量。"""
    t0, state = time.perf_counter(), {"error": None}
    with Session(engine) as session:  # 流式响应期间自己持有会话,不依赖请求依赖的生命周期
        try:
            async for ev in _chat_events(session, user_id, req, rid, state):
                yield ev
        except AppError as e:
            state["error"] = e.code
            yield {"type": "error", "code": e.code, "content": e.message, "status": e.status, "request_id": rid}
        except Exception as e:
            log.exception("chat 失败")
            state["error"] = "INTERNAL_ERROR"
            yield {"type": "error", "code": "INTERNAL_ERROR", "content": f"系统繁忙,请稍后重试({type(e).__name__})",
                   "request_id": rid}
        finally:
            session.rollback()
            session.add(UsageRecord(request_id=rid, user_id=user_id, kb_id=req.kb_id, chat_mode=req.chat_mode,
                                    model_name=settings.LLM_MODEL, error_code=state["error"],
                                    latency_ms=int((time.perf_counter() - t0) * 1000)))
            session.commit()


# ───────────── 路由 ─────────────
def _check_question(req: ChatRequest) -> None:
    if not req.question.strip():
        raise AppError("VALIDATION_ERROR", "问题不能为空")
    if len(req.question) > 4000:
        raise AppError("VALIDATION_ERROR", "问题过长(最多 4000 字)")


@router.post("/chat/stream")
async def chat_stream(req: ChatRequest, request: Request, user: User = Depends(current_user)):
    """流式问答(SSE)。限流在开流前完成,所以被限流时返回的是普通 429,而不是半截流。"""
    _check_question(req)
    uid = user.id
    acquire_chat_slot(uid)
    rid = request.state.request_id

    async def sse():
        try:
            async for ev in run_chat(uid, req, rid):
                ev = dict(ev)
                ev["event"] = ev.pop("type")
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
        finally:
            release_chat_slot(uid)  # 正常结束 / 出错 / 客户端断开都会走到这里

    return StreamingResponse(sse(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/chat")
async def chat(req: ChatRequest, request: Request, user: User = Depends(current_user)):
    """非流式:内部同样走流程,把答案拼成一次性 JSON 返回(方便脚本/评估调用)。"""
    _check_question(req)
    uid = user.id
    acquire_chat_slot(uid)
    try:
        text, final = [], {}
        async for ev in run_chat(uid, req, request.state.request_id):
            if ev["type"] == "error":
                raise AppError(ev["code"], ev["content"], ev.get("status", 400))  # 保留 403/404 等原状态码
            if ev["type"] == "answer_chunk":
                text.append(ev.get("content", ""))
                if ev.get("finished"):
                    final = ev
        return {"conversation_id": final.get("conversation_id"), "message_id": final.get("message_id"),
                "answer": "".join(text), "citations": final.get("citations", [])}
    finally:
        release_chat_slot(uid)
