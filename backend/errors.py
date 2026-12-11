"""统一错误:业务代码 raise AppError,main.py 把它转成 JSON {error_code, message}。"""


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: dict | None = None):
        self.code = code
        self.message = message
        self.status = status
        self.details = details
        super().__init__(message)


def not_found(what: str) -> AppError:
    return AppError("NOT_FOUND", f"{what}不存在", 404)


def forbidden(message: str = "无权访问") -> AppError:
    return AppError("FORBIDDEN", message, 403)
