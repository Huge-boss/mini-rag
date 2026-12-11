"""
文档处理流水线 —— 一个 PDF 从"上传完"到"可被检索"要经过的全部步骤。

    ① parse_pdf      PDF → 每页文字(带页码)
    ② split_pages    页 → 小块 chunk(500 字,重叠 100)
    ③ embed          块 → 向量(存进数据库,下次不用重算)
    ④ compute_diff   对比"上一版索引"和"现在的文档",只处理新增/修改的(manifest 增量)
    ⑤ build FAISS    全部块的向量 → 新一版 FAISS 目录
    ⑥ 登记产物       IndexArtifact + IndexManifest,旧版本保留

整条流水线在 run_index_job() 里,一个知识库一次只跑一个任务。
"""
import logging
import threading
import pymupdf
from langchain_core.documents import Document as LCDocument
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlmodel import Session, select

from db import engine
from models import (
    Chunk, Document, FileObject, IndexArtifact, IndexJob, IndexManifest, now,
)
from settings import settings
from storage import storage
from vectorstore import build_index, bytes_to_vec, embed_texts, vec_to_bytes

log = logging.getLogger(__name__)


# ───────────── ① 解析 ─────────────
def parse_pdf(path: str, filename: str) -> list[LCDocument]:
    """每页一个 Document。空白页(如扫描件)跳过,没有任何文字就报错。"""
    pages = []
    with pymupdf.open(path) as pdf:
        for i, page in enumerate(pdf):
            text = page.get_text().strip()
            if text:
                pages.append(LCDocument(page_content=text, metadata={"source": filename, "page": i + 1}))
    if not pages:
        raise ValueError("PDF 没有可提取的文字(可能是扫描件)")
    return pages


