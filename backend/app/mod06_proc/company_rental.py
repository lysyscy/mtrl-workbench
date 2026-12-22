"""工程公司内租月值和累计值的只读来源。"""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, TypedDict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import MustReportError
from app.core.money import ZERO
from app.mod01_projects import service as projects
from app.mod06_proc.models import ProcCompanyRentalHistory
from app.mod16_equipment import service as equipment

COMPANY_RENTAL_CUTOFF = '2026-11'
COMPANY_RENTAL_COLUMN = 'mech_0'
CompanyRentalSource = Literal['unlinked', 'history', 'equipment', 'unopened', 'unconfirmed']


class UnlinkedRental(TypedDict):
    name: str
    amount: str
    line_count: int


class CompanyRentalAlerts(TypedDict):
    month_opened: bool
    rental_confirmed: bool
    has_draft_rental: bool
    pending_count: int
    pending_by_warehouse: dict[str, int]
    unlinked_positive: list[UnlinkedRental]


@dataclass
class CompanyRentalProjection:
    warehouses: set[str] = field(default_factory=set)
    opened_months: set[str] = field(default_factory=set)
    amounts: dict[str, dict[str, Decimal | None]] = field(default_factory=dict)
    alerts: dict[str, CompanyRentalAlerts] = field(default_factory=dict)
    draft_months: set[str] = field(default_factory=set)

    def source(self, warehouse: str, ym: str) -> CompanyRentalSource:
        if ym >= COMPANY_RENTAL_CUTOFF and ym in self.draft_months:
            return 'unconfirmed'
        if ym >= equipment.RENTAL_CONFIRMATION_CUTOFF and ym not in self.opened_months:
            return 'unconfirmed'
        if warehouse not in self.warehouses:
            return 'unlinked'
        if ym < COMPANY_RENTAL_CUTOFF:
            return 'history'
        return 'equipment' if ym in self.opened_months else 'unopened'

    def monthly(self, warehouse: str, ym: str) -> Decimal | None:
        if self.source(warehouse, ym) == 'unopened':
            return ZERO
        return self.amounts.get(warehouse, {}).get(ym)

    def cumulative(self, warehouse: str, ym: str) -> str | None:
        if warehouse not in self.warehouses:
            return None
        amount = sum((value for month, value in self.amounts.get(warehouse, {}).items()
                      if month <= ym and value is not None), ZERO)
        return format(amount, '.2f')

    def month_alerts(self, ym: str) -> CompanyRentalAlerts:
        confirmed = ym in self.opened_months
        return self.alerts.get(ym, {'month_opened': confirmed, 'rental_confirmed': confirmed,
                                    'has_draft_rental': ym in self.draft_months, 'pending_count': 0,
                                    'pending_by_warehouse': {}, 'unlinked_positive': []})


def load_company_rental_projection(db: Session, *, through: str | None = None,
                                   warehouses: dict[int, str] | None = None) -> CompanyRentalProjection:
    if warehouses is None:
        warehouses = {p.id: p.warehouse_name for p in projects.all_projects(db) if p.warehouse_name}
    history = select(ProcCompanyRentalHistory.project_id, ProcCompanyRentalHistory.ym, ProcCompanyRentalHistory.amount)
    if through is not None:
        history = history.where(ProcCompanyRentalHistory.ym <= through)
    amounts: dict[str, dict[str, Decimal | None]] = defaultdict(dict)
    for project_id, month, amount in db.execute(history):
        if project_id in warehouses:
            amounts[warehouses[project_id]][month] = amount
    facts = equipment.load_company_rental_facts(db, since=COMPANY_RENTAL_CUTOFF, through=through)
    result = CompanyRentalProjection(warehouses=set(warehouses.values()), opened_months=facts.confirmed_months,
                                     amounts=amounts, draft_months=facts.draft_months)
    for group in facts.groups:
        warehouse = warehouses.get(group.project) if isinstance(group.project, int) else None
        if warehouse:
            amounts[warehouse][group.month] = group.amount
        alerts = result.alerts.setdefault(group.month, result.month_alerts(group.month))
        if group.pending_count:
            alerts['pending_count'] += group.pending_count
            if warehouse:
                by_warehouse = alerts['pending_by_warehouse']
                by_warehouse[warehouse] = by_warehouse.get(warehouse, 0) + group.pending_count
        if isinstance(group.project, str) and group.amount is not None and group.amount > ZERO:
            alerts['unlinked_positive'].append({'name': group.project, 'amount': format(group.amount, '.2f'),
                                                'line_count': group.line_count})
    for alerts in result.alerts.values():
        alerts['unlinked_positive'].sort(key=lambda group: group['name'])
    return result


def reject_company_rental_write(columns) -> None:
    if COMPANY_RENTAL_COLUMN in columns:
        raise MustReportError('工程公司内租金额为只读，请在设备台账核对计租，历史月份使用核定金额。')
