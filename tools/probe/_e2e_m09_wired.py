"""`MOD-09` 特殊费用月报表 —— **真机端到端**（连真服务 + 真库）。

覆盖：读那一份 → ② 新增手填项 → ③ 改名 → ④ 改金额（合法）→ ⑤ **非法金额必须拒绝且原值不变**
→ ⑥ **负数允许**（§5.5 最宽松一档）→ ⑦ 删除复原 → ⑧ 直查库核实**无残留**。

⛔ 本页**不写 i8、不抓取**（自动项只读 `inv_detail`），所以跑它**不会顶号**。
⚠️ 仅限独占维护窗口；清理由同库连接按已知 ID 锁行删除。未取得 ID 时失败并报告可能残留，不猜删。

用法：服务在跑（`127.0.0.1:8000`）⇒ `python tools/probe/_e2e_m09_wired.py`
"""

from __future__ import annotations

import sys
from uuid import uuid4
from decimal import Decimal
from pathlib import Path

import httpx

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "backend" / "pyproject.toml").is_file())
sys.path.insert(0, str(ROOT / "backend"))

BASE = "http://127.0.0.1:8000"
fails: list[str] = []


def check(ok: bool, what: str, extra: str = "") -> None:
    print(("  ✅ " if ok else "  ⛔ ") + what + (f" —— {extra}" if extra else ""))
    if not ok:
        fails.append(what)


def _manual_state(row: dict) -> dict[str, str]:
    """手填行的可比较基线字段（忽略随列表位置变化的 index）。"""
    amount = row.get("amount")
    return {"item": str(row.get("item") or ""), "amount": format(Decimal(str(amount)), ".2f") if amount is not None else ""}


def _db_manual_state(row, name) -> dict[str, str]:
    """ORM 手填行转成基线值；Decimal 0.00 不能被当成空值。"""
    return _manual_state({"item": name, "amount": row.amount})


def manual_snapshot(manuals) -> dict[int, dict[str, str]]:
    """按手填记录 id 保存当前作用域基线。"""
    out: dict[int, dict[str, str]] = {}
    for row in manuals or ():
        if row.get("id") is None:
            raise RuntimeError("手填项缺少记录 id，无法安全清理")
        rid = int(row["id"])
        if rid in out:
            raise RuntimeError(f"手填项 id 重复：{rid}")
        out[rid] = _manual_state(row)
    return out


def cleanup_item(*, project: str, item_id: int | None, name: str, ym: str,
                 expected_amount: str | None, baseline_ids: set[int]) -> bool:
    from sqlalchemy import select
    from app.core.db import session_scope
    from app.mod09_fee.models import FeeItem, FeeManualItem
    from app.mod09_fee.repository import project_by_key

    if item_id is None:
        raise RuntimeError("未取得稳定费用项 id，可能有残留，须核对后处理")
    if item_id in baseline_ids:
        raise RuntimeError("拒绝清理基线中已有的费用项")
    with session_scope() as s:
        owner = project_by_key(s, project)
        item = s.get(FeeItem, item_id, with_for_update=True)
        if item is None:
            return False
        months = list(s.scalars(select(FeeManualItem).where(
            FeeManualItem.fee_item_id == item_id).with_for_update()))
        expected = [] if expected_amount is None else [(ym, Decimal(expected_amount))]
        if (owner is None or item.project_id != owner.id or item.deleted
                or not name.startswith('__fee_probe_') or item.name != name
                or [(row.ym, row.amount) for row in months] != expected):
            raise RuntimeError(f"本次费用项 {item_id} 已被其他值改动，停止清理")
        for row in months:
            s.delete(row)
        s.flush()
        s.delete(item)
    return True


def db_manual_snapshot(ym: str, project: str) -> dict[int, dict[str, str]]:
    """直查本次月 / 项目作用域的手填记录，避免把全表为空当作净零。"""
    from sqlalchemy import select

    from app.core.db import session_scope
    from app.mod09_fee.models import FeeItem, FeeManualItem
    from app.mod09_fee.repository import project_by_key

    with session_scope() as s:
        owner = project_by_key(s, project)
        if owner is None:
            raise RuntimeError(f"项目档案不存在：{project}")
        rows = s.execute(select(FeeManualItem, FeeItem.name).join(FeeItem, FeeItem.id == FeeManualItem.fee_item_id).where(
            FeeManualItem.ym == ym, FeeManualItem.project_id == owner.id, FeeItem.deleted.is_(False)))
        return {int(row.id): _db_manual_state(row, name) for row, name in rows}



