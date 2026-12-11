"""
后台任务投递:索引很慢(要调 Embedding API),所以不能卡住上传请求。

    TASK_BACKEND=inline(默认)  FastAPI 的 BackgroundTasks,在服务进程的线程里跑。不需要任何外部服务。
    TASK_BACKEND=celery        投递给 Celery worker。需要 Redis;另开终端运行:
                               celery -A tasks:celery_app worker --pool=solo   (Windows 要 solo)

两种方式最终调用的都是同一个函数 ingest.run_index_job。
"""
from fastapi import BackgroundTasks

from ingest import run_index_job
from settings import settings

celery_app = None
if settings.TASK_BACKEND == "celery":
    from celery import Celery

    celery_app = Celery("tasks", broker=settings.CELERY_BROKER_URL, backend=settings.CELERY_RESULT_BACKEND)

    @celery_app.task(name="run_index_job")
    def _celery_run_index_job(job_id: str) -> None:
        run_index_job(job_id)


def enqueue_index_job(job_id: str, background: BackgroundTasks | None = None) -> None:
    if celery_app is not None:
        celery_app.send_task("run_index_job", args=[job_id])
    elif background is not None:
        background.add_task(run_index_job, job_id)
    else:  # 没有请求上下文(如启动时恢复任务):直接开线程
        import threading

        threading.Thread(target=run_index_job, args=(job_id,), daemon=True).start()
