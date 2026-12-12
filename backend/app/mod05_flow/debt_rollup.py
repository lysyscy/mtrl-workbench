"""欠款按项目归集，供应商明细从同一份项目余额分解。"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.core.money import ZERO, sum_money, to_money
from app.core.payment_contracts import TAG_IN
from .domain import HISTORY_CUTOFF, DebtFacts, NoticeDebtView, OpeningView, debt_by_category
from .models import CATEGORY_JC, CATEGORY_MATERIAL, CATEGORY_MECH

DebtCategory = Literal["jc", "material", "mechanical"]
ProjectId = int | None
OPENING_LABEL = "历史期初（未区分供应商）"
NO_SUPPLIER = "未填供应商"
UNASSIGNED_LABEL = "待指定归属"


@dataclass(frozen=True)
class ContractDebt:
    project_id: ProjectId
    supplier: str
    amount: Decimal


@dataclass(frozen=True)
class ProjectDebtRollup:
    by_project: dict[ProjectId, dict[str, Decimal]]
    contracts: list[ContractDebt]
    jc_skipped: int


def _supplier_name(value: str | None) -> str:
    return (value or "").strip() or NO_SUPPLIER


def project_debts(facts: DebtFacts) -> ProjectDebtRollup:
    notices: dict[ProjectId, list[NoticeDebtView]] = defaultdict(list)
    openings: dict[ProjectId, list[OpeningView]] = defaultdict(list)
    for row in facts.rows:
        notices[row.ownership_id if row.ownership_id in facts.index else None].append(row)
    for row in facts.openings:
        openings[row.project_id if row.project_id in facts.index else None].append(row)

    by_wh = {p.warehouse_name: pid for pid, p in facts.index.items() if p.warehouse_name}
    jc: dict[ProjectId, Decimal] = defaultdict(lambda: ZERO)
    contracts: list[ContractDebt] = []
    skipped = 0
    for row in facts.jc_rows:
        if row["tag"] != TAG_IN:
            skipped += 1
            continue
        pid = by_wh.get(row.get("project_key"))
        if pid is None:
            skipped += 1
        amount = to_money(row["debt"])
        jc[pid] += amount
        contracts.append(ContractDebt(pid, _supplier_name(row.get("supplier")), amount))

    project_ids = set(notices) | set(openings) | set(facts.mech_by_month) | set(jc)
    return ProjectDebtRollup({
        pid: debt_by_category(
            notices.get(pid, []), openings.get(pid, []),
            mech_settle_total=sum_money(facts.mech_by_month.get(pid, {}).values()) if pid is not None else ZERO,
            jc_debt=jc.get(pid, ZERO),
        )
        for pid in project_ids
    }, contracts, skipped)


@dataclass(frozen=True)
class ProjectSupplierDebtRow:
    supplier: str
    amounts: dict[str, Decimal]
    is_opening: bool = False

    @property
    def total(self) -> Decimal:
        return sum_money(self.amounts.values())


@dataclass(frozen=True)
class SupplierDebtItem:
    supplier: str
    amount: Decimal
    is_opening: bool


def supplier_debts(facts: DebtFacts, rollup: ProjectDebtRollup) -> dict[ProjectId, list[ProjectSupplierDebtRow]]:
    named: dict[ProjectId, dict[str, dict[str, Decimal]]] = defaultdict(dict)
    for contract in rollup.contracts:
        amounts = named[contract.project_id].setdefault(contract.supplier, {})
        amounts[CATEGORY_JC] = amounts.get(CATEGORY_JC, ZERO) + contract.amount
    for row in facts.rows:
        if row.excluded or row.category not in (CATEGORY_MATERIAL, CATEGORY_MECH) or row.doc_date[:7] <= HISTORY_CUTOFF:
            continue
        pid = row.ownership_id if row.ownership_id in facts.index else None
        amounts = named[pid].setdefault(_supplier_name(row.payee), {})
        amounts[row.category] = amounts.get(row.category, ZERO) + row.debt_settlement - row.pay_stat

    result: dict[ProjectId, list[ProjectSupplierDebtRow]] = {}
    for pid, totals in rollup.by_project.items():
        rows = [ProjectSupplierDebtRow(supplier, amounts) for supplier, amounts in named[pid].items()]
        opening = {}
        for category in (CATEGORY_MATERIAL, CATEGORY_MECH):
            residual = totals[category] - sum_money(row.amounts.get(category, ZERO) for row in rows)
            if residual:
                opening[category] = residual
        if opening:
            rows.append(ProjectSupplierDebtRow(OPENING_LABEL, opening, True))
        result[pid] = sorted(rows, key=lambda row: (row.is_opening, -row.total, row.supplier))
    return result


def supplier_breakdown(
    projects: dict[ProjectId, list[ProjectSupplierDebtRow]], category: DebtCategory,
) -> list[SupplierDebtItem]:
    totals: dict[tuple[bool, str], Decimal] = defaultdict(lambda: ZERO)
    for rows in projects.values():
        for row in rows:
            if category in row.amounts:
                totals[row.is_opening, row.supplier] += row.amounts[category]
    return sorted(
        (SupplierDebtItem(supplier, amount, opening) for (opening, supplier), amount in totals.items()),
        key=lambda item: (item.is_opening, -item.amount, item.supplier),
    )
