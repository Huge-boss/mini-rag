"""知识库 + 文件夹树的增删改查。"""
import shutil

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, select

from auth import current_user, owned_kb
from db import get_session
from documents import purge_document
from errors import AppError, not_found
from models import (
    Conversation, Document, Feedback, Folder, IndexArtifact, IndexJob, IndexManifest,
    KnowledgeBase, Message, RetrievalRun, UsageRecord, User, now,
)
from settings import settings

router = APIRouter(tags=["knowledge-bases"])


# ───────────── 知识库 ─────────────
class KbBody(BaseModel):
    name: str | None = None
    description: str | None = None


def _kb_dict(session: Session, kb: KnowledgeBase) -> dict:
    count = session.exec(select(func.count()).select_from(Document).where(Document.kb_id == kb.id)).one()
    return {"id": kb.id, "name": kb.name, "description": kb.description,
            "document_count": count, "created_at": kb.created_at, "updated_at": kb.updated_at}


@router.post("/knowledge-bases")
def create_kb(body: KbBody, session: Session = Depends(get_session), user: User = Depends(current_user)):
    name = (body.name or "").strip()
    if not name:
        raise AppError("VALIDATION_ERROR", "知识库名称不能为空")
    kb = KnowledgeBase(owner_id=user.id, name=name[:100], description=(body.description or "").strip())
    session.add(kb)
    session.commit()
    return _kb_dict(session, kb)


@router.get("/knowledge-bases")
def list_kbs(session: Session = Depends(get_session), user: User = Depends(current_user)):
    kbs = session.exec(select(KnowledgeBase).where(KnowledgeBase.owner_id == user.id)
                       .order_by(KnowledgeBase.created_at.desc())).all()
    return [_kb_dict(session, k) for k in kbs]


