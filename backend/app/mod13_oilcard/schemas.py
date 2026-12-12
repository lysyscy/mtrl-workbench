"""MOD-13 油卡台账与对账 OpenAPI 响应契约。"""

from __future__ import annotations

from app.core.schema_types import ApiResponseBase, MoneyStr


class OilLedgerEntryOut(ApiResponseBase):
    id: int
    request_id: str | None = None
    kind: str
    account_id: int
    project_id: int
    card_id: int | None = None
    date_text: str
    entry_date: str | None = None
    amount: MoneyStr
    remark: str
    related_entry_id: int | None = None
    transfer_id: str | None = None
    version: str


class OilLedgerResponse(ApiResponseBase):
    entries: list[OilLedgerEntryOut]
    total_amount: MoneyStr


class OilOpeningRowOut(ApiResponseBase):
    id: int
    project_id: int
    account_id: int
    date_text: str
    cutoff_ym: str
    amount: MoneyStr
    remark: str
    source_note: str


class OilOpeningsResponse(ApiResponseBase):
    rows: list[OilOpeningRowOut]
    total_amount: MoneyStr


class OilReconciliationRowOut(ApiResponseBase):
    account_id: int
    project_id: int
    card_id: int | None = None
    primary_card_id: int | None = None
    current: bool
    recharge_amount: MoneyStr
    opening_amount: MoneyStr
    total_amount: MoneyStr
    invoiced_amount: MoneyStr
    difference_amount: MoneyStr


class OilReconciliationResponse(ApiResponseBase):
    rows: list[OilReconciliationRowOut]
    total_amount: MoneyStr
    invoiced_amount: MoneyStr
    difference_amount: MoneyStr