def verify_db_baseline(ym: str, project: str, baseline: dict[int, dict[str, str]]) -> tuple[bool, str]:
    """返回直查库结果；查库异常必须是失败而不是跳过。"""
    try:
        current = db_manual_snapshot(ym, project)
    except Exception as exc:  # noqa: BLE001
        return False, f"查库失败：{exc.__class__.__name__}: {exc}"
    return current == baseline, f"当前 {current!r} · 基线 {baseline!r}"


def main() -> int:
    from app.mod09_fee.domain import default_ym

    c = httpx.Client(base_url=BASE, timeout=30.0)
    ym = default_ym()
    year, month = ym.split("-")
    column = int(month) - 1

    def read(project=""):
        return c.get("/api/m09/fee/year", params={"year": year, "pj": project}).json()

    def records(report):
        return manual_snapshot(row for row in report["records"] if row["ym"] == ym)

    fee = read()
    pj = fee["project"]
    for key in ("year", "project_display", "rows", "records", "months", "total", "can_edit", "auto_name"):
        check(key in fee, f"年度接口包含 {key}")
    check(len(fee["months"]) == 12 and isinstance(fee["total"], str), "年度接口包含 12 个月及字符串金额")
    check(all("ops" not in row for row in fee["rows"]), "费用读模型没有页面操作列")
    if not pj or not fee["can_edit"]:
        return int(bool(fails))

    baseline = records(fee)
    baseline_ids = {row["item_id"] for row in fee["rows"] if "item_id" in row}
    current = read(pj)
    if current["rows"] != fee["rows"] or records(current) != baseline:
        check(False, "写入前的项目费用仍保持基线")
        return 1

    item_id = None
    name = '__fee_probe_' + uuid4().hex
    expected_name = name
    expected_amount = None

    def post(action, payload):
        return c.post(f"/api/m09/fee/item/{action}", json={"project": pj, **payload}).json()

    def read_item():
        return next(row for row in read(pj)["rows"] if row.get("item_id") == item_id)

    try:
        created = post("create", {"name": name})
        check(created.get("ok") is True, "新增成功", created.get("message", ""))
        if created.get("ok") is not True:
            return 1
        item_id = int(created["row_id"])
        check(item_id not in baseline_ids and read_item()["months"] == [None] * 12,
              "新增的是独立费用项，未录月份留空")

        renamed = name + "_renamed"
        reply = post("rename", {"item_id": item_id, "value": renamed})
        check(reply.get("ok") is True, "改名成功")
        if reply.get("ok") is True:
            expected_name = renamed
        check(read_item()["item"] == renamed, "回读项名为本次改名值")

        for value, stored in (("12345.67", "12345.67"), ("abc", "12345.67"), ("-88.5", "-88.50")):
            reply = post("amount", {"item_id": item_id, "ym": ym, "value": value})
            check(reply.get("ok") is (value != "abc"), f"提交金额 {value} 的回执", reply.get("message", ""))
            if reply.get("ok") is True:
                expected_amount = stored
            check(read_item()["months"][column] == stored, f"提交 {value} 后金额为 {stored}")
    finally:
        try:
            check(cleanup_item(project=pj, item_id=item_id, name=expected_name, ym=ym,
                               expected_amount=expected_amount, baseline_ids=baseline_ids),
                  "本次费用项和月值已清理")
        except Exception as exc:  # noqa: BLE001
            check(False, "本次费用项和月值已清理", str(exc))

    check(records(read(pj)) == baseline, "手填项回到保存的基线")
    db_ok, detail = verify_db_baseline(ym, pj, baseline)
    check(db_ok, "直查库成功且本次作用域无残留", detail)
    print(f"\n结论：{len(fails)} 条未通过")
    return int(bool(fails))


if __name__ == "__main__":
    sys.exit(main())
