"""
检索范围 scope —— 这次提问"在哪些文档里找"。

    kb      整个知识库
    folder  某个文件夹(含所有子文件夹)
    file    单个文件

范围在【新建会话时】锁定,之后续聊一直用它,模型也改不了(见 agent.py)。

本文件的核心产出是 doc_filter:传给 FAISS 的过滤条件,只让 metadata.document_id
落在范围内的块参与检索。整库范围返回 None(不过滤)。
"""
from typing import Any, Callable

from sqlmodel import Session, select

from errors import AppError, not_found
from models import Document, Folder

KB, FOLDER, FILE = "kb", "folder", "file"

DocFilter = dict[str, Any] | Callable[[dict], bool] | None


def scope_from_request(document_id: str | None, folder_id: str | None) -> tuple[str, str | None]:
    if document_id:
        return FILE, document_id
    if folder_id:
        return FOLDER, folder_id
    return KB, None


def validate_scope(session: Session, kb_id: str, scope_type: str, scope_id: str | None) -> None:
    if scope_type == KB:
        return
    if scope_type == FILE:
        doc = session.get(Document, scope_id or "")
        if not doc or doc.kb_id != kb_id:
            raise not_found("文档")
    elif scope_type == FOLDER:
        f = session.get(Folder, scope_id or "")
        if not f or f.kb_id != kb_id:
            raise not_found("文件夹")
    else:
        raise AppError("VALIDATION_ERROR", f"不支持的范围: {scope_type}")


def folder_subtree_ids(session: Session, kb_id: str, folder_id: str) -> list[str]:
    """某文件夹 + 它所有后代文件夹的 id(广度优先)。"""
    children: dict[str | None, list[str]] = {}
    for f in session.exec(select(Folder).where(Folder.kb_id == kb_id)):
        children.setdefault(f.parent_id, []).append(f.id)
    out, queue = [], [folder_id]
    while queue:
        cur = queue.pop(0)
        out.append(cur)
        queue.extend(children.get(cur, []))
    return out


def scope_documents(session: Session, kb_id: str, scope_type: str, scope_id: str | None,
                    limit: int | None = None) -> list[Document]:
    """范围内的全部文档。"""
    stmt = select(Document).where(Document.kb_id == kb_id)
    if scope_type == FILE:
        stmt = stmt.where(Document.id == scope_id)
    elif scope_type == FOLDER:
        stmt = stmt.where(Document.folder_id.in_(folder_subtree_ids(session, kb_id, scope_id or "")))
    stmt = stmt.order_by(Document.created_at.desc())
    if limit:
        stmt = stmt.limit(limit)
    return list(session.exec(stmt).all())


def scope_document_ids(session: Session, kb_id: str, scope_type: str, scope_id: str | None) -> list[str] | None:
    """范围内文档 id;整库返回 None(代表不限制)。"""
    if scope_type == KB:
        return None
    return [d.id for d in scope_documents(session, kb_id, scope_type, scope_id)]


def build_filter(doc_ids: list[str] | None) -> DocFilter:
    if not doc_ids:
        return None
    if len(doc_ids) == 1:
        return {"document_id": doc_ids[0]}
    allowed = set(doc_ids)
    return lambda meta: meta.get("document_id") in allowed


def cache_token(scope_type: str, scope_id: str | None, named_doc_id: str | None = None) -> str:
    token = f"{scope_type}:{scope_id or ''}"
    return f"{token}@doc:{named_doc_id}" if named_doc_id else token


def scope_label(session: Session, scope_type: str, scope_id: str | None) -> str:
    """给 prompt 用的范围描述。"""
    if scope_type == FILE and scope_id:
        d = session.get(Document, scope_id)
        return f"单个文件「{d.title if d else scope_id}」"
    if scope_type == FOLDER and scope_id:
        f = session.get(Folder, scope_id)
        return f"文件夹「{f.name if f else scope_id}」(含子文件夹)"
    return "整个知识库"


def match_title(text: str, docs: list[Document]) -> str | None:
    """问题里点名了某个文档标题 → 返回它的 id。标题越长越优先(避免 'PDF3' 误中 'PDF33')。"""
    q = (text or "").strip().lower()
    best: tuple[int, str] | None = None
    for d in docs:
        title = (d.title or "").strip()
        if len(title) >= 2 and title.lower() in q:
            if best is None or (len(title), d.id) > best:
                best = (len(title), d.id)
    return best[1] if best else None


def narrow_for_question(session: Session, kb_id: str, scope_type: str, scope_id: str | None,
                        base_filter: DocFilter, text: str) -> tuple[DocFilter, str | None]:
    """
    在已锁定的范围内,如果问题点名了某个文档,再收窄到那一个文件。
    返回 (filter, 命中的 document_id)。
    """
    if scope_type == FILE:
        return base_filter, scope_id
    doc_id = match_title(text, scope_documents(session, kb_id, scope_type, scope_id))
    if not doc_id:
        return base_filter, None
    return build_filter([doc_id]), doc_id
