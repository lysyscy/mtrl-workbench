"""Calculate monthly balances and apply explicit, zero-net offsets in record order."""
from collections import defaultdict
from decimal import Decimal
from typing import Iterable, Sequence

from sqlalchemy import select

from app.core.money import ZERO
from app.mod06_proc.mech_reconciliation import currency
from app.mod06_proc.workbench_models import MechanicalMonthOffset

RELATIONS = ('report', 'internal')


def load_offsets(session, project_ids):
    grouped = defaultdict(list)
    for offset in session.scalars(select(MechanicalMonthOffset).where(
        MechanicalMonthOffset.project_id.in_(project_ids)).order_by(MechanicalMonthOffset.id)):
        grouped[offset.project_id].append(offset)
    return grouped


def offset_limit(negative: Decimal | None, positive: Decimal | None) -> Decimal:
    if negative is None or positive is None:
        return ZERO
    return max(ZERO, min(-negative, positive))


def apply_month_offsets(months: list[dict], items: Iterable[dict], offsets: Sequence[MechanicalMonthOffset]):
    by_relation = {relation: {} for relation in RELATIONS}
    for row in months:
        for relation, values in by_relation.items():
            raw = row[f'{relation}_diff']
            if raw is not None:
                values[row['ym']] = Decimal(raw)

    for item in items:
        values = by_relation.get(item['relation'])
        if values is None or item['kind'] == 'clue':
            continue
        origin = item['origin_month']
        if origin in values:
            values[origin] -= Decimal(item['remaining_amount'])
        if item['kind'] == 'timing':
            for clearing in item['clearings']:
                if clearing['mode'] != 'prospective' or clearing['undone_at']:
                    continue
                target, amount = clearing['target_month'], Decimal(clearing['amount'])
                if origin in values and target in values:
                    values[origin] -= amount
                    values[target] += amount

    views = []
    for offset in offsets:
        values = by_relation[offset.relation]
        negative, positive = offset.negative_ym, offset.positive_ym
        stale = offset.amount > offset_limit(values.get(negative), values.get(positive))
        if not stale:
            values[negative] += offset.amount
            values[positive] -= offset.amount
        views.append({'offset_id': str(offset.id), 'relation': offset.relation, 'negative_ym': negative,
                      'positive_ym': positive, 'amount': currency(offset.amount), 'note': offset.note,
                      'created_at': offset.created_at.isoformat(), 'stale': stale})

    for row in months:
        for relation, values in by_relation.items():
            row[f'{relation}_remaining'] = currency(values.get(row['ym']))
    return views
