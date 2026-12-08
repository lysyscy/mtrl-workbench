"""总欠款表导出。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
from app import export_registry as EXP   # ⭐ 包间只按名取（表见 `app/export_bindings.py`）

#: 表头（**列序由用户指定**：A 序号 · B 项目 · C 集采 · D 辅材 · E 机械）。
COLUMNS: tuple[str, ...] = ("序号", "项目", "集采", "辅材", "机械")

MECHANICAL_BASIS = "机械结算自 2025-12 起取付款通知书，2025-11 及以前沿用过程资料和历史调整。"
FOOTNOTE = f"{MECHANICAL_BASIS} 集采只计纳入台账的合同。金额单位为元，按当前数据汇总。"

FILE_PREFIX = "总欠款"


def file_name(today: date | None = None) -> str:
    """`总欠款_YYYYMMDD.xlsx`（⚠️ 不写"截至某月"—— 它是**实时**口径，不是某月账）。"""
    d = today or date.today()
    return f"{FILE_PREFIX}_{d.strftime('%Y%m%d')}.xlsx"


def build_xlsx(items: list[dict], out_dir: Path, *, today: date | None = None) -> str:
    """写出一张总欠款表 ⇒ 返回**绝对路径**。

    `items` = `[{"index": 1, "project": "…展示名…", "jc": Decimal, "material": Decimal,
    "mech": Decimal}, …]`（⚠️ 顺序即行序 · ⛔ 本函数不排序、不筛选、不算钱）。

    ⚠️ 金额**写成数值**（不是字符串）—— 这一列用户多半要自己再求和；
      字符串会让 Excel 的 `Σ` 静默变 0（本项目在别处踩过"文本数字"的坑）。
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "总欠款"
    ws.append(list(COLUMNS))
    for cell in ws[1]:
        cell.font = openpyxl.styles.Font(bold=True)

    total_jc = total_mat = total_mech = Decimal("0")
    for it in items:
        jc = Decimal(str(it.get("jc") or 0))
        mat = Decimal(str(it.get("material") or 0))
        mech = Decimal(str(it.get("mech") or 0))
        total_jc, total_mat, total_mech = total_jc + jc, total_mat + mat, total_mech + mech
        ws.append([int(it.get("index") or 0), str(it.get("project") or ""),
                   float(jc), float(mat), float(mech)])

    # ⭐ 合计行：**只对三列金额求和**（⛔ A/B 留空 —— 别写"合计"到项目列里）
    ws.append(["", "合计", float(total_jc), float(total_mat), float(total_mech)])
    for cell in ws[ws.max_row]:
        cell.font = openpyxl.styles.Font(bold=True)

    ws.append([])
    ws.append([FOOTNOTE])

    for col, width in zip("ABCDE", (6, 46, 16, 16, 16), strict=False):
        ws.column_dimensions[col].width = width

    save_workbook = EXP.get("save").save_workbook
    out = save_workbook(wb, Path(out_dir) / file_name(today))
    return str(out)


__all__ = ["COLUMNS", "FOOTNOTE", "FILE_PREFIX", "file_name", "build_xlsx"]
