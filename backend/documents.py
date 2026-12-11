"""
文档管理:上传(含去重 / 重名处理)、列表、预览、缩略图、重命名/移动、删除、索引任务查询。

上传只做"登记":文件存好、Document 记一行(status=draft)、排一个索引任务,立刻返回。
真正的解析/切块/向量化在后台 ingest.run_index_job 里做,前端轮询 /index-jobs/{id} 看进度。

同名处理 on_conflict:
    create       同位置已有同名文档 → 409,前端弹窗让用户选
    auto_rename  自动改名(加时间戳)
    replace      覆盖已有文档(replace_document_id);文件内容没变则什么都不做
"""
import hashlib
import os
import re
import tempfile
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlmodel import Session, select

from auth import current_user, owned_kb
from db import get_session
from errors import AppError, not_found
from ingest import active_artifact, ensure_index_job
from models import Chunk, Document, FileObject, Folder, IndexJob, User, now
from storage import storage
from tasks import enqueue_index_job

router = APIRouter(tags=["documents"])


# ───────────── 工具函数 ─────────────
def owned_document(session: Session, doc_id: str, user: User) -> Document:
    doc = session.get(Document, doc_id)
    if not doc:
        raise not_found("文档")
    owned_kb(session, doc.kb_id, user)
    return doc


def _check_folder(session: Session, kb_id: str, folder_id: str | None) -> None:
    if folder_id:
        f = session.get(Folder, folder_id)
        if not f or f.kb_id != kb_id:
            raise not_found("文件夹")


def _find_same_name(session: Session, kb_id: str, folder_id: str | None, title: str) -> Document | None:
    return session.exec(
        select(Document).where(Document.kb_id == kb_id, Document.folder_id == folder_id, Document.title == title)
    ).first()


def _doc_dict(d: Document) -> dict:
    return {
        "id": d.id, "kb_id": d.kb_id, "folder_id": d.folder_id, "title": d.title, "status": d.status,
        "has_thumbnail": bool(d.thumbnail_key), "indexed_at": d.indexed_at, "created_at": d.created_at,
    }


