"""MOD-06 过程资料读取、导出及机械手录；明细 JSON 由 workbench_api 持有。"""

from __future__ import annotations

from decimal import Decimal, DecimalException
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic_core import to_json
from pydantic import BaseModel

from app.core.db import session_scope
from app.core.report_response import report_response
from app.core.schema_types import make_response_encoder
from app.core.errors import MustReportError
from app.core.identity import current_operator
from app.mod06_proc import domain as D
from app.mod06_proc import mech_ui, repository as repo
from app.mod06_proc.schemas import (
    MechScreenResponse,
    ProcMaterialSaveResponse,
    ProcMechCellSaveResponse,
)
# ⚠️ 2026-09-18（`§19` 批 2）：`app.mod06_proc.view`（`render_proc_page`/`render_export_preview`）
#    的导入已随"过程资料页半边"删除 —— ⛔ 别再加回来（那两个渲染件已整体删除）。
from app.core.query import flatten_query

from app.mod06_proc.workbench_api import router as mechanical_router

router = APIRouter(tags=["mod06"])

router.include_router(mechanical_router)

MESSAGE_KINDS = ("ok", "wn", "err")
_MECH_SCREEN_ENCODE = make_response_encoder(MechScreenResponse)


# 导出入口沿用旧的假值折叠规则；筛选状态的 query_one 保留 0，两者不混用。
def _one(params: dict, name: str, default: str = "") -> str:
    value = params.get(name, default)
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return str(value or "").strip()


