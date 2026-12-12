"""MOD-06 过程资料与机械费 OpenAPI 响应契约。"""

from __future__ import annotations

from typing import Any

from app.core.schema_types import ApiResponseBase, MoneyStr


class MechScreenResponse(ApiResponseBase):
    mech: dict[str, dict[str, list[float | None]]]
    count: int
    columns: list[str]
    sections: dict[str, dict[str, Any]]
    sources: dict[str, dict[str, Any]]
    effective_signatures: dict[str, dict[str, str]]
    detail_signatures: dict[str, dict[str, str]]
    effective_values: dict[str, dict[str, dict[str, MoneyStr | None]]]
    mech_0_source: dict[str, dict[str, Any]]
    manual_months: dict[str, list[str]]


class ProcMaterialSaveResponse(ApiResponseBase):
    ok: bool
    warehouse: str
    ym: str
    column: str


class ProcMechCellSaveResponse(ApiResponseBase):
    ok: bool
    ym: str
    warehouse: str
    columns: list[str]
    message: str
