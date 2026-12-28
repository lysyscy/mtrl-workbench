"""TAIL-469：月报「按月装载」与提取「屏幕读模型」的等值回归（离线，不连库）。

三条判据，各自只钉一件实际风险：
① 月报改走 `repository.load_month_rows` 后，**表体与合计仍与「全量装载」逐值一致**
   （`domain.warehouse_rows` 的二次月筛没被绕过）；
② 提取屏幕读模型保留年度金额、空格和历史结余的区别；
③ `extract_amounts` 的调用内记忆化**只省重复判定**，取数与合计与独立复算一致。
"""
from __future__ import annotations

import pytest
pytestmark = pytest.mark.db

from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from app.mod07_setl import api as setl_api
from app.mod07_setl import domain as D
from app.mod07_setl import extract as X
from app.mod07_setl import repository as R
from app.mod07_setl import service as setl
from tests.m07_helpers import (EXTRACT_EXPECT, FakeSession, dataset, extract_dataset,
                               indep_amount_total, indep_extract_total, indep_warehouses)


class _Recorder(FakeSession):
    """记下 `execute` 收到的语句（桩不执行 WHERE ⇒ 只用来钉「按月装载」这件事写在语句里）。"""

    def __init__(self, by_model: dict | None = None) -> None:
        super().__init__(by_model)
        self.statements: list[str] = []

    def execute(self, stmt):  # noqa: ANN001
        self.statements.append(str(stmt))
        return super().execute(stmt)


def _fake(data: dict) -> Any:
    return FakeSession(data)


# ------------------------------------------------------------ ① 月报：按月装载 ≡ 全量装载


def test_月报按月装载的表体与合计与全量装载逐值一致():
    """`load_month_rows` 少装载别的月份；**条目、行数与四列金额必须与全量装载逐值相同**
    （桩忽略 WHERE，正好证明 `warehouse_rows`/`rows_of` 的二次月筛仍在）。"""
    for ym in ("2026-08", "2026-07", "2026-06", "2026-05"):
        st = setl.parse_state({"period": ym})
        full = D.warehouse_rows(R.load_rows(_fake(dataset())), ym)
        got = setl.build_page_data(_fake(dataset()), st)["rows"]
        assert [r["warehouse"] for r in got] == [r["warehouse"] for r in full], ym
        for a, b in zip(got, full, strict=True):
            assert {k: a[k] for k in ("rows", *D.AMOUNT_KEYS)} == {k: b[k] for k in ("rows", *D.AMOUNT_KEYS)}, ym

    data = setl.build_page_data(_fake(dataset()), setl.parse_state({"period": "2026-08"}))
    assert [r["warehouse"] for r in data["rows"]] == indep_warehouses("2026-08")
    for key in D.AMOUNT_KEYS:
        assert data["summary"][key] == indep_amount_total("2026-08", key)


def test_月报装载语句按月过滤而不是全表():
    """语句本身要带核算月的等值条件（索引 `setl_detail.ym`）；否则「按月装载」名不副实。"""
    session: Any = _Recorder(dataset())
    setl.build_page_data(session, setl.parse_state({"period": "2026-08"}))
    setl_sqls = [sql for sql in session.statements if "FROM setl_detail" in sql]
    assert setl_sqls, f"月报一次 setl_detail SQL 都没发：{session.statements}"
    assert all("setl_detail.ym = " in sql and "WHERE" in sql for sql in setl_sqls), setl_sqls


# ------------------------------------------------------------ ② 提取：屏幕读模型 vs 完整出口


@contextmanager
def _scope(session):
    yield session


def test_提取屏幕保留年度金额与历史结余(monkeypatch):
    monkeypatch.setattr(setl_api, "session_scope", lambda: _scope(FakeSession(extract_dataset(with_balances=True))))
    screen = setl_api.api_extract_screen(year="2026", status="全部")

    assert set(screen) == {"annual", "balances"}
    assert screen["balances"]["焊材"]["甲仓"] == "1200.00"
    assert screen["balances"]["焊材"]["乙仓"] == "0.00"
    assert "丙仓" not in screen["balances"]["焊材"]
    for kind, grid in screen["annual"].items():
        assert grid["months"] == [f"2026-{m:02d}" for m in range(1, 13)]
        for row in grid["rows"]:
            warehouse = row["warehouse"]
            expected = EXTRACT_EXPECT.get(kind, {}).get(warehouse, {})
            assert row["cells"] == [expected.get(month, "0.00") for month in grid["months"]]
            balance = Decimal(screen["balances"][kind].get(warehouse, "0.00"))
            assert Decimal(row["total"]) == indep_extract_total(kind, warehouse) + balance


def test_提取页年度网格与导出年度网格仍逐值一致且清单结余为手工录入值(monkeypatch):
    """`build_extract_data` 与 `build_extract_export` 各自算 annual（一个走复用参数、一个显式传 balances）
    ⇒ 两份必须逐值相同；「结余」只出现已录入的键（0 是合法值、未录入不出现）。"""
    page = setl.build_extract_data(_fake(extract_dataset(with_balances=True)),
                                   setl.parse_extract_state({"status": "全部", "ext_period": "2026"}))
    exported = setl.build_extract_export(_fake(extract_dataset(with_balances=True)),
                                         {"status": "全部", "period": "2026"})
    assert page["annual"] == exported["annual_grids"]
    balances = page["annual"]["焊材"]["rows"]
    by_wh = {r["warehouse"]: r["balance"] for r in balances}
    assert by_wh["甲仓"] == Decimal("1200.00") and by_wh["乙仓"] == Decimal("0.00")
    assert "丙仓" not in by_wh


# ------------------------------------------------------------ ③ 提取规则记忆化：只省重复判定


def test_提取规则记忆化与独立复算一致_近名不命中仍不命中():
    details = [d for wh, ym, name, amount, prop in
               [("甲仓", "2026-08", "焊条J422", "1000.00", "主材"),
                ("甲仓", "2026-08", "焊条J422", "1.00", "主材"),
                ("甲仓", "2026-08", "氧气瓶", "555.00", "辅材"),
                ("乙仓", "2026-08", "氧气", "100.00", "辅材")]
               for d in [{"warehouse": wh, "ym": ym, "resource_name": name, "in": Decimal(amount)}]]
    got = X.extract_amounts(details)
    # 同名两行 ⇒ 记忆化只记一次判定，但金额仍逐行累加
    assert got["焊材"]["甲仓"]["2026-08"] == Decimal("1001.00")
    # 白名单精确匹配：「氧气瓶」不是「氧气」（近名不命中没被记忆化改掉 ⇒ 甲仓连桶都不建）
    assert "甲仓" not in got["气体"]
    assert got["气体"]["乙仓"]["2026-08"] == Decimal("100.00")
    # 换规则立刻生效（不跨调用缓存）
    assert X.extract_amounts(details, X.extract_rules(gas=("氧气瓶",)))["气体"]["甲仓"]["2026-08"] == Decimal("555.00")
