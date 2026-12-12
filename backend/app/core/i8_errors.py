"""i8 跨模块公共异常定义（纯错误类型，不依赖任何业务包）。"""

from __future__ import annotations

from app.core.errors import AppError, ExternalServiceError


class StrictSessionStopped(AppError):
    """浏览器通道要求整次动作停止；业务容错不得将其降级为空结果。"""


class I8OnlineConflictError(ExternalServiceError):
    code = "i8_online_conflict"
    http_status = 409


__all__ = ["I8OnlineConflictError", "StrictSessionStopped"]
