"""
全部配置,只此一处。所有值来自环境变量 / mini-rag/.env。

设计原则 ——「配了才启用,没配自动降级」:
    DATABASE_URL        没配 → SQLite 文件        配了 → Postgres
    STORAGE_BACKEND     默认 local(本地磁盘)      s3   → MinIO / S3
    TASK_BACKEND        默认 inline(后台线程)     celery → Celery worker
    CACHE_REDIS_URL     没配 → 进程内存缓存       配了 → Redis(检索缓存 + 限流)
这样没装 Docker 也能完整跑;以后上 Postgres/Redis/MinIO/Celery 只改 .env,不改代码。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(BACKEND_DIR.parent / ".env")


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes")


def _csv(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


class Settings:
    # ── LLM / Embedding(任何 OpenAI 兼容接口)──
    LLM_API_KEY = os.getenv("LLM_API_KEY", "")
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
    EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY", "")
    EMBEDDING_BASE_URL = os.getenv("EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1")
    EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")

    # ── Web ──
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me-please-use-a-long-random-string")
    CORS_ORIGINS = _csv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    SESSION_MAX_AGE = int(os.getenv("SESSION_MAX_AGE", str(14 * 24 * 3600)))

    # ── 数据目录 / 数据库 ──
    DATA_DIR = Path(os.getenv("DATA_DIR", str(BACKEND_DIR / "data")))
    DATABASE_URL = os.getenv("DATABASE_URL", "").strip() or f"sqlite:///{DATA_DIR / 'app.db'}"
    # FAISS 在 Windows 上不认中文路径,索引目录必要时单独指到纯英文路径
    INDEX_DIR = Path(os.getenv("INDEX_DIR", str(DATA_DIR / "indexes")))

    # ── 文件存储 ──
    STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local")  # local | s3
    # 兼容 helper 的变量名 S3_ENDPOINT_INTERNAL,同一份 MinIO 配置可以直接照抄
    S3_ENDPOINT = os.getenv("S3_ENDPOINT") or os.getenv("S3_ENDPOINT_INTERNAL", "http://127.0.0.1:9000")
    S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "minioadmin")
    S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "minioadmin123")
    S3_BUCKET = os.getenv("S3_BUCKET", "kb-files")
    S3_REGION = os.getenv("S3_REGION", "us-east-1")

    # ── 后台任务 ──
    TASK_BACKEND = os.getenv("TASK_BACKEND", "inline")  # inline | celery
    CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/1")
    CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2")

    # ── 缓存 / 限流 ──
    CACHE_REDIS_URL = os.getenv("CACHE_REDIS_URL", "").strip()
    RETRIEVAL_CACHE_TTL = int(os.getenv("RETRIEVAL_CACHE_TTL", "600"))
    RATE_LIMIT_ENABLED = _bool("CHAT_RATE_LIMIT_ENABLED", False)
    RATE_LIMIT_PER_MINUTE = int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "20"))
    RATE_LIMIT_CONCURRENT = int(os.getenv("CHAT_CONCURRENT_LIMIT", "2"))

    # ── RAG 参数 ──
    CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "500"))
    CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "100"))
    SEARCH_K = int(os.getenv("SEARCH_K", "5"))
    # FAISS L2 距离上限(越小越相似),超过就当"检索不到"。0 = 不按距离过滤
    # 数值用 `python eval/run_eval.py` 标定
    RETRIEVAL_MAX_DISTANCE = float(os.getenv("RETRIEVAL_MAX_DISTANCE", "1.05"))  # bge-m3 + Golden20 标定:库内≤0.89,库外≥1.18

    # ── Rerank(默认关)──
    RERANK_ENABLED = _bool("RERANK_ENABLED", False)
    RERANK_API_KEY = os.getenv("RERANK_API_KEY", "") or os.getenv("EMBEDDING_API_KEY", "")
    RERANK_BASE_URL = os.getenv("RERANK_BASE_URL", "https://api.siliconflow.cn/v1")
    RERANK_MODEL = os.getenv("RERANK_MODEL", "Qwen/Qwen3-Reranker-8B")
    RERANK_POOL = int(os.getenv("RERANK_RETRIEVE_K", "20"))  # 先多召回再精排

    # ── 对话历史 / 记忆 ──
    HISTORY_MAX_TOKENS = int(os.getenv("CHAT_HISTORY_MAX_TOKENS", "2000"))
    MEMORY_INJECT_ENABLED = _bool("MEMORY_INJECT_ENABLED", True)
    MEMORY_EXTRACT_ENABLED = _bool("MEMORY_EXTRACT_ENABLED", False)  # 抽取要多花一次 LLM 调用
    MEMORY_MAX_INJECT = int(os.getenv("MEMORY_MAX_INJECT", "8"))

    THUMBNAIL_WIDTH = int(os.getenv("THUMBNAIL_MAX_WIDTH", "400"))


settings = Settings()
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.INDEX_DIR.mkdir(parents=True, exist_ok=True)
