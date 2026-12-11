"""
入口:把各功能模块的路由组装成一个 FastAPI 应用。

启动:  cd backend && uvicorn main:app --reload --port 8000
接口文档: http://127.0.0.1:8000/docs

这里只做"组装",不含任何业务逻辑。想知道某个接口做了什么,看对应的模块文件(见 README 的地图)。
"""
import logging
import uuid
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select
from starlette.middleware.sessions import SessionMiddleware

import auth, chat, conversations, documents, kb, memory, ops, projects  # noqa: E401  各模块的 router
from db import engine, init_db
from errors import AppError
from models import Document, IndexJob, now
from settings import settings
from tasks import enqueue_index_job

log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # 服务重启会打断后台任务:running 的标失败(其中的文档回到可重试状态),queued 的重新投递
    with Session(engine) as s:
        for job in s.exec(select(IndexJob).where(IndexJob.status == "running")):
            job.status, job.error_message, job.finished_at = "failed", "服务重启,任务中断", now()
            s.add(job)
            for d in s.exec(select(Document).where(Document.kb_id == job.kb_id, Document.status == "indexing")):
                d.status = "draft"
                s.add(d)
        s.commit()
        queued = [j.id for j in s.exec(select(IndexJob).where(IndexJob.status == "queued"))]
    for job_id in queued:
        enqueue_index_job(job_id)
    yield


app = FastAPI(title="mini-rag", lifespan=lifespan)

app.add_middleware(SessionMiddleware, secret_key=settings.SECRET_KEY, session_cookie="session",
                   max_age=settings.SESSION_MAX_AGE, same_site="lax")
app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Request-ID"])


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request.state.request_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:16]}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


# ── 统一错误格式:{error_code, message, details?} ──
def _err(request: Request, status: int, code: str, message: str, details=None) -> JSONResponse:
    body = {"error_code": code, "message": message, "request_id": getattr(request.state, "request_id", "")}
    if details:
        body["details"] = details
    return JSONResponse(status_code=status, content=body)


@app.exception_handler(AppError)
async def _app_error(request: Request, exc: AppError):
    return _err(request, exc.status, exc.code, exc.message, exc.details)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    return _err(request, 422, "VALIDATION_ERROR", "请求参数不合法", [
        {"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()])


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException):
    return _err(request, exc.status_code, "HTTP_ERROR", str(exc.detail))


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    log.exception("未处理的异常")
    return _err(request, 500, "INTERNAL_ERROR", "系统繁忙,请稍后重试")


for module in (auth, kb, documents, chat, conversations, projects, memory, ops):
    app.include_router(module.router, prefix="/api/v1")


@app.get("/healthz")
def healthz():
    return {"status": "ok", "db": "sqlite" if settings.DATABASE_URL.startswith("sqlite") else "postgres",
            "storage": settings.STORAGE_BACKEND, "tasks": settings.TASK_BACKEND,
            "cache": "redis" if settings.CACHE_REDIS_URL else "memory"}


# 前端 `npm run build` 之后,后端直接托管 frontend/dist,一个进程就能用(开发时用 vite 的 5173 即可)。
# 必须放在所有路由之后,否则 "/" 会抢走 /api。
_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if _dist.is_dir():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
