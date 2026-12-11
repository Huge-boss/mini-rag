"""
全部数据表,一个文件看完。按业务分 4 组:

    用户与组织   User  Project  MemoryItem  KnowledgeBase  Folder
    文档与处理   Document  FileObject  Chunk
    索引流水线   IndexJob  IndexArtifact  IndexManifest
    对话与运营   Conversation  Message  RetrievalRun  Feedback  UsageRecord

关系一句话版:
    User ─< KnowledgeBase ─< Folder(树) / Document ─> FileObject(按 sha256 去重存文件)
    Document ─< Chunk(切块文本 + 向量)
    KnowledgeBase ─< IndexJob(一次索引任务) ─> IndexArtifact(一版 FAISS) ─< IndexManifest(这版含哪些文档的哪个指纹)
    KnowledgeBase ─< Conversation ─< Message(助手消息带引用) ─< RetrievalRun(这次答案命中了哪些块)
"""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Column, LargeBinary
from sqlmodel import Field, SQLModel


def new_id() -> str:
    return uuid4().hex


def now() -> datetime:
    return datetime.now(timezone.utc)  # 新版 SQLModel 要求带时区的时间


# ───────────────── 用户与组织 ─────────────────
class User(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    email: str = Field(unique=True, index=True)
    username: str = Field(default="", index=True)
    password_hash: str = ""
    created_at: datetime = Field(default_factory=now)


class Project(SQLModel, table=True):
    """项目工作区:把会话和长期记忆按课题隔离。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    user_id: str = Field(index=True)
    name: str = Field(max_length=100)
    description: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class MemoryItem(SQLModel, table=True):
    """长期记忆:跨会话保留的偏好 / 事实。project_id 为空 = 用户级。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    user_id: str = Field(index=True)
    project_id: str | None = Field(default=None, index=True)
    kind: str = "fact"  # fact / preference / summary
    content: str = Field(max_length=2000)
    source_conversation_id: str | None = None
    is_active: bool = Field(default=True, index=True)
    created_at: datetime = Field(default_factory=now)


class KnowledgeBase(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    owner_id: str = Field(index=True)
    name: str = ""
    description: str = ""
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class Folder(SQLModel, table=True):
    """知识库内的文件夹树。parent_id 为空 = 根下一级。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    kb_id: str = Field(index=True)
    parent_id: str | None = Field(default=None, index=True)
    name: str = Field(max_length=200)
    created_at: datetime = Field(default_factory=now)


# ───────────────── 文档与处理 ─────────────────
class FileObject(SQLModel, table=True):
    """物理文件。sha256 唯一:同样内容的 PDF 只存一份(去重),多个 Document 可指向它。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    sha256: str = Field(unique=True, index=True)
    storage_key: str
    size_bytes: int = 0
    created_at: datetime = Field(default_factory=now)


class Document(SQLModel, table=True):
    """用户看到的"一个文件"。status: draft(刚上传) / indexing / ready / failed"""
    id: str = Field(default_factory=new_id, primary_key=True)
    kb_id: str = Field(index=True)
    folder_id: str | None = Field(default=None, index=True)
    title: str = Field(max_length=200)
    original_filename: str = ""
    file_object_id: str = Field(index=True)
    uploaded_by: str = ""
    status: str = Field(default="draft", index=True)
    indexed_hash: str | None = None          # 当前生效索引对应的文件指纹
    indexed_artifact_id: str | None = None   # 当前生效索引版本
    indexed_at: datetime | None = None
    thumbnail_key: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class Chunk(SQLModel, table=True):
    """切块。embedding 存在这里,所以重建 FAISS 时没变的块不用再调 Embedding API。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    document_id: str = Field(index=True)
    content: str
    page_no: int | None = None
    embedding: bytes | None = Field(default=None, sa_column=Column(LargeBinary))  # float32 数组
    created_at: datetime = Field(default_factory=now)


# ───────────────── 索引流水线 ─────────────────
class IndexJob(SQLModel, table=True):
    """一次索引任务(以知识库为单位)。diff_summary 记录本次新增/修改/删除了哪些文档。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    kb_id: str = Field(index=True)
    status: str = Field(default="queued", index=True)  # queued / running / succeeded / failed
    progress: int = 0
    error_message: str | None = None
    diff_summary: dict | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)
    finished_at: datetime | None = None


class IndexArtifact(SQLModel, table=True):
    """一版 FAISS 索引(目录)。每次成功建索引产生新版本,旧版本保留可回滚。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    kb_id: str = Field(index=True)
    version: int = 1
    index_path: str
    job_id: str = ""
    is_active: bool = True
    created_at: datetime = Field(default_factory=now)


class IndexManifest(SQLModel, table=True):
    """某版索引包含的 (文档, 内容指纹)。下次索引拿它和当前文档比 → 得到增量 diff。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    artifact_id: str = Field(index=True)
    document_id: str = Field(index=True)
    content_hash: str
    chunk_count: int = 0


# ───────────────── 对话与运营 ─────────────────
class Conversation(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    kb_id: str = Field(index=True)
    user_id: str = Field(index=True)
    title: str = Field(default="新会话", max_length=100)
    scope_type: str = "kb"  # kb / folder / file —— 创建时锁定,续聊不变
    scope_id: str | None = None
    project_id: str | None = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)


class Message(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    conversation_id: str = Field(index=True)
    role: str  # user / assistant
    content: str
    citations: list | None = Field(default=None, sa_column=Column(JSON))  # 仅助手消息
    created_at: datetime = Field(default_factory=now)


class RetrievalRun(SQLModel, table=True):
    """一次回答实际命中的块(可解释 / 排查"为什么这么答")。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    message_id: str = Field(index=True)  # 助手消息 id
    kb_id: str = Field(index=True)
    conversation_id: str = Field(index=True)
    query_text: str
    top_k: int = 5
    hit_chunks: list = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now)


class Feedback(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    message_id: str = Field(index=True)
    user_id: str = Field(index=True)
    rating: str  # like / dislike
    comment: str | None = None
    created_at: datetime = Field(default_factory=now)


class UsageRecord(SQLModel, table=True):
    """每次问答一条:耗时、模式、是否出错(拒答也算一种 error_code)。"""
    id: str = Field(default_factory=new_id, primary_key=True)
    request_id: str = Field(index=True)
    user_id: str | None = Field(default=None, index=True)
    kb_id: str | None = Field(default=None, index=True)
    chat_mode: str = "fast"
    model_name: str = ""
    latency_ms: int = 0
    error_code: str | None = None
    created_at: datetime = Field(default_factory=now)