async def _save_upload(file: UploadFile) -> tuple[str, str, int]:
    """上传内容落到临时文件,边写边算 sha256。返回 (临时路径, sha256, 字节数)。"""
    h, size = hashlib.sha256(), 0
    fd, tmp = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(fd, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            h.update(chunk)
            size += len(chunk)
            out.write(chunk)
    return tmp, h.hexdigest(), size


def _get_or_create_file_object(session: Session, tmp: str, sha: str, size: int) -> FileObject:
    """按 sha256 去重:同样内容的文件只存一份。"""
    existing = session.exec(select(FileObject).where(FileObject.sha256 == sha)).first()
    if existing and storage.exists(existing.storage_key):
        return existing
    key = f"pdf/{sha[:2]}/{sha}.pdf"
    storage.put_file(tmp, key)
    if existing:  # 记录在但文件丢了:补传
        return existing
    fo = FileObject(sha256=sha, storage_key=key, size_bytes=size)
    session.add(fo)
    session.flush()
    return fo


# ───────────── 上传 ─────────────
@router.post("/knowledge-bases/{kb_id}/documents", status_code=202)
async def upload_documents(
    kb_id: str,
    background: BackgroundTasks,
    files: list[UploadFile] = File(...),
    folder_id: str | None = Form(None),
    on_conflict: str = Form("create"),
    replace_document_id: str | None = Form(None),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
):
    owned_kb(session, kb_id, user)
    folder_id = folder_id or None
    _check_folder(session, kb_id, folder_id)
    if on_conflict not in ("create", "auto_rename", "replace"):
        raise AppError("VALIDATION_ERROR", "on_conflict 只能是 create / auto_rename / replace")
    if not files or len(files) > 100:
        raise AppError("VALIDATION_ERROR", "一次上传 1~100 个 PDF")

    items, tmps = [], []
    try:
        for f in files:
            name = os.path.basename((f.filename or "").replace("\\", "/")) or "document.pdf"
            if not name.lower().endswith(".pdf"):
                raise AppError("VALIDATION_ERROR", f"只支持 PDF:{name}")
            tmp, sha, size = await _save_upload(f)
            tmps.append(tmp)
            with open(tmp, "rb") as fh:
                if fh.read(5) != b"%PDF-":
                    raise AppError("VALIDATION_ERROR", f"不是有效的 PDF:{name}")

            title = os.path.splitext(name)[0][:200]
            same = _find_same_name(session, kb_id, folder_id, title)

            if on_conflict == "replace" and replace_document_id:
                target = session.get(Document, replace_document_id)
                if not target or target.kb_id != kb_id:
                    raise not_found("被替换的文档")
                fo = _get_or_create_file_object(session, tmp, sha, size)
                if fo.id != target.file_object_id:  # 内容真的变了才触发重建
                    target.file_object_id, target.status = fo.id, "draft"
                    target.original_filename, target.updated_at = name, now()
                    session.add(target)
                items.append({**_doc_dict(target), "replaced": True})
                continue

            if same:
                if on_conflict == "create":
                    raise AppError("NAME_CONFLICT", "该位置已存在同名文档", 409, {
                        "existing_document_id": same.id, "existing_title": same.title, "filename": name})
                title = f"{title}_{datetime.now():%Y%m%d%H%M%S}"  # auto_rename

            fo = _get_or_create_file_object(session, tmp, sha, size)
            doc = Document(kb_id=kb_id, folder_id=folder_id, title=title, original_filename=name,
                           file_object_id=fo.id, uploaded_by=user.id)
            session.add(doc)
            session.flush()
            items.append({**_doc_dict(doc), "replaced": False})

        job, should_enqueue = ensure_index_job(session, kb_id)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        for t in tmps:
            if os.path.exists(t):
                os.remove(t)

    if should_enqueue:
        enqueue_index_job(job.id, background)
    return {"job_id": job.id, "items": items}


# ───────────── 查询 ─────────────
@router.get("/knowledge-bases/{kb_id}/documents")
def list_documents(
    kb_id: str,
    folder_id: str | None = None,  # 不传=全部;"root"=只看根目录;其它=该文件夹直接子项
    q: str | None = None,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
):
    owned_kb(session, kb_id, user)
    stmt = select(Document).where(Document.kb_id == kb_id)
    if folder_id == "root":
        stmt = stmt.where(Document.folder_id.is_(None))
    elif folder_id:
        stmt = stmt.where(Document.folder_id == folder_id)
    if q:
        stmt = stmt.where(Document.title.contains(q))
    return [_doc_dict(d) for d in session.exec(stmt.order_by(Document.created_at.desc()))]


@router.get("/documents/{doc_id}")
def get_document(doc_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    doc = owned_document(session, doc_id, user)
    n = len(session.exec(select(Chunk.id).where(Chunk.document_id == doc_id)).all())
    return {**_doc_dict(doc), "chunk_count": n}


@router.get("/documents/{doc_id}/file")
def get_file(request: Request, doc_id: str, raw: bool = False, session: Session = Depends(get_session),
             user: User = Depends(current_user)):
    """PDF 预览。本地存储直接发文件;S3 先读出来再返回。

    两个细节(都与 helper 一致):
    - Content-Disposition 只写 inline、**不带文件名**:带文件名会被 IDM 之类的下载工具当成"下载链接"拦截。
    - 支持单段 Range:浏览器的 PDF 查看器靠它按需取页、跳页。
    raw=true:给前端 pdf.js 取字节用,响应类型不声明为 PDF(下载工具常按 application/pdf 拦截)。
    """
    doc = owned_document(session, doc_id, user)
    fo = session.get(FileObject, doc.file_object_id)
    with storage.local_copy(fo.storage_key) as path:
        with open(path, "rb") as fh:
            data = fh.read()
    total = len(data)
    headers = {"Content-Disposition": "inline", "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=300"}
    mime = "application/x-mini-rag-bytes" if raw else "application/pdf"

    m = re.fullmatch(r"bytes=(\d*)-(\d*)", request.headers.get("range", "").strip())
    if not m or not (m.group(1) or m.group(2)):
        return Response(data, media_type=mime, headers=headers)
    if m.group(1):  # bytes=start-end / bytes=start-
        start, end = int(m.group(1)), min(int(m.group(2) or total - 1), total - 1)
    else:           # bytes=-N:最后 N 字节
        start, end = max(total - int(m.group(2)), 0), total - 1
    if start > end or start >= total:
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{total}"})
    headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    return Response(data[start:end + 1], status_code=206, media_type=mime, headers=headers)


@router.get("/documents/{doc_id}/thumbnail")
def get_thumbnail(doc_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    doc = owned_document(session, doc_id, user)
    if not doc.thumbnail_key:
        raise not_found("缩略图")
    with storage.local_copy(doc.thumbnail_key) as path:
        with open(path, "rb") as fh:
            return Response(fh.read(), media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


# ───────────── 修改 / 删除 ─────────────
class DocPatch(BaseModel):
    title: str | None = None
    folder_id: str | None = None  # "root" = 移到根目录;不传 = 不动


@router.patch("/documents/{doc_id}")
def patch_document(doc_id: str, body: DocPatch, session: Session = Depends(get_session),
                   user: User = Depends(current_user)):
    """改名 / 移动。二者都只改元数据,不需要重建索引(索引按 document_id 关联)。"""
    doc = owned_document(session, doc_id, user)
    new_title = body.title.strip() if body.title is not None else doc.title
    new_folder = doc.folder_id if body.folder_id is None else (None if body.folder_id == "root" else body.folder_id)
    if not new_title:
        raise AppError("VALIDATION_ERROR", "名称不能为空")
    _check_folder(session, doc.kb_id, new_folder)
    clash = _find_same_name(session, doc.kb_id, new_folder, new_title)
    if clash and clash.id != doc.id:
        raise AppError("NAME_CONFLICT", "目标位置已存在同名文档", 409)
    doc.title, doc.folder_id, doc.updated_at = new_title, new_folder, now()
    session.add(doc)
    session.commit()
    return _doc_dict(doc)


def purge_document(session: Session, doc: Document) -> None:
    """删文档 + 它的块 + (没人再用时)物理文件和缩略图。不 commit。"""
    for c in session.exec(select(Chunk).where(Chunk.document_id == doc.id)):
        session.delete(c)
    file_object_id, thumb = doc.file_object_id, doc.thumbnail_key
    session.delete(doc)
    session.flush()
    still_used = session.exec(select(Document.id).where(Document.file_object_id == file_object_id)).first()
    if not still_used:
        fo = session.get(FileObject, file_object_id)
        if fo:
            storage.delete(fo.storage_key)
            session.delete(fo)
    if thumb:
        storage.delete(thumb)


@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str, background: BackgroundTasks, session: Session = Depends(get_session),
                    user: User = Depends(current_user)):
    doc = owned_document(session, doc_id, user)
    kb_id = doc.kb_id
    purge_document(session, doc)
    job, should_enqueue = ensure_index_job(session, kb_id)  # 删了文档,索引要重建
    session.commit()
    if should_enqueue:
        enqueue_index_job(job.id, background)
    return {"status": "deleted", "job_id": job.id}


# ───────────── 索引任务 ─────────────
def _job_dict(j: IndexJob) -> dict:
    return {"id": j.id, "kb_id": j.kb_id, "status": j.status, "progress": j.progress,
            "error_message": j.error_message, "diff_summary": j.diff_summary,
            "created_at": j.created_at, "finished_at": j.finished_at}


@router.get("/index-jobs/{job_id}")
def get_job(job_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    job = session.get(IndexJob, job_id)
    if not job:
        raise not_found("任务")
    owned_kb(session, job.kb_id, user)
    return _job_dict(job)


@router.get("/knowledge-bases/{kb_id}/index-status")
def index_status(kb_id: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    """知识库当前索引状态:最近任务 + 生效的索引版本。"""
    owned_kb(session, kb_id, user)
    last = session.exec(select(IndexJob).where(IndexJob.kb_id == kb_id).order_by(IndexJob.created_at.desc())).first()
    art = active_artifact(session, kb_id)
    return {"latest_job": _job_dict(last) if last else None,
            "active_version": art.version if art else None}


@router.post("/knowledge-bases/{kb_id}/reindex", status_code=202)
def reindex(kb_id: str, background: BackgroundTasks, session: Session = Depends(get_session),
            user: User = Depends(current_user)):
    """手动重试:处理失败的文档会在下一次任务里再试一遍。"""
    owned_kb(session, kb_id, user)
    job, should_enqueue = ensure_index_job(session, kb_id)
    session.commit()
    if should_enqueue:
        enqueue_index_job(job.id, background)
    return _job_dict(job)