def render_thumbnail(path: str) -> bytes:
    """首页渲染成 JPEG 缩略图,给知识库卡片用。"""
    with pymupdf.open(path) as pdf:
        rect = pdf[0].rect
        scale = min(settings.THUMBNAIL_WIDTH / rect.width, 2.0)
        return pdf[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("jpeg")


# ───────────── ② 切块 ─────────────
_splitter = RecursiveCharacterTextSplitter(
    chunk_size=settings.CHUNK_SIZE,
    chunk_overlap=settings.CHUNK_OVERLAP,
    # 优先在段落、句末切;实在不行才硬切
    separators=["\n\n", "\n", "。", "！", "？", "；", "，", ""],
)


def split_pages(pages: list[LCDocument]) -> list[LCDocument]:
    return _splitter.split_documents(pages)  # 页码、文件名会自动继承给每个块


# ───────────── ④ manifest 增量 diff ─────────────
def compute_diff(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    """
    old / new 都是 {document_id: 文件指纹(sha256)}。
    old = 上一版索引的清单;new = 知识库现在的文档。
    """
    common = old.keys() & new.keys()
    return {
        "added": sorted(new.keys() - old.keys()),
        "deleted": sorted(old.keys() - new.keys()),
        "modified": sorted(d for d in common if old[d] != new[d]),
        "unchanged": sorted(d for d in common if old[d] == new[d]),
    }


# ───────────── 任务管理 ─────────────
def ensure_index_job(session: Session, kb_id: str) -> tuple[IndexJob, bool]:
    """
    拿一个"还没开始"的任务;没有就新建。返回 (任务, 是否需要入队)。
    复用 queued 任务是安全的 —— 它还没开始算 diff,新上传的文档一定会被它看到。
    正在 running 的任务不复用:它的 diff 可能已经算完了,新文档要等下一个任务。
    """
    queued = session.exec(
        select(IndexJob).where(IndexJob.kb_id == kb_id, IndexJob.status == "queued")
    ).first()
    if queued:
        return queued, False
    job = IndexJob(kb_id=kb_id)
    session.add(job)
    session.flush()
    return job, True


_kb_locks: dict[str, threading.Lock] = {}
_kb_locks_guard = threading.Lock()


def _kb_lock(kb_id: str) -> threading.Lock:
    with _kb_locks_guard:
        return _kb_locks.setdefault(kb_id, threading.Lock())


def _update_job(job_id: str, **fields) -> None:
    with Session(engine) as s:
        job = s.get(IndexJob, job_id)
        for k, v in fields.items():
            setattr(job, k, v)
        job.updated_at = now()
        if fields.get("status") in ("succeeded", "failed"):
            job.finished_at = now()
        s.add(job)
        s.commit()


def run_index_job(job_id: str) -> None:
    """后台任务入口(inline 线程或 Celery worker 都调它)。"""
    with Session(engine) as s:
        job = s.get(IndexJob, job_id)
        if not job or job.status != "queued":
            return
        kb_id = job.kb_id
    with _kb_lock(kb_id):  # 同一知识库的任务排队执行
        _update_job(job_id, status="running", progress=5)
        try:
            _pipeline(job_id, kb_id)
        except Exception as e:  # 整条流水线失败:任务标 failed,正在处理的文档标 failed
            log.exception("index job %s failed", job_id)
            with Session(engine) as s:
                for d in s.exec(select(Document).where(Document.kb_id == kb_id, Document.status == "indexing")):
                    d.status = "failed"
                    s.add(d)
                s.commit()
            _update_job(job_id, status="failed", error_message=f"{type(e).__name__}: {e}"[:1000])


# ───────────── 流水线本体 ─────────────
def _pipeline(job_id: str, kb_id: str) -> None:
    # 1. 算 diff:现在的文档 vs 上一版索引的 manifest
    with Session(engine) as s:
        rows = s.exec(
            select(Document.id, FileObject.sha256)
            .join(FileObject, Document.file_object_id == FileObject.id)
            .where(Document.kb_id == kb_id)
        ).all()
        new_map = {doc_id: sha for doc_id, sha in rows}
        active = active_artifact(s, kb_id)
        old_map = {}
        if active:
            old_map = {m.document_id: m.content_hash for m in s.exec(
                select(IndexManifest).where(IndexManifest.artifact_id == active.id))}
    diff = compute_diff(old_map, new_map)
    _update_job(job_id, progress=20, diff_summary={
        "added": len(diff["added"]), "modified": len(diff["modified"]),
        "deleted": len(diff["deleted"]), "unchanged": len(diff["unchanged"]),
        "failed_document_ids": [],
    })

    # 2. 处理新增 + 修改的文档:解析 → 切块 → 算向量 → 写 Chunk 表
    todo = diff["modified"] + diff["added"]
    failed: list[str] = []
    for i, doc_id in enumerate(todo):
        try:
            _process_document(doc_id)
        except Exception as e:
            log.warning("document %s failed: %s", doc_id, e)
            failed.append(doc_id)
            with Session(engine) as s:
                doc = s.get(Document, doc_id)
                doc.status = "failed"
                s.add(doc)
                s.commit()
        _update_job(job_id, progress=20 + int(50 * (i + 1) / max(len(todo), 1)))
    if todo and len(failed) == len(todo):
        raise RuntimeError(f"全部 {len(todo)} 个文档处理失败(检查 Embedding 配置 / PDF 是否为扫描件)")

    # 3. 用全库所有 Chunk 的向量建新一版 FAISS
    with Session(engine) as s:
        rows = s.exec(
            select(Chunk, Document).join(Document, Document.id == Chunk.document_id)
            .where(Document.kb_id == kb_id, Chunk.embedding.is_not(None))
            .order_by(Document.created_at, Chunk.created_at)
        ).all()
        if not rows:  # 库里已经没有任何内容
            for a in s.exec(select(IndexArtifact).where(IndexArtifact.kb_id == kb_id, IndexArtifact.is_active)):
                a.is_active = False
                s.add(a)
            s.commit()
            _update_job(job_id, status="succeeded", progress=100)
            return
        texts = [c.content for c, _ in rows]
        vectors = [bytes_to_vec(c.embedding) for c, _ in rows]
        metas = [{"chunk_id": c.id, "document_id": d.id, "page": c.page_no, "source": d.title} for c, d in rows]
        version = (s.exec(select(IndexArtifact.version).where(IndexArtifact.kb_id == kb_id)
                          .order_by(IndexArtifact.version.desc())).first() or 0) + 1
    path = settings.INDEX_DIR / kb_id / f"v{version}"
    build_index(texts, vectors, metas, path)
    _update_job(job_id, progress=90)

    # 4. 登记新版本:旧版本停用(文件保留),写 manifest,文档标 ready
    with Session(engine) as s:
        for a in s.exec(select(IndexArtifact).where(IndexArtifact.kb_id == kb_id, IndexArtifact.is_active)):
            a.is_active = False
            s.add(a)
        art = IndexArtifact(kb_id=kb_id, version=version, index_path=str(path), job_id=job_id)
        s.add(art)
        s.flush()
        for doc_id, sha in new_map.items():
            n = len(s.exec(select(Chunk.id).where(Chunk.document_id == doc_id)).all())
            doc = s.get(Document, doc_id)
            if n == 0 or doc.status == "failed":
                continue  # 没内容 / 处理失败的不进 manifest → 下次任务会再试一次
            s.add(IndexManifest(artifact_id=art.id, document_id=doc_id, content_hash=sha, chunk_count=n))
            doc.status, doc.indexed_hash = "ready", sha
            doc.indexed_artifact_id, doc.indexed_at = art.id, now()
            s.add(doc)
        job = s.get(IndexJob, job_id)
        job.diff_summary = {**(job.diff_summary or {}), "failed_document_ids": failed}
        s.add(job)
        s.commit()
    _update_job(job_id, status="succeeded", progress=100)


def _process_document(doc_id: str) -> None:
    """单个文档:旧块删掉 → 解析 → 切块 → 向量 → 存库;顺手生成缩略图。"""
    with Session(engine) as s:
        doc = s.get(Document, doc_id)
        fobj = s.get(FileObject, doc.file_object_id)
        doc.status = "indexing"
        s.add(doc)
        for old in s.exec(select(Chunk).where(Chunk.document_id == doc_id)):
            s.delete(old)
        s.commit()
        key, name = fobj.storage_key, doc.original_filename or doc.title

    with storage.local_copy(key) as path:
        pages = parse_pdf(path, name)
        chunks = split_pages(pages)
        thumb = None
        try:
            thumb = render_thumbnail(path)
        except Exception as e:  # 缩略图失败不影响索引
            log.info("thumbnail failed for %s: %s", doc_id, e)

    vectors = embed_texts([c.page_content for c in chunks])
    with Session(engine) as s:
        for c, v in zip(chunks, vectors):
            s.add(Chunk(document_id=doc_id, content=c.page_content,
                        page_no=c.metadata.get("page"), embedding=vec_to_bytes(v)))
        if thumb:
            tkey = f"thumb/{doc_id}.jpg"
            storage.put_bytes(tkey, thumb)
            s.get(Document, doc_id).thumbnail_key = tkey
        s.commit()


def active_artifact(session: Session, kb_id: str) -> IndexArtifact | None:
    return session.exec(
        select(IndexArtifact).where(IndexArtifact.kb_id == kb_id, IndexArtifact.is_active)
        .order_by(IndexArtifact.version.desc())
    ).first()
