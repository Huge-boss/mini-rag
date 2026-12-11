"""
向量层:Embedding 客户端 + FAISS 索引的 建 / 载。

注意分工:
    Embedding(把文字变向量)在这里;
    "检索时怎么过滤、拒答、重排" 不在这里,在 retrieval.py。
"""
from functools import lru_cache
from pathlib import Path

import numpy as np
from langchain_community.vectorstores import FAISS
from langchain_openai import OpenAIEmbeddings

from settings import settings

# check_embedding_ctx_length=False:直接把原始字符串发给服务商。
# 默认会发 token id 数组,SiliconFlow 等国内兼容接口会拒绝。
embeddings = OpenAIEmbeddings(
    model=settings.EMBEDDING_MODEL,
    api_key=settings.EMBEDDING_API_KEY,
    base_url=settings.EMBEDDING_BASE_URL,
    check_embedding_ctx_length=False,
    chunk_size=32,  # 一次请求最多 32 段
    timeout=120,
)


def embed_texts(texts: list[str]) -> list[list[float]]:
    return embeddings.embed_documents(texts) if texts else []


# 向量在数据库里存成 float32 字节串
def vec_to_bytes(vec) -> bytes:
    return np.asarray(vec, dtype="float32").tobytes()


def bytes_to_vec(raw: bytes) -> list[float]:
    return np.frombuffer(raw, dtype="float32").tolist()


def build_index(texts: list[str], vectors: list[list[float]], metadatas: list[dict], path: Path) -> None:
    """用"已经算好的向量"建 FAISS(不再调用 Embedding API)并落盘。"""
    store = FAISS.from_embeddings(list(zip(texts, vectors)), embeddings, metadatas=metadatas)
    path.mkdir(parents=True, exist_ok=True)
    store.save_local(str(path))
    load_index.cache_clear()  # 保险:丢掉可能的旧缓存


@lru_cache(maxsize=8)
def load_index(path: str) -> FAISS:
    """加载索引。同一版本目录内容不会再变,所以按路径缓存,避免每次提问都读盘。"""
    if not (Path(path) / "index.faiss").exists():
        raise FileNotFoundError(f"索引不存在: {path}")
    return FAISS.load_local(path, embeddings, allow_dangerous_deserialization=True)
