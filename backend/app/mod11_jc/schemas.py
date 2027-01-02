"""MOD-11 集采台账 OpenAPI 响应契约。"""

from __future__ import annotations

from typing import Any

from app.core.schema_types import ApiResponseBase, MoneyStr


class JcContractRowOut(ApiResponseBase):
    id: int
    project_seq: int | str | None = None
    date: str = ""
    material: str = ""
    contract_no: str = ""
    approve_status: str = ""
    supplier: str = ""
    contract_amt: MoneyStr | None = None
    inv_sum: MoneyStr | None = None
    trade_co: str | None = None
    trade_contract_amt: MoneyStr | None = None
    trade_inv_sum: MoneyStr | None = None
    settle: MoneyStr | None = None
    pay_sum: MoneyStr | None = None
    debt: MoneyStr | None = None
    payment_term: str = ""
    payment_method: str = ""
    remark: str = ""
    tag: str = ""
    arch: str = ""
    arch_no: str = ""
    ret_date: str = ""
    missing_in_i8: bool = False


class JcListResponse(ApiResponseBase):
    rows: list[JcContractRowOut]
    count: int
    totals: dict[str, MoneyStr | None]
    columns: list[dict[str, Any]]
    sum_keys: list[str]
    projects: list[dict[str, Any]]
    tags: list[str]
    payment_methods: list[str]
    fetch_default_since: str


class JcInvoiceItemOut(ApiResponseBase):
    id: int
    date: str = ""
    amount: MoneyStr | None = None


class JcPaymentItemOut(ApiResponseBase):
    contract_id: int
    notice_id: int | None = None
    alloc_amount: MoneyStr | None = None
    alloc_order: int = 0
    split_count: int = 0
    is_split: bool = False
    id: int | None = None
    date: str = ""
    amount: MoneyStr | None = None
    source: str = ""


class JcDetailDataOut(ApiResponseBase):
    id: int
    contract_amt: MoneyStr | None = None
    inv_sum: MoneyStr | None = None
    trade_contract_amt: MoneyStr | None = None
    trade_inv_sum: MoneyStr | None = None
    settle: MoneyStr | None = None
    pay_sum: MoneyStr | None = None
    debt: MoneyStr | None = None
    supplier_invoices: list[JcInvoiceItemOut]
    trade_invoices: list[JcInvoiceItemOut]
    payments: list[JcPaymentItemOut]
    payment_display_rows: list[JcPaymentItemOut]


class JcDetailResponse(ApiResponseBase):
    ok: bool
    kind: str
    message: str
    data: JcDetailDataOut | None = None
