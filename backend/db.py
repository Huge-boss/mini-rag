"""数据库连接。SQLite / Postgres 由 settings.DATABASE_URL 决定,其它代码不关心。"""
from sqlmodel import Session, SQLModel, create_engine

from settings import settings

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")

engine = create_engine(
    settings.DATABASE_URL,
    # SQLite 默认只允许创建连接的线程使用;后台索引任务在别的线程里,所以要放开
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
    pool_pre_ping=not _is_sqlite,
)


def init_db() -> None:
    import models  # noqa: F401  (导入后表才会注册到 metadata)

    SQLModel.metadata.create_all(engine)


def get_session():
    """FastAPI 依赖:每个请求一个 Session。"""
    with Session(engine) as session:
        yield session
