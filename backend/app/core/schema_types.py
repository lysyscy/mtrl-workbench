"""OpenAPI 渐进契约公共类型与大列表零重校验序列化工具。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter, WithJsonSchema

MONEY_PATTERN = r"^-?\d+\.\d{2}$"

MoneyStr = Annotated[
    str,
    StringConstraints(pattern=MONEY_PATTERN),
    WithJsonSchema(
        {
            "type": "string",
            "format": "decimal-money",
            "pattern": MONEY_PATTERN,
        }
    ),
]


class ApiResponseBase(BaseModel):
    """兼容增量演进的响应基类：放行未声明键，不破坏存量前端字段读取。"""

    model_config = ConfigDict(extra="allow")


def make_response_encoder(schema: Any) -> Callable[[object], bytes]:
    """为 >1,000 行大列表创建模块级单例 `TypeAdapter.dump_json` 编码器，避免路由层重复校验。"""
    adapter: TypeAdapter[Any] = TypeAdapter(schema)

    def encode(payload: object) -> bytes:
        return adapter.dump_json(payload, warnings=False)

    return encode


__all__ = ["ApiResponseBase", "MONEY_PATTERN", "MoneyStr", "make_response_encoder"]