@router.get("/api/m06/export")
def api_proc_export(request: Request):
    """导出**过程资料成品**（`TAIL-04` 路径① 片 4a）—— **每个项目一本工作簿**；
    选 ≥2 个项目 ⇒ 打成一个 zip。

    ⚠️ 失败（**一个项目都没选** · 项目**没有数据** · 项目**不在档案里**（取不到展示名）·
      模板缺失/损坏 · **显示区对账不过**）⇒ **JSON 200 ＋ `ok:false` ＋ 中文原因**，
      壳侧据 `content-type` 分流（同另四条导出）。⛔ 不回 4xx：那样用户只看到 `HTTP 400`。
    ⚠️ 取数**跟随当前所显示的那张表**（`tab`，001-04）—— 壳侧原样带过来，⛔ 不在前端另算：
      表① 原始 / 表② 调整后 / **差异表 = 逐格差额**（用户 2026-09-18 裁：三张**同形态**、只有数据不同）。
    """
    from urllib.parse import quote

    from fastapi.responses import FileResponse, JSONResponse

    from app import export_registry as EXP
    EX = EXP.get("service")

    params = flatten_query(request.query_params)
    keys = [k.strip() for k in str(_one(params, "projects") or "").split(",") if k.strip()]
    try:
        with session_scope() as s:
            path = EX.export_proc(s, keys, D.tab_of(_one(params, "tab")), _one(params, "ym"))
    except MustReportError as exc:
        return JSONResponse(status_code=200, content={"ok": False, "message": str(exc)})
    media = ("application/zip" if path.suffix == ".zip"
             else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return FileResponse(path, media_type=media, filename=path.name,
                        headers={"X-Export-Filename": quote(path.name)})


def _matrix_json(value) -> bytes:
    """矩阵协议以 JSON 数字表示金额，直接写 Decimal 的十进制数字。"""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("矩阵金额必须为有限值")
        number = format(value, "f")
        if "." in number:
            number = number.rstrip("0")
            if number.endswith("."):
                number += "0"
        elif not value:
            number = "0"
        return number.encode("ascii")
    if isinstance(value, dict):
        return b"{" + b",".join(to_json(str(k)) + b":" + _matrix_json(v) for k, v in value.items()) + b"}"
    if isinstance(value, (list, tuple)):
        return b"[" + b",".join(_matrix_json(item) for item in value) + b"]"
    return to_json(value)


@router.get("/api/m06/matrix")
def api_proc_matrix(request: Request, warehouse: str | None = None):
    """过程资料所有项目、核算月与汇总的唯一读取出口。"""
    from app.mod06_proc.service import build_matrices
    from app.core.errors import human_reason

    try:
        with session_scope() as s:
            def build():
                matrices = build_matrices(s, warehouses=[warehouse]) if warehouse else build_matrices(s)
                return {"ok": True, **matrices}
            return report_response(request, s, build, scope=warehouse, encode=_matrix_json)
    except Exception as exc:
        return {"ok": False, "message": human_reason("读取过程资料失败", exc)}


@router.get(
    "/api/m06/mech-screen",
    name="api_mech_screen",
    response_model=None,
    responses={200: {"model": MechScreenResponse}},
)
def mech_screen_response(request: Request) -> Response:
    with session_scope() as session:
        return report_response(
            request,
            session,
            lambda: _mech_screen(session),
            encode=_MECH_SCREEN_ENCODE,
        )


def api_mech_screen() -> dict:
    with session_scope() as s:
        return _mech_screen(s)


def _mech_screen(s) -> dict:
    """屏幕保完整金额、月份与来源敏感签名，仅投影来源模式。"""
    from app.mod06_proc import workbench
    from app.mod08_inv import service as inventory

    months = inventory.process_months(s)
    months.update((row['warehouse'], row['ym']) for row in repo.load_history(s))
    cutoffs = repo.load_cutoffs(s)
    details = workbench.detail_signatures(s)
    months.update((wh, ym) for wh, periods in details.items() for ym in periods)
    rows = repo.load_mech_screen(s, months=months)

    return _mech_payload(rows, cutoffs, details)


def _mech_payload(rows: list[dict], cutoffs: dict, details: dict) -> dict:
    out, sections, sources, signatures, effective_values, company_sources, manual_months = {}, {}, {}, {}, {}, {}, {}
    for row in rows:
        wh, ym = row['warehouse'], row['ym']
        if not wh or not ym:
            continue
        out.setdefault(wh, {})[ym] = [None if column == 'mech_0' and row[column] is None
                                     else float(row[column] or 0) for column in D.MECH_KEYS]
        sections.setdefault(wh, {})[ym] = D.section_of(ym, cutoffs.get(wh))
        sources.setdefault(wh, {})[ym] = row['sources']
        signatures.setdefault(wh, {})[ym] = row['effective_signature']
        effective_values.setdefault(wh, {})[ym] = {column: row[column] for column in D.MECH_KEYS}
        company_sources.setdefault(wh, {})[ym] = row['mech_0_source']
        if row['has_manual_row']:
            manual_months.setdefault(wh, []).append(ym)
    return {"mech": out, "count": sum(map(len, manual_months.values())), "columns": list(D.MECH_COLUMNS),
            "sections": sections, "sources": sources, "effective_signatures": signatures, "detail_signatures": details,
            "effective_values": effective_values, "mech_0_source": company_sources, "manual_months": manual_months}


class MechSaveRequest(BaseModel):
    """按仓库和核算月手录 mech_1 至 mech_5。"""

    warehouse: str = ""
    ym: str = ""
    values: dict[str, Any] = {}
    confirmed: bool = False
    effective_signature: str = ''
    detail_signature: str = ''


class MaterialSaveRequest(BaseModel):
    warehouse: str
    ym: str
    column: str
    value: Any
    expected: Any


@router.post(
    '/api/m06/material',
    response_model=dict,
    responses={200: {"model": ProcMaterialSaveResponse}},
)
def api_material_save(req: MaterialSaveRequest) -> dict:
    from app.core.money import MoneyError, to_money
    warehouse = req.warehouse.strip()
    ym = D.normalize_ym(req.ym)
    if not warehouse or not ym or ym > '2025-11' or req.column not in D.MATERIAL_KEYS:
        raise MustReportError('只能保存 2025-11 及之前的历史材料金额，请核对项目、月份和列。')
    try:
        amount = None if req.value is None or isinstance(req.value, str) and not req.value.strip() else to_money(req.value)
        expected = None if req.expected is None else to_money(req.expected)
        if amount is not None and abs(amount) >= Decimal('10000000000000000'):
            raise MoneyError('金额超出可保存范围')
    except (ValueError, DecimalException) as exc:
        raise MustReportError('金额无效或超出可保存范围，请核对后重试。') from exc
    with session_scope() as s:
        repo.save_material(s, warehouse=warehouse, ym=ym, column=req.column, amount=amount, expected=expected)
    return {'ok': True, 'warehouse': warehouse, 'ym': ym, 'column': req.column}


@router.post(
    '/api/m06/mech-cell',
    response_model=dict,
    responses={200: {"model": ProcMechCellSaveResponse}},
)
def api_mech_cell_save(req: MechSaveRequest) -> dict:
    return _save_mech(req)


def _save_mech(req: MechSaveRequest) -> dict:
    """保存实际提交的机械列；任意月份可改，校验失败不写入。"""
    from app.mod06_proc.company_rental import reject_company_rental_write

    reject_company_rental_write(req.values)
    warehouse = str(req.warehouse or "").strip()
    if not warehouse:
        raise MustReportError("没有选中项目 —— 项目键 = 仓库名。")
    ym = D.normalize_ym(req.ym)
    if not ym:
        raise MustReportError(f"核算月认不出：{req.ym or '（空）'} —— 请写 2026-08 这种形态。")
    try:
        values = {k: v for k, v in mech_ui.parse_mech_values(req.values).items()
                  if k in req.values}
    except ValueError as exc:
        raise MustReportError(f"未保存：{exc}") from exc

    with session_scope() as s:
        parsed = {k: None if v is None else Decimal(v) for k, v in values.items()}
        from app.mod06_proc import workbench
        workbench.save_process_mech(s, ym=ym, warehouse=warehouse, values=parsed,
            confirmed=req.confirmed, effective_signature=req.effective_signature,
            detail_signature=req.detail_signature, operator=current_operator())
    return {
        "ok": True, "ym": ym, "warehouse": warehouse,
        "columns": list(D.MECH_COLUMNS),
        "message": f"已保存 {ym} 的机械费",
    }


__all__ = ["router"]
