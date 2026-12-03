"""付款通知书后端排序行为。"""

from app.mod03_notice.list_page import SORT_ASC, SORT_DESC, SORT_NONE, sort_rows


def test_通知书排序保留金额数值顺序和钉住行():
    rows = [
        {"year_month": "2026-08-01", "doc_no": "b"},
        {"year_month": "2026-07-01", "doc_no": "a"},
        {"year_month": "2026-09-01", "doc_no": "c"},
    ]
    asc = sort_rows(rows, column="year_month", direction=SORT_ASC)
    assert [r["year_month"] for r in asc] == ["2026-07-01", "2026-08-01", "2026-09-01"]
    desc = sort_rows(rows, column="year_month", direction=SORT_DESC)
    assert [r["year_month"] for r in desc] == ["2026-09-01", "2026-08-01", "2026-07-01"]
    back = sort_rows(rows, column="year_month", direction=SORT_NONE)
    assert [r["year_month"] for r in back] == [r["year_month"] for r in rows]   # 回到原序
    # 钉住行（合计 / 空态）恒在最底，不参与排序
    mixed = [
        {"year_month": "2026-09-01", "kind": "data"},
        {"year_month": "合计", "kind": "sum"},
        {"year_month": "2026-07-01", "kind": "data"},
    ]
    out = sort_rows(mixed, column="year_month", direction=SORT_ASC,
                    pinned=lambda r: r["kind"] != "data")
    assert [r["kind"] for r in out] == ["data", "data", "sum"]
    # 数值列按数值排（不是按字符串）：100 应排在 20 之后
    nums = [{"v": "100"}, {"v": "20"}]
    assert [r["v"] for r in sort_rows(nums, column="v", direction=SORT_ASC)] == ["20", "100"]
