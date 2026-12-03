"""付款通知书列表排序。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


def _sort_key(value: object):
    """排序键：能当金额 / 数字读的**按数值**排，其余按文本排（数值列不得按字符串排）。"""
    text = "" if value is None else str(value).strip()
    try:
        return (0, Decimal(text.replace(",", "")))
    except (InvalidOperation, ValueError):
        return (1, text)


def _cell(row, column):
    if isinstance(row, dict):
        return row.get(column)
    return getattr(row, column, "")


SORT_NONE = 0
SORT_ASC = 1
SORT_DESC = -1


def sort_rows(rows, *, column: str, direction: int, pinned=None) -> list:
    """按某列排序；`SORT_NONE` ⇒ 原序。

    ⚠️ **钉住行**（含「合计 / 总计 / 小计」的行、空态提示行）**恒在最底、不参与排序**（设计规则）。
    """
    data: list = []
    held: list = []
    for row in rows or ():
        (held if (pinned is not None and pinned(row)) else data).append(row)
    if int(direction) == SORT_NONE:
        return data + held
    ordered = sorted(data, key=lambda r: _sort_key(_cell(r, column)), reverse=int(direction) == SORT_DESC)
    return list(ordered) + held


__all__ = ["SORT_NONE", "SORT_ASC", "SORT_DESC", "sort_rows"]
