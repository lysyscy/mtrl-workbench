"""`MOD-08` 页面与领域测试的公共数据和会话桩。

`FakeSession` 让 `service.build_page_data` / `repository` 的真实代码跑到，只是数据来自内存
库存列投影交给隔离测试 PostgreSQL 对夹具求值，以覆盖真实筛选、别名和定点数聚合。
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

from app.mod08_inv.models import InvAdjustment, InvDetail


class _Result:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def scalars(self) -> "_Result":
        return self

    def all(self) -> list:
        return list(self._rows)

    def __iter__(self):
        return iter(list(self._rows))

    def __len__(self) -> int:
        return len(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        """聚合出口（`select(func.max(...))` 之类）。

        ⚠️ 桩里**没有真聚合能力** ⇒ 一律 `None`（不假装能算）——
           调用方那类 `int(x or 0) + 1` 的写法会自然取到 **1**，正是「空表从头开始」的语义。
        """
        return None


def _inventory_projection(stmt, rows):
    """同名 CTE 遮住库存表，只查询传入的夹具行。"""
    import json

    from sqlalchemy import text
    from app.core.db import session_scope

    table = InvDetail.__table__
    data = [{c.name: getattr(row, c.name) for c in table.columns} for row in rows]
    fixture = text("SELECT * FROM json_populate_recordset(NULL::inv_detail, CAST(:rows AS json))").bindparams(
        rows=json.dumps(data, default=str)).columns(*table.columns).cte(table.name)
    with session_scope() as session:
        return session.execute(stmt.add_cte(fixture)).freeze()()


class FakeSession:
    """按**模型类型**分发的最小会话桩（只实现 `service` / `repository` 用到的那点 API）。"""

    def __init__(self, by_model: dict | None = None) -> None:
        self.by_model: dict = {k: list(v) for k, v in (by_model or {}).items()}

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name='memory'))

    def execute(self, stmt):  # noqa: ANN001
        entity = stmt.column_descriptions[0]["entity"]
        rows = self.by_model.get(entity, [])
        if entity is InvAdjustment:
            for condition in stmt._where_criteria:
                rows = [r for r in rows if getattr(r, condition.left.key) == condition.right.value]
        if entity is InvDetail and stmt.column_descriptions[0]["expr"] is not InvDetail:
            return _inventory_projection(stmt, rows)
        return _Result(rows)

    def get(self, model, ident, **kwargs):  # noqa: ANN001
        for row in self.by_model.get(model, []):
            if getattr(row, "id", None) == ident:
                return row
        return None

    def add(self, obj) -> None:
        from app.mod02_i8.models import RunRecord
        rows = self.by_model.setdefault(type(obj), [])
        if isinstance(obj, RunRecord) and obj.id is None:
            obj.id = max((row.id or 0 for row in rows), default=0) + 1
        rows.append(obj)

    def delete(self, obj) -> None:
        rows = self.by_model.get(type(obj), [])
        if obj in rows:
            rows.remove(obj)

    def flush(self) -> None:
        pass

    @contextmanager
    def begin_nested(self):
        before = deepcopy(self.by_model)
        try:
            yield self
        except Exception:
            self.by_model = before
            raise


def make_detail(
    row_id: int,
    *,
    ym: str = "2026-08",
    warehouse: str = "甲仓",
    doc_no: str = "KCDJ-001",
    seq: str = "1",
    direction: str = "入库",
    material: str = "焊条",
    spec: str = "J422",
    unit: str = "kg",
    qty: str = "10.00",
    price_excl: str = "10.00",
    price_incl: str = "11.30",
    amount: str = "100.00",
    tax_total: str = "113.00",
    biz_type: str = "采购入库",
    vendor: str = "某供应商",
    doc_date: str = "2026-08-05",
    audit_date: str = "2026-08-06",
    wbs_name: str = "W1",
    cbs_name: str = "C1",
) -> InvDetail:
    return InvDetail(
        id=row_id, ym=ym, warehouse_name=warehouse, bill_name_full=f"{warehouse}项目",
        doc_no=doc_no, seq=seq, direction=direction, material_name=material, spec=spec,
        unit=unit, qty=Decimal(qty), price_excl=Decimal(price_excl),
        price_incl=Decimal(price_incl), amount=Decimal(amount), tax_total=Decimal(tax_total),
        biz_type=biz_type, vendor=vendor, doc_date=doc_date, audit_date=audit_date,
        wbs_name=wbs_name, cbs_name=cbs_name, raw={},
    )


def make_adj(row_id: int, amount: str, *, before: str = "100.00", remark: str = "对账差异",
             operator: str = "科室用户", at: datetime | None = None) -> InvAdjustment:
    return InvAdjustment(
        id=row_id * 100, row_id=row_id, before_amount=Decimal(before), amount=Decimal(amount),
        remark=remark, operator=operator, changed_at=at or datetime(2026, 9, 16, 10, 30),
    )


def dataset() -> dict:
    """一份小样本：2 个仓库 / 2 个方向 / 2 个核算月 / 1 行被调整过。"""
    return {
        InvDetail: [
            make_detail(1, ym="2026-08", warehouse="甲仓", direction="入库",
                        doc_no="K1", amount="100.00", tax_total="113.00", qty="10.00"),
            make_detail(2, ym="2026-08", warehouse="甲仓", direction="出库",
                        doc_no="K2", amount="40.00", tax_total="40.00", qty="4.00"),
            make_detail(3, ym="2026-08", warehouse="乙仓", direction="入库",
                        doc_no="K3", amount="200.00", tax_total="226.00", qty="20.00"),
            make_detail(4, ym="2026-07", warehouse="甲仓", direction="入库",
                        doc_no="K4", amount="500.00", tax_total="565.00", qty="50.00"),
        ],
        InvAdjustment: [make_adj(2, "30.00", before="40.00", remark="金额录错")],
    }


__all__ = ["FakeSession", "make_detail", "make_adj", "dataset"]
