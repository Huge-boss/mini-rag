"""
文件存储:上传的 PDF、缩略图放哪儿。

只有 5 个动作:put_file / put_bytes / delete / exists / local_copy。
默认存本地磁盘;STORAGE_BACKEND=s3 时存 MinIO/S3(boto3)。上层完全不用关心。
"""
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from settings import settings


class LocalStorage:
    def __init__(self):
        self.root = settings.DATA_DIR / "files"
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:  # 防止 key 里带 .. 逃出目录
            raise ValueError("非法 key")
        return p

    def put_file(self, src_path: str, key: str) -> None:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_path, dst)

    def put_bytes(self, key: str, data: bytes) -> None:
        dst = self._path(key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    @contextmanager
    def local_copy(self, key: str):
        """给一个可读的本地路径。本地存储直接返回原文件,不复制。"""
        yield str(self._path(key))


class S3Storage:
    def __init__(self):
        import boto3

        self.bucket = settings.S3_BUCKET
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
        )
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except Exception:
            try:
                self.client.create_bucket(Bucket=self.bucket)  # 桶不存在就创建
            except Exception as e:
                raise RuntimeError(
                    f"无法连接对象存储 {settings.S3_ENDPOINT}(桶 {self.bucket}):{e}\n"
                    "→ 请先启动 MinIO(如 D:\\minio\\start.bat),或在 .env 里设 STORAGE_BACKEND=local") from e

    def put_file(self, src_path: str, key: str) -> None:
        self.client.upload_file(src_path, self.bucket, key)

    def put_bytes(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    @contextmanager
    def local_copy(self, key: str):
        """S3 要先下载到临时文件,用完删除。"""
        fd, tmp = tempfile.mkstemp(suffix=".bin")
        os.close(fd)
        try:
            self.client.download_file(self.bucket, key, tmp)
            yield tmp
        finally:
            Path(tmp).unlink(missing_ok=True)


storage = S3Storage() if settings.STORAGE_BACKEND == "s3" else LocalStorage()
