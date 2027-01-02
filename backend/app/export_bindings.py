"""导出件**绑定表**（装配层）—— 「名字 → 导出件」的**唯一一处**（`TAIL-195` 批 2b）。

⚠️ 为什么单独立一件（而不是并进 `export_registry.py`）：这张表**必须 import 导出层**，
   而注册表是**叶子**（见 `export_registry.py` 的模块头）⇒ 两者**不能同件**，否则叶子变成环的一环。

⚠️ **谁调 `register_all()`**：① 生产 = `app/main.py`（与 `models_registry` 同款：装配层的活）
   ② 测试 = `backend/tests/conftest.py`（许多测试**直调**导出件、不经过 `app.main`）。
   ⛔ **表只有这一份** —— 别在别处再写一张（那就是"同一件事两个口"，本仓最贵的病）。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app import export_registry as REG


def _load_equipment_distribution() -> Any:
    from app.report_export import equipment_export

    return equipment_export.equipment_distribution_xlsx


def _load_equipment_rental() -> Any:
    from app.report_export import equipment_export

    return equipment_export.equipment_rental_xlsx


def _load_equipment_inventory() -> Any:
    from app.report_export import equipment_export

    return equipment_export.equipment_inventory_xlsx


def _load_pj() -> Any:
    from app.report_export import pj_export

    return pj_export


def _load_nt() -> Any:
    from app.report_export import nt_export

    return nt_export


def _load_fl() -> Any:
    from app.report_export import fl_export

    return fl_export


def _load_jc_print() -> Any:
    from app.report_export import jc_print_export

    return jc_print_export


def _load_mechanical() -> Any:
    from app.report_export import mechanical_export

    return mechanical_export


def _load_oilcard() -> Any:
    from app.report_export import oilcard_export

    return oilcard_export


def _load_jc() -> Any:
    from app.report_export import jc_export

    return jc_export


def _load_service() -> Any:
    from app.report_export import service

    return service


def _load_save() -> Any:
    from app.report_export import save

    return save


#: 名字 → 延迟加载器（⭐ **唯一一处**；业务包只认这些名字：
#:   `EXP.get("pj")` / `EXP.get("nt")` / `EXP.get("fl")` /
#:   `EXP.get("jc")` / `EXP.get("service")` / `EXP.get("save")`）
BINDINGS: dict[str, Callable[[], Any]] = {
    "equipment_distribution_xlsx": _load_equipment_distribution,
    "equipment_rental_xlsx": _load_equipment_rental,
    "equipment_inventory_xlsx": _load_equipment_inventory,
    "pj": _load_pj,             # 项目档案导出（`mod01`）
    "nt": _load_nt,             # 付款通知书导出（`mod03`）
    "fl": _load_fl,             # 付款流水导出（`mod05`）
    "jc_print": _load_jc_print,
    "mechanical": _load_mechanical,
    "oilcard": _load_oilcard,
    "jc": _load_jc,             # 集采台账导出（`mod11`）
    "service": _load_service,
    "save": _load_save,         # `save_workbook`（`mod05` 的「总欠款表」用它落盘）
}


def register_all() -> None:
    """把 `BINDINGS` 延迟注册进注册表（**幂等** —— 重复调用无害）。"""
    for name, loader in BINDINGS.items():
        REG.register_lazy(name, loader)


__all__ = ["BINDINGS", "register_all"]
