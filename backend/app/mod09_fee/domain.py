"""费用取数、金额校验和报表汇总。库存自动项按核算年月和仓库取出库安文费。"""

from __future__ import annotations

from decimal import Decimal
from typing import TypedDict

from app.core.money import ZERO, amount_text, sum_money, to_money
from app.core.period import default_period
from app.core.timing import shift_ym

# ---------------------------------------------------------------- 口径常量（唯一出口）

#: 自动项 = **唯一**的系统生成项：安全文明施工费（**按 CBS 分类**取数）
AUTO_NAME_MAIN = "安全文明施工费"
AUTO_NAME_NOTE = "按 CBS 分类"
AUTO_NAME = f"{AUTO_NAME_MAIN}（{AUTO_NAME_NOTE}）"

#: 取数点（§5.5）：库存单据明细里 CBS = 本类目、且方向 = 出库的金额
CBS_AWF = "CBS-安文费"
DIRECTION_OUT = "出库"

MSG_BAD_AMOUNT = "金额不合法：请填数字（2 位小数，允许 0 与负数），已保留原值"


def default_ym(now=None) -> str:
    """费用导出的默认年月为北京时间上月。"""
    return default_period("fee", now)


def parse_ym(raw) -> str | None:
    """核算年月：**只接受 `YYYY-MM`**（本页只开放「按月」，跨月 / 整年 / 全部一律不认）。"""
    v = str(raw if raw is not None else "").strip()
    if len(v) != 7 or v[4] != "-":
        return None
    if not (v[:4].isdigit() and v[5:].isdigit()):
        return None
    return v if 1 <= int(v[5:]) <= 12 else None


def parse_amount(raw) -> Decimal:
    """手填金额（§5.5 / §8.4 第 ③ 档）：**只拦「非数字」，允许 0 与负数**；空 ⇒ 0。"""
    text = amount_text(raw)
    if not text:
        return ZERO
    try:
        return to_money(text)
    except (ArithmeticError, ValueError) as exc:
        raise ValueError(MSG_BAD_AMOUNT) from exc


def amount_problem(raw) -> str | None:
    """金额判据出口 → `None` = 合法；否则返回**要显式报出**的消息（must-report）。"""
    try:
        parse_amount(raw)
    except ValueError as exc:
        return str(exc)
    return None


# ---------------------------------------------------------------- 取数（自动项 / 手填项）


class _AnnualAmounts(TypedDict):
    item: str
    business_key: str
    manual: bool
    prior: Decimal | None
    months: list[Decimal | None]


class _AnnualBucket(_AnnualAmounts):
    periods: set[str]


class _AnnualRow(_AnnualAmounts):
    periods: list[str]
    total: Decimal


def annual_rows(*, year: str, project_key: str, items: list[dict], inv_rows: list[dict]) -> dict:
    """按原始项名汇总；空月与真实零分开，累计只加往年及所选年。"""
    rows: dict[str, _AnnualBucket] = {AUTO_NAME: {"item": AUTO_NAME, 'business_key': AUTO_NAME, "manual": False, "prior": ZERO,
                        "months": [ZERO for _ in range(12)], "periods": set()}}

    def add(name, ym, amount, manual, key=None):
        if not parse_ym(ym) or ym > f"{year}-12":
            return
        key = key or name
        row = rows.setdefault(key, {"item": name, 'business_key': key, "manual": manual, "prior": None,
                                    "months": [None for _ in range(12)], "periods": set()})
        row["manual"] = row["manual"] or manual
        row["periods"].add(ym)
        value = parse_amount(amount)
        if ym < f"{year}-01":
            row["prior"] = (row["prior"] or ZERO) + value
        else:
            month = int(ym[5:]) - 1
            row["months"][month] = (row["months"][month] or ZERO) + value

    for r in inv_rows:
        if r.get("warehouse") == project_key and r.get("cbs") == CBS_AWF and r.get("direction") == DIRECTION_OUT:
            add(AUTO_NAME, str(r.get("ym") or ""), r.get("amount"), False)
    for r in items:
        add(str(r.get("name") or ""), str(r.get("ym") or ""), r.get("amount"), r.get('manual', True), r.get('key'))
    result: list[_AnnualRow] = []
    for row in rows.values():
        total = (row["prior"] or ZERO) + sum((v or ZERO for v in row["months"]), ZERO)
        result.append({**row, "periods": sorted(row["periods"]), "total": total})
    return {"rows": result, "prior": sum((r["prior"] or ZERO for r in result), ZERO),
            "months": [sum((r["months"][i] or ZERO for r in result), ZERO) for i in range(12)],
            "total": sum((r["total"] for r in result), ZERO)}


def export_rows(*, end_ym: str, project_key: str, items: list[dict], inv_rows: list[dict]) -> dict:
    """从首个非零费用月连续展开到截止月，保留范围内的空值和真实零。"""
    amounts = {AUTO_NAME: {}}
    names = {AUTO_NAME: AUTO_NAME}

    def add(name, ym, amount, key=None):
        if not parse_ym(ym) or ym > end_ym:
            return
        key = key or name
        names[key] = name
        values = amounts.setdefault(key, {})
        values[ym] = values.get(ym, ZERO) + parse_amount(amount)

    for row in inv_rows:
        if (row.get('warehouse') == project_key and row.get('cbs') == CBS_AWF
                and row.get('direction') == DIRECTION_OUT):
            add(AUTO_NAME, str(row.get('ym') or ''), row.get('amount'))
    for row in items:
        add(str(row.get('name') or ''), str(row.get('ym') or ''), row.get('amount'), row.get('key'))
    amounts = {name: {ym: sum_money([value]) for ym, value in values.items()}
               for name, values in amounts.items()}
    nonzero = [ym for values in amounts.values() for ym, value in values.items() if value != ZERO]
    months = [min(nonzero)] if nonzero else []
    while months and months[-1] < end_ym:
        months.append(shift_ym(months[-1], 1))
    rows = []
    for key, values in amounts.items():
        cells = [values.get(month) for month in months]
        rows.append({'item': names[key], 'months': cells,
                     'total': sum_money(v for v in cells if v is not None)
                     if any(v is not None for v in cells) else None})
    return {'months': months, 'rows': rows}


# ---------------------------------------------------------------- 行装配（视图只取值）
