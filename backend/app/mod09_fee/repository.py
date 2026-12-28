"""`MOD-09` 特殊费用月报表 · 仓储层（只做取数 / 落库，不写判定）。

⚠️ **判定一律调 `domain` 出口**（金额判据 / 取数 / 合计）。
⚠️ 自动项的取数**只读** `inv_detail`（库存单据明细，i8 源）—— 本模块**不写**那张表（§9.3 源数据只读）。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.mod01_projects.models import Project  # typing
from app.mod01_projects import service as PS
from app.mod08_inv import service as inventory
from app.mod09_fee.models import FeeItem, FeeManualItem


def year_facts(s: Session, *, year: str, project_id: int | None, warehouse: str) -> tuple[list[dict], list[dict]]:
    """截至所选年末的原始事实；不改明细，不借用提取历史余额。"""
    end = f"{year}-12"
    items = [] if project_id is None else [
        {"id": r.id, "fee_item_id": r.fee_item_id, "key": f"fee:{r.fee_item_id}", "ym": r.ym, "name": name, "amount": r.amount}
        for r, name in s.execute(select(FeeManualItem, FeeItem.name).join(FeeItem, FeeItem.id == FeeManualItem.fee_item_id).where(
            FeeManualItem.project_id == project_id, FeeManualItem.ym <= end, FeeItem.deleted.is_(False)
        ).order_by(FeeManualItem.id))
    ]
    aliases = PS.warehouse_alias_map(s)
    inv = [{"ym": r.ym, "warehouse": aliases.get(r.warehouse_name, r.warehouse_name), "direction": r.direction,
            "cbs": r.cbs_name, "amount": r.amount}
           for r in inventory.load_original_details(s, warehouse=warehouse, through_ym=end)]
    return items, inv


def project_by_key(s: Session, warehouse_name: str) -> Project | None:
    """候选键（**仓库名**）→ 档案行（§2.7.4：比较用键、写库按 id）。"""
    key = str(warehouse_name or "").strip()
    if not key:
        return None
    return PS.warehouse_index(s).get(key)
