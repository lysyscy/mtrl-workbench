"""费用年度查询与费用项维护接口。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from app.core.query import flatten_query
from app.core.db import session_scope
from app.mod09_fee import service as SV

router = APIRouter(tags=["mod09"])


def _s(x) -> object:
    """金额 → **字符串**（`numeric(18,2)` 精度保护）；`None` / 空 ⇒ `None`（不可得 ≠ 0）。"""
    return None if x is None or x == "" else str(x)


@router.get("/api/m09/fee/year")
def api_fee_year(request: Request) -> dict:
    from fastapi import HTTPException
    p = flatten_query(request.query_params)
    with session_scope() as s:
        try:
            data = SV.build_year_data(s, year=str(p.get("year") or ""), project=str(p.get("pj") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    def amounts(row):
        return {**row, "prior": _s(row["prior"]), "months": [_s(v) for v in row["months"]], "total": _s(row["total"])}
    return {**amounts(data), "rows": [amounts(row) for row in data["rows"]],
            "records": [{**row, "amount": _s(row["amount"])} for row in data["records"]]}


def _flash(f: dict) -> dict:
    """`service` 的回执 → JSON：`kind` 原样带上，另给壳一个好判的 `ok`。"""
    return {"ok": f.get("kind") == "ok", "kind": f.get("kind") or "err", "message": f.get("message") or "", **({"row_id": f["row_id"]} if "row_id" in f else {})}


def _write(action):
    try:
        with session_scope() as s:
            return _flash(action(s))
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, 'diag', None), 'constraint_name', '')
        if constraint not in {'uq_fee_item_project_name_active', 'uq_fee_item_month'}:
            raise
        return _flash({'kind': 'err', 'message': '该费用项或月份已被其他操作保存，请重读核对'})


class ItemRequest(BaseModel):
    project: str = ""
    item_id: int = 0
    name: str = ""
    value: str = ""
    ym: str = ""


@router.post("/api/m09/fee/item/create")
def api_item_create(req: ItemRequest) -> dict:
    return _write(lambda s: SV.create_item(s, project_key=req.project, name=req.name))


@router.post("/api/m09/fee/item/{action}")
def api_item_action(action: str, req: ItemRequest) -> dict:
    return _write(lambda s: SV.item_action(s, project_key=req.project, item_id=req.item_id, action=action, value=req.value, ym=req.ym))


__all__ = ["router"]
