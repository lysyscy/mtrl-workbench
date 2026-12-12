"""油卡联动查询注册表（装配层 · 绝对叶子件）。

本件禁止导入任何 `app.*`，用于反转 `mod07_setl` / `mod09_fee` 对 `mod13_oilcard` 的依赖。
所有回调首参均接收调用方当前 `session`。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

HasBigCustomFn = Callable[[Any, int], bool]
BigOilAmountsFn = Callable[..., dict[int, Any]]
FeeFactsFn = Callable[..., list[dict[str, Any]]]

_HAS_BIG_CUSTOM: HasBigCustomFn | None = None
_BIG_OIL_AMOUNTS: BigOilAmountsFn | None = None
_FEE_FACTS: FeeFactsFn | None = None


def register_has_big_custom(fn: HasBigCustomFn) -> None:
    global _HAS_BIG_CUSTOM
    _HAS_BIG_CUSTOM = fn


def has_big_custom(session: Any, project_id: int) -> bool:
    if _HAS_BIG_CUSTOM is None:
        raise RuntimeError(
            "油卡联动注册表「has_big_custom」尚未装配 —— 请先调用 `app.domain_bindings.register_all()`"
        )
    return _HAS_BIG_CUSTOM(session, project_id)


def register_big_oil_amounts(fn: BigOilAmountsFn) -> None:
    global _BIG_OIL_AMOUNTS
    _BIG_OIL_AMOUNTS = fn


def big_oil_amounts(session: Any, *, project_ids: Any, ym: str) -> dict[int, Any]:
    if _BIG_OIL_AMOUNTS is None:
        raise RuntimeError(
            "油卡联动注册表「big_oil_amounts」尚未装配 —— 请先调用 `app.domain_bindings.register_all()`"
        )
    return _BIG_OIL_AMOUNTS(session, project_ids=project_ids, ym=ym)


def register_fee_facts(fn: FeeFactsFn) -> None:
    global _FEE_FACTS
    _FEE_FACTS = fn


def fee_facts(session: Any, *, project_id: int, end_ym: str) -> list[dict[str, Any]]:
    if _FEE_FACTS is None:
        raise RuntimeError(
            "油卡联动注册表「fee_facts」尚未装配 —— 请先调用 `app.domain_bindings.register_all()`"
        )
    return _FEE_FACTS(session, project_id=project_id, end_ym=end_ym)


__all__ = [
    "big_oil_amounts",
    "fee_facts",
    "has_big_custom",
    "register_big_oil_amounts",
    "register_fee_facts",
    "register_has_big_custom",
]
