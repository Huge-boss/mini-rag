"""
检索漏斗 —— 把一个问题变成"最相关的几段原文"。

    问题 ──向量化──▶ FAISS 取候选 ──▶ ① 距离阈值过滤 ──▶ ② (可选)Rerank 精排 ──▶ 截断到 top_k
                          ▲
              scope 过滤(只在范围内找)

    ① 距离阈值:L2 距离 > RETRIEVAL_MAX_DISTANCE 的块视为"不相关"。
       一个都没剩 → 返回 [] → 上层据此【拒答】,而不是硬编。这是防幻觉最关键的一道。
    ② Rerank:交叉编码器模型对候选重新打分。召回的候选更多(RERANK_POOL),精排后再取 top_k。
       调用失败自动降级为 FAISS 原顺序,不会让整个问答挂掉。

search_cached 在外面再包一层缓存:同库 + 同索引版本 + 同范围 + 同问法 → 直接复用。
"""
import hashlib
import json
import logging
import re
import time

import httpx
from langchain_core.documents import Document as LCDocument
from sqlmodel import Session, select

from cache import cache
from models import Document
from scope import DocFilter
from settings import settings

log = logging.getLogger(__name__)

INSUFFICIENT = "未检索到足够相关内容,无法基于文档回答。"

_SPACE = re.compile(r"\s+")
# "有几个文件 / 列出文档" 这类问题问的是库的元信息,不是文档内容 → 不做内容检索、也不能因检索不到而拒答
_INVENTORY = re.compile(
    r"(多少|几个|有哪些|列(一下|出)?).{0,12}(文件|文档)|(文件|文档).{0,12}(多少|几个|有哪些|列表)"
)


def normalize_question(q: str) -> str:
    return _SPACE.sub(" ", (q or "").strip())


def is_inventory_question(q: str) -> bool:
    return bool(_INVENTORY.search(normalize_question(q)))


# ───────────── FAISS 检索 ─────────────
def _fetch_size(store, pool: int, doc_filter: DocFilter) -> int:
    """
    LangChain 的 FAISS 带 filter 时是"先取 fetch_k 个再过滤",
    fetch_k 太小会把范围内的块漏掉,所以有 filter 时直接取全库。
    """
    if doc_filter is None:
        return max(pool * 4, 20)
    total = getattr(getattr(store, "index", None), "ntotal", 0)
    return total if total > 0 else 500


def raw_search(store, question: str, k: int, doc_filter: DocFilter = None, retries: int = 2):
    """只做 FAISS 检索,不过滤不重排。返回 [(Document, L2距离)],距离越小越相似。评估脚本也用它。"""
    for attempt in range(retries + 1):
        try:
            return store.similarity_search_with_score(
                question, k=k, filter=doc_filter, fetch_k=_fetch_size(store, k, doc_filter))
        except Exception as e:  # 多半是查询向量化的网络抖动
            log.warning("检索失败 (%s/%s): %s", attempt + 1, retries + 1, e)
            if attempt == retries:
                raise
            time.sleep(0.5 * (attempt + 1))


def _rerank(question: str, pairs: list[tuple]) -> list[tuple]:
    """调 SiliconFlow 的 /rerank,按相关度重排;失败则保持原顺序。"""
    try:
        resp = httpx.post(
            settings.RERANK_BASE_URL.rstrip("/") + "/rerank",
            headers={"Authorization": f"Bearer {settings.RERANK_API_KEY}"},
            json={"model": settings.RERANK_MODEL, "query": question,
                  "documents": [d.page_content for d, _ in pairs], "top_n": len(pairs)},
            timeout=10,
        )
        resp.raise_for_status()
        order = [r["index"] for r in resp.json().get("results", []) if 0 <= r["index"] < len(pairs)]
        seen = set(order)
        return [pairs[i] for i in order] + [p for i, p in enumerate(pairs) if i not in seen]
    except Exception as e:
        log.warning("rerank 失败,保持 FAISS 顺序: %s", e)
        return pairs


