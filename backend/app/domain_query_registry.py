"""跨域只读查询注册表（装配层 · 绝对叶子件）。

本件禁止导入任何 `app.*`，用于解除 `mod07_setl` / `mod05_flow` 对 `mod06_proc` 的反向依赖。
所有回调首参均接收调用方当前 `session`。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

LoadMechFn = Callable[..., list[dict[str, Any]]]

_LOAD_MECH: LoadMechFn | None = None


def register_load_mech(fn: LoadMechFn) -> None:
    global _LOAD_MECH
    _LOAD_MECH = fn


def load_mech(session: Any, **kwargs: Any) -> list[dict[str, Any]]:
    if _LOAD_MECH is None:
        raise RuntimeError(
            "跨域查询注册表「load_mech」尚未装配 —— 请先调用 `app.domain_bindings.register_all()`"
        )
    return _LOAD_MECH(session, **kwargs)


__all__ = ["load_mech", "register_load_mech"]