@router.get("/knowledge-bases/{kb_id}")
def get_kb(kb_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    return _kb_dict(session, owned_kb(session, kb_id, user))


@router.patch("/knowledge-bases/{kb_id}")
def update_kb(kb_id: str, body: KbBody, session: Session = Depends(get_session),
              user: User = Depends(current_user)):
    kb = owned_kb(session, kb_id, user)
    if body.name is not None:
        if not body.name.strip():
            raise AppError("VALIDATION_ERROR", "知识库名称不能为空")
        kb.name = body.name.strip()[:100]
    if body.description is not None:
        kb.description = body.description.strip()
    kb.updated_at = now()
    session.add(kb)
    session.commit()
    return _kb_dict(session, kb)


@router.delete("/knowledge-bases/{kb_id}")
def delete_kb(kb_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    """级联删除:文档(含文件) → 文件夹 → 索引记录和 FAISS 目录 → 会话/消息/检索记录。"""
    kb = owned_kb(session, kb_id, user)
    for doc in session.exec(select(Document).where(Document.kb_id == kb_id)).all():
        purge_document(session, doc)
    for f in session.exec(select(Folder).where(Folder.kb_id == kb_id)):
        session.delete(f)
    for art in session.exec(select(IndexArtifact).where(IndexArtifact.kb_id == kb_id)):
        for m in session.exec(select(IndexManifest).where(IndexManifest.artifact_id == art.id)):
            session.delete(m)
        session.delete(art)
    for j in session.exec(select(IndexJob).where(IndexJob.kb_id == kb_id)):
        session.delete(j)
    for conv in session.exec(select(Conversation).where(Conversation.kb_id == kb_id)):
        for msg in session.exec(select(Message).where(Message.conversation_id == conv.id)):
            for fb in session.exec(select(Feedback).where(Feedback.message_id == msg.id)):
                session.delete(fb)
            session.delete(msg)
        session.delete(conv)
    for r in session.exec(select(RetrievalRun).where(RetrievalRun.kb_id == kb_id)):
        session.delete(r)
    for u in session.exec(select(UsageRecord).where(UsageRecord.kb_id == kb_id)):
        session.delete(u)
    session.delete(kb)
    session.commit()
    shutil.rmtree(settings.INDEX_DIR / kb_id, ignore_errors=True)
    return {"status": "deleted", "kb_id": kb_id}


# ───────────── 文件夹 ─────────────
class FolderBody(BaseModel):
    name: str
    parent_id: str | None = None


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise AppError("VALIDATION_ERROR", "文件夹名称不能为空")
    if "/" in name or "\\" in name:
        raise AppError("VALIDATION_ERROR", '文件夹名称不能包含 "/"')
    return name[:200]


def _same_name(session: Session, kb_id: str, parent_id: str | None, name: str) -> Folder | None:
    return session.exec(select(Folder).where(
        Folder.kb_id == kb_id, Folder.parent_id == parent_id, Folder.name == name)).first()


def _folder_dict(f: Folder, by_id: dict[str, Folder], counts: dict[str | None, int] | None = None) -> dict:
    parts, cur = [f.name], f
    while cur.parent_id and cur.parent_id in by_id:  # 沿 parent 往上拼出完整路径
        cur = by_id[cur.parent_id]
        parts.append(cur.name)
    return {"id": f.id, "kb_id": f.kb_id, "parent_id": f.parent_id, "name": f.name,
            "path": "/".join(reversed(parts)),
            "doc_count": (counts or {}).get(f.id, 0)}


@router.get("/knowledge-bases/{kb_id}/folders")
def list_folders(kb_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    """返回全部文件夹(扁平列表,带 parent_id / path / doc_count),前端自己拼树。
    另附 root_count(=folder_id 为空的文档数)和 total_count,侧栏显示数量用。"""
    owned_kb(session, kb_id, user)
    folders = session.exec(select(Folder).where(Folder.kb_id == kb_id).order_by(Folder.name)).all()
    by_id = {f.id: f for f in folders}
    # 按文件夹统计文档数(直接子项;根目录用 folder_id is null)
    counts: dict[str | None, int] = {None: 0}
    for f in folders:
        counts[f.id] = 0
    for doc in session.exec(select(Document.folder_id).where(Document.kb_id == kb_id)):
        counts[doc] = counts.get(doc, 0) + 1
    items = [_folder_dict(f, by_id, counts) for f in folders]
    return {"items": items, "root_count": counts.get(None, 0),
            "total_count": sum(counts.values())}


@router.post("/knowledge-bases/{kb_id}/folders")
def create_folder(kb_id: str, body: FolderBody, session: Session = Depends(get_session),
                  user: User = Depends(current_user)):
    owned_kb(session, kb_id, user)
    name = _clean_name(body.name)
    if body.parent_id:
        parent = session.get(Folder, body.parent_id)
        if not parent or parent.kb_id != kb_id:
            raise not_found("父文件夹")
    if _same_name(session, kb_id, body.parent_id, name):
        raise AppError("NAME_CONFLICT", "同级已存在同名文件夹", 409)
    f = Folder(kb_id=kb_id, parent_id=body.parent_id, name=name)
    session.add(f)
    session.commit()
    all_f = {x.id: x for x in session.exec(select(Folder).where(Folder.kb_id == kb_id))}
    return _folder_dict(f, all_f, {f.id: 0})


@router.patch("/knowledge-bases/{kb_id}/folders/{folder_id}")
def rename_folder(kb_id: str, folder_id: str, body: FolderBody, session: Session = Depends(get_session),
                  user: User = Depends(current_user)):
    owned_kb(session, kb_id, user)
    f = session.get(Folder, folder_id)
    if not f or f.kb_id != kb_id:
        raise not_found("文件夹")
    name = _clean_name(body.name)
    clash = _same_name(session, kb_id, f.parent_id, name)
    if clash and clash.id != f.id:
        raise AppError("NAME_CONFLICT", "同级已存在同名文件夹", 409)
    f.name = name
    session.add(f)
    session.commit()
    all_f = {x.id: x for x in session.exec(select(Folder).where(Folder.kb_id == kb_id))}
    return _folder_dict(f, all_f)


@router.delete("/knowledge-bases/{kb_id}/folders/{folder_id}")
def delete_folder(kb_id: str, folder_id: str, session: Session = Depends(get_session),
                  user: User = Depends(current_user)):
    owned_kb(session, kb_id, user)
    f = session.get(Folder, folder_id)
    if not f or f.kb_id != kb_id:
        raise not_found("文件夹")
    if session.exec(select(Document.id).where(Document.folder_id == folder_id)).first():
        raise AppError("FOLDER_NOT_EMPTY", "文件夹非空,无法删除", 409)
    if session.exec(select(Folder.id).where(Folder.parent_id == folder_id)).first():
        raise AppError("FOLDER_NOT_EMPTY", "存在子文件夹,无法删除", 409)
    session.delete(f)
    session.commit()
    return {"status": "deleted", "folder_id": folder_id}
