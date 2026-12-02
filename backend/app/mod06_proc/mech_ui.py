"""校验过程资料机械单格金额，保留空值与显式零值。"""

from __future__ import annotations

from decimal import Decimal

from app.core.money import MoneyError, to_money
from app.mod06_proc import domain as D

PLACEHOLDER_YM = "YYYY-MM"


def parse_mech_values(raw) -> dict[str, Decimal | None]:
    """空值留空，非数字或负数拒绝保存。"""
    out: dict[str, Decimal | None] = {}
    for i, label in enumerate(D.MECH_COLUMNS):
        key = f"mech_{i}"
        value = (raw or {}).get(key)
        text = ("" if value is None else str(value)).strip().replace(",", "")
        if not text:
            out[key] = None
            continue
        try:
            value = to_money(text)
        except (MoneyError, ArithmeticError, ValueError) as exc:
            raise ValueError(f"「{label}」不是数字：{text!r}") from exc
        if value < 0:
            raise ValueError(f"「{label}」不得为负数（当前 {value}）")
        out[key] = value
    return out


__all__ = ["PLACEHOLDER_YM", "parse_mech_values"]