def search(store, question: str, k: int, doc_filter: DocFilter = None) -> list[LCDocument]:
    pool = max(settings.RERANK_POOL, k) if settings.RERANK_ENABLED else k
    pairs = raw_search(store, question, pool, doc_filter)

    limit = settings.RETRIEVAL_MAX_DISTANCE
    if limit > 0:
        pairs = [(d, s) for d, s in pairs if float(s) <= limit]  # ① 距离阈值
    if not pairs:
        return []
    if settings.RERANK_ENABLED:
        pairs = _rerank(question, pairs)  # ② 精排

    docs = []
    for d, score in pairs[:k]:
        d.metadata = {**d.metadata, "_distance": round(float(score), 4)}  # 把距离带上,方便解释/调试
        docs.append(d)
    return docs


# ───────────── 缓存 ─────────────
def _cache_key(kb_id, artifact_id, k, scope_token, question) -> str:
    digest = hashlib.sha256(question.encode()).hexdigest()[:24]
    rr = f"rr:{settings.RERANK_MODEL}" if settings.RERANK_ENABLED else "rr:off"
    # artifact_id 在 key 里:索引一更新,旧缓存自然失效
    return f"retr:{kb_id}:{artifact_id}:{k}:{rr}:{settings.RETRIEVAL_MAX_DISTANCE}:{scope_token}:{digest}"


def search_cached(store, question: str, *, kb_id: str, artifact_id: str, scope_token: str,
                  k: int, doc_filter: DocFilter = None) -> list[LCDocument]:
    q = normalize_question(question)
    key = _cache_key(kb_id, artifact_id, k, scope_token, q)
    try:
        hit = cache.get(key)
        if hit:
            return [LCDocument(page_content=x["t"], metadata=x["m"]) for x in json.loads(hit)]
    except Exception as e:
        log.info("缓存读取失败: %s", e)

    docs = search(store, q, k, doc_filter)
    if docs:  # 空结果不缓存(可能是临时故障)
        try:
            cache.set(key, json.dumps([{"t": d.page_content, "m": d.metadata} for d in docs],
                                      ensure_ascii=False), settings.RETRIEVAL_CACHE_TTL)
        except Exception as e:
            log.info("缓存写入失败: %s", e)
    return docs


# ───────────── 结果整理 ─────────────
def drop_deleted(session: Session, docs: list[LCDocument]) -> list[LCDocument]:
    """刚删除的文档,在索引重建完成前还在旧 FAISS 里 —— 这里把它们的块过滤掉。"""
    ids = {d.metadata.get("document_id") for d in docs}
    live = set(session.exec(select(Document.id).where(Document.id.in_(ids))).all()) if ids else set()
    return [d for d in docs if d.metadata.get("document_id") in live]


def format_for_prompt(docs: list[LCDocument], numbers: list[int] | None = None) -> str:
    """
    拼进 LLM 上下文:每段前标 [编号 - 文件名]。
    编号 = 该块在"本轮全部引用"里的序号(agent._remember 给出),模型在答案里写 [编号] 前端就能对应到同一条引用。
    """
    numbers = numbers or list(range(1, len(docs) + 1))
    return "\n\n".join(
        f"[{n} - {d.metadata.get('source') or '未知来源'}]\n{(d.page_content or '').strip()}"
        for n, d in zip(numbers, docs))


def citations_from_docs(session: Session, docs: list[LCDocument]) -> list[dict]:
    """检索结果 → 前端展示的引用。文件名取数据库里【当前】标题(文档改名后也正确)。"""
    ids = {d.metadata.get("document_id") for d in docs}
    titles = {x.id: x.title for x in session.exec(select(Document).where(Document.id.in_(ids)))} if ids else {}
    out = []
    for d in docs:
        m = d.metadata
        text = d.page_content or ""
        out.append({
            "chunk_id": m.get("chunk_id"), "document_id": m.get("document_id"),
            "source": titles.get(m.get("document_id")) or m.get("source") or "",
            "page_no": m.get("page"), "snippet": text[:200] + ("..." if len(text) > 200 else ""),
            "distance": m.get("_distance"),
        })
    return out
