"""付款域与集采域共享的纯常量、值对象与纯计算函数（仅依赖标准库与 `core/money.py`）。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.core.money import to_money

_ZERO = to_money(0)

CATEGORY_MATERIAL = "material"
CATEGORY_MECH = "mechanical"
MECHANICAL_NOTICE_START_MONTH = "2025-12"
CATEGORY_JC = "jc"
CATEGORIES = (CATEGORY_MATERIAL, CATEGORY_MECH, CATEGORY_JC)

FLOW_EFFECTIVE = "effective"
FLOW_REVOKED = "revoked"

FLOW_SOURCE_MANUAL = "manual"
FLOW_SOURCE_IMPORTED = "imported"

PAY_STATUS_PAID = "paid"
PAY_STATUS_UNPAID = "unpaid"

PAY_METHODS = ("现汇", "银行承兑", "商业承兑", "供应链", "其他")


def is_compatible_pay_method(contract_method: str, planned_method: str) -> bool:
    return bool(contract_method) and (
        contract_method == planned_method or (contract_method == "现汇" and planned_method == "供应链")
    )


BIZ_TYPE_LEASE = "付设备租赁款"
PAYEE_JC = "资产处集中采购"

HISTORY_CUTOFF = "2025-11"

TAG_IN = "纳入台账"
TAG_OUT = "不纳入"
TAGS: tuple[str, ...] = (TAG_IN, TAG_OUT)


def classify(biz_type: str, payee: str) -> str:
    """分类（§4.2.3，只有三类）：① 付设备租赁款 → 机械；② 收付单位=资产处集中采购 → 集采；③ 否则 → 辅材。"""
    if (biz_type or "").strip() == BIZ_TYPE_LEASE:
        return CATEGORY_MECH
    if (payee or "").strip() == PAYEE_JC:
        return CATEGORY_JC
    return CATEGORY_MATERIAL


def payment_status(paid_total, approved) -> str:
    """付款状态（只有两态）：已付金额（流水汇总）≥ 审批金额 ⇒ 已付清，否则未付清。"""
    return PAY_STATUS_PAID if to_money(paid_total) >= to_money(approved) else PAY_STATUS_UNPAID


def effective_total(flows: list[dict] | tuple[dict, ...]) -> Decimal:
    """流水合计 —— 只算生效流水（已撤销不计入）。"""
    total = _ZERO
    for f in flows:
        if str(f.get("status") or FLOW_EFFECTIVE) == FLOW_EFFECTIVE:
            total += to_money(f.get("amount") or 0)
    return total


@dataclass
class NoticeDebtView:
    """欠款计算用的通知书行视图（只读口径字段）。"""

    notice_id: int
    doc_date: str = ""
    category: str = CATEGORY_MATERIAL
    settle_stat: Decimal = _ZERO
    pay_stat: Decimal = _ZERO
    excluded: bool = False
    ownership_id: int | None = None
    payee: str = ""

    @property
    def debt_settlement(self) -> Decimal:
        if self.category == CATEGORY_MECH and self.doc_date[:7] <= HISTORY_CUTOFF:
            return _ZERO
        return self.settle_stat


@dataclass
class OpeningView:
    """期初占位行视图（手填；按其分类并入辅材/机械，不单列第四类）。"""

    category: str
    project_id: int | None
    cutoff_ym: str = ""
    settle_amount: Decimal = _ZERO
    paid_amount: Decimal = _ZERO
    opening_id: int = 0


def debt_by_category(
    rows: list[NoticeDebtView],
    openings: list[OpeningView],
    *,
    mech_settle_total: Decimal = _ZERO,
    jc_debt: Decimal | None = None,
) -> dict[str, Decimal]:
    """三类欠款（§4.5.1）—— 各按自己的口径独立复算。"""
    live = [r for r in rows if not r.excluded]

    def _sum(cat: str, attr: str) -> Decimal:
        return sum((getattr(r, attr) for r in live if r.category == cat), _ZERO)

    def _opening(cat: str) -> Decimal:
        return sum(
            (to_money(o.settle_amount) - to_money(o.paid_amount) for o in openings if o.category == cat),
            _ZERO,
        )

    material = _sum(CATEGORY_MATERIAL, "settle_stat") - _sum(CATEGORY_MATERIAL, "pay_stat") + _opening(CATEGORY_MATERIAL)
    mech_pay = _sum(CATEGORY_MECH, "pay_stat")
    mechanical = (
        to_money(mech_settle_total)
        + _sum(CATEGORY_MECH, "debt_settlement")
        - mech_pay
        + _opening(CATEGORY_MECH)
    )
    return {
        CATEGORY_MATERIAL: material,
        CATEGORY_MECH: mechanical,
        CATEGORY_JC: to_money(jc_debt) if jc_debt is not None else _ZERO,
    }


__all__ = [
    "BIZ_TYPE_LEASE",
    "CATEGORIES",
    "CATEGORY_JC",
    "CATEGORY_MATERIAL",
    "CATEGORY_MECH",
    "FLOW_EFFECTIVE",
    "FLOW_REVOKED",
    "FLOW_SOURCE_IMPORTED",
    "FLOW_SOURCE_MANUAL",
    "HISTORY_CUTOFF",
    "NoticeDebtView",
    "OpeningView",
    "PAYEE_JC",
    "PAY_METHODS",
    "is_compatible_pay_method",
    "PAY_STATUS_PAID",
    "PAY_STATUS_UNPAID",
    "TAGS",
    "TAG_IN",
    "TAG_OUT",
    "classify",
    "debt_by_category",
    "effective_total",
    "payment_status",
]
