"""一项目多仓库合账（project_warehouse_alias）行为与零容差对账测试。"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import openpyxl
import pytest
from sqlalchemy import select

from app.core import audit
from app.core.db import session_scope
from app.core.errors import MustReportError
from app.mod01_projects import deletion as P1D
from app.mod01_projects import pending as PE
from app.mod01_projects import recovery as P1R
from app.mod01_projects import repository as P1RPO
from app.mod01_projects.models import (
    Project,
    ProjectFieldLog,
    ProjectWarehouseAlias,
    STATUS_ARCHIVED,
    TYPE_NORMAL,
    TYPE_SHELL,
)
from app.mod02_i8.models import RunRecord
from app.mod06_proc import service as P6S
from app.mod07_setl import inventory_extract as P7I
from app.mod07_setl import repository as P7R
from app.mod07_setl import service as P7S
from app.mod07_setl.models import SetlDetail
from app.mod08_inv import repository as P8R
from app.mod08_inv import router as P8API
from app.mod08_inv.models import InvDetail
from app.mod09_fee import domain as P9D
from app.mod09_fee import service as P9S
from app.report_export import service as EX
from tests.m09_helpers import M09Session


def _make_project(pid, full, wh, *, ptype=TYPE_NORMAL, status="active"):
    return Project(
        id=pid,
        project_type=ptype,
        name_full=full,
        warehouse_name=wh,
        disp=wh or "",
        status=status,
    )


def test_pending_exposes_warehouse_mismatch_and_drops_after_alias_bind():
    """顶部待人工清单应暴露 warehouse_mismatch，绑定附属仓库后自动消除且 unknown_warehouses 认账。"""
    full = "灵宝市新凌铅业改造项目(TBLX2025040003)"
    proj = _make_project(12, full, "灵宝二期")
    rec = RunRecord(
        id=10,
        run_type="fetch",
        target="inv 2026-12（1 个项目）",
        status="success",
        detail=PE.record_detail([
            {
                "kind": P1R.KIND_WAREHOUSE_MISMATCH,
                "warehouse_name": "灵宝粗铜",
                "owner_full_name": full,
                "reason": "仓库不匹配",
            }
        ]),
        started_at=datetime(2026, 12, 27, 10, 0, 0),
    )
    s: Any = M09Session({Project: [proj], RunRecord: [rec], ProjectWarehouseAlias: []})

    assert P1R.unknown_warehouses(s, [{"warehouse_name": "灵宝粗铜"}]) == ["灵宝粗铜"]
    items = PE.live_items(s)
    assert len(items) == 1
    assert items[0]["kind"] == P1R.KIND_WAREHOUSE_MISMATCH
    assert items[0]["warehouse_name"] == "灵宝粗铜"
    assert [c["id"] for c in items[0]["candidates"]] == [12]

    P1RPO.bind_warehouse_alias(s, proj, "灵宝粗铜", note="二阶段新开仓库", changed_by="tester")
    assert P1R.unknown_warehouses(s, [{"warehouse_name": "灵宝粗铜"}]) == []
    assert PE.live_items(s) == []
    logs = s.by_model.get(ProjectFieldLog, [])
    assert len(logs) == 1
    assert logs[0].field == "warehouse_alias"
    assert logs[0].old_value == ""
    assert logs[0].new_value == "灵宝粗铜"
    assert "二阶段新开仓库" in logs[0].note


def test_alias_validation_rejects_shell_placeholder_and_conflicts():
    """绑定/建档/扶正的唯一性与合法性校验。"""
    p_main = _make_project(1, "甲项目", "甲仓")
    p_other = _make_project(2, "乙项目", "乙仓", status=STATUS_ARCHIVED)
    p_shell = _make_project(3, "小微壳项目", None, ptype=TYPE_SHELL)
    p_ph = _make_project(4, "丙项目", "未建仓-01")
    s: Any = M09Session({Project: [p_main, p_other, p_shell, p_ph], ProjectWarehouseAlias: []})

    with pytest.raises(MustReportError, match="小微壳"):
        P1RPO.bind_warehouse_alias(s, p_shell, "某附属仓")
    with pytest.raises(MustReportError, match="占位"):
        P1RPO.bind_warehouse_alias(s, p_ph, "某附属仓")
    with pytest.raises(MustReportError, match="主仓库"):
        P1RPO.bind_warehouse_alias(s, p_main, "甲仓")
    with pytest.raises(MustReportError, match="主仓库"):
        P1RPO.bind_warehouse_alias(s, p_main, "乙仓")
    with pytest.raises(MustReportError, match="占位名"):
        P1RPO.bind_warehouse_alias(s, p_main, "未建仓-99")

    P1RPO.bind_warehouse_alias(s, p_main, "甲附属仓", changed_by="tester")
    with pytest.raises(MustReportError, match="已绑定为该项目的附属仓库"):
        P1RPO.bind_warehouse_alias(s, p_main, "甲附属仓")
    with pytest.raises(MustReportError, match="已绑定到项目"):
        P1RPO.bind_warehouse_alias(s, p_other, "甲附属仓")
    with pytest.raises(MustReportError, match="附属仓库"):
        P1RPO.create_project(s, project_type=TYPE_NORMAL, name_full="丁项目", warehouse_name="甲附属仓")
    with pytest.raises(MustReportError, match="附属仓库"):
        P1RPO.promote_placeholder(s, p_ph, "甲附属仓")


@pytest.mark.db
def test_multi_warehouse_end_to_end_conservation_export_delete_and_audit(rollback_db, tmp_path, monkeypatch):
    """隔离真库全链路验收：绑定/解绑留痕+审计、过程资料/提取/特殊费用/收发结存零容差合并、导出自检、删除拦截。"""
    token = uuid4().hex[:6]
    ym = "2026-12"
    main_wh = f"主仓_{token}"
    alias_wh = f"附属仓_{token}"
    other_wh = f"别仓_{token}"
    full_name = f"测试多仓项目_{token}(XMCB202601)"

    audit.set_audit_context(actor="alias-tester", request_id=f"req-{token}", route="/test/alias")
    try:
        with session_scope() as s:
            p_main = Project(project_type=TYPE_NORMAL, name_full=full_name, warehouse_name=main_wh, disp=main_wh)
            p_other = Project(project_type=TYPE_NORMAL, name_full=f"其他项目_{token}", warehouse_name=other_wh, disp=other_wh)
            s.add_all([p_main, p_other])
            s.flush()

            # 写入源表 inv_detail（保持物理仓库名）
            inv_main_in = InvDetail(
                ym=ym, warehouse_name=main_wh, bill_name_full=full_name, doc_no=f"RK1-{token}", seq="1",
                direction="入库", material_name="J422焊条", material_property="主材", spec="3.2", unit="kg",
                qty=Decimal("10.00"), price_excl=Decimal("10.00"), price_incl=Decimal("11.30"),
                amount=Decimal("100.00"), tax_total=Decimal("113.00"), biz_type="采购入库", vendor="甲厂",
                doc_date="2026-12-05", audit_date="2026-12-05", wbs_name="", cbs_name="",
            )
            inv_alias_in = InvDetail(
                ym=ym, warehouse_name=alias_wh, bill_name_full=full_name, doc_no=f"RK2-{token}", seq="1",
                direction="入库", material_name="J422焊条", material_property="主材", spec="3.2", unit="kg",
                qty=Decimal("5.00"), price_excl=Decimal("20.00"), price_incl=Decimal("22.60"),
                amount=Decimal("100.50"), tax_total=Decimal("113.57"), biz_type="采购入库", vendor="乙厂",
                doc_date="2026-12-06", audit_date="2026-12-06", wbs_name="", cbs_name="",
            )
            inv_alias_out_safe = InvDetail(
                ym=ym, warehouse_name=alias_wh, bill_name_full=full_name, doc_no=f"CK1-{token}", seq="1",
                direction="出库", material_name="安全帽", material_property="工具", spec="顶", unit="个",
                qty=Decimal("4.00"), price_excl=Decimal("53.01"), price_incl=Decimal("59.90"),
                amount=Decimal("212.04"), tax_total=Decimal("239.61"), biz_type="领料出库", vendor="一班",
                doc_date="2026-12-07", audit_date="2026-12-07", wbs_name="", cbs_name=P9D.CBS_AWF,
            )
            inv_other = InvDetail(
                ym=ym, warehouse_name=other_wh, bill_name_full=f"其他项目_{token}", doc_no=f"RK3-{token}", seq="1",
                direction="入库", material_name="J422焊条", material_property="主材", spec="3.2", unit="kg",
                qty=Decimal("2.00"), price_excl=Decimal("15.00"), price_incl=Decimal("16.95"),
                amount=Decimal("30.00"), tax_total=Decimal("33.90"), biz_type="采购入库", vendor="丙厂",
                doc_date="2026-12-08", audit_date="2026-12-08", wbs_name="", cbs_name="",
            )
            s.add_all([inv_main_in, inv_alias_in, inv_alias_out_safe, inv_other])
            s.flush()

            # 给附属仓行打一张调整单（验证过程资料调整后也正确归并且重抓不丢）
            P8R.save_adjustment(s, row_id=inv_alias_in.id, new_amount="150.50", remark="测试调增", operator="tester")

            # 写入源表 setl_detail（故意造同月同 resource_code 重叠、不同单价）
            P7R.upsert_month(
                s,
                ym=ym,
                rows=[
                    {
                        "warehouse_name": main_wh, "resource_class": "焊材", "resource_code": "RC-001",
                        "resource_name": "J422焊条", "spec": "3.2", "unit": "kg", "material_property": "主材",
                        "begin_qty": Decimal("0.00"), "begin_amt": Decimal("0.00"),
                        "in_qty": Decimal("10.00"), "in_price": Decimal("10.00"), "in_amt": Decimal("100.00"),
                        "out_qty": Decimal("4.00"), "out_price": Decimal("10.00"), "out_amt": Decimal("40.00"),
                        "end_qty": Decimal("6.00"), "end_amt": Decimal("60.00"),
                    },
                    {
                        "warehouse_name": alias_wh, "resource_class": "焊材", "resource_code": "RC-001",
                        "resource_name": "J422焊条", "spec": "3.2", "unit": "kg", "material_property": "主材",
                        "begin_qty": Decimal("0.00"), "begin_amt": Decimal("0.00"),
                        "in_qty": Decimal("3.00"), "in_price": Decimal("33.33"), "in_amt": Decimal("100.00"),
                        "out_qty": Decimal("1.00"), "out_price": Decimal("33.33"), "out_amt": Decimal("33.33"),
                        "end_qty": Decimal("2.00"), "end_amt": Decimal("66.67"),
                    },
                    {
                        "warehouse_name": other_wh, "resource_class": "钢材", "resource_code": "RC-002",
                        "resource_name": "角钢", "spec": "50", "unit": "kg", "material_property": "主材",
                        "begin_qty": Decimal("10.00"), "begin_amt": Decimal("50.00"),
                        "in_qty": Decimal("0.00"), "in_price": Decimal("0.00"), "in_amt": Decimal("0.00"),
                        "out_qty": Decimal("10.00"), "out_price": Decimal("5.00"), "out_amt": Decimal("50.00"),
                        "end_qty": Decimal("0.00"), "end_amt": Decimal("0.00"),
                    },
                ],
            )

            # 1) 绑定附属仓库
            alias = P1RPO.bind_warehouse_alias(s, p_main, alias_wh, note="成本科二阶段新仓", changed_by="alias-tester")
            assert alias.project_id == p_main.id

            # 验证 audit_log 捕获 INSERT
            audit_rows = list(s.scalars(
                select(audit.AuditLog).where(
                    audit.AuditLog.table_name == "project_warehouse_alias",
                    audit.AuditLog.row_pk == str(alias.id),
                )
            ))
            assert [r.action for r in audit_rows] == ["INSERT"]

            # 验证幂等重抓 setl 不撞唯一键，源表仍保物理仓名
            stats_setl = P7R.upsert_month(
                s,
                ym=ym,
                rows=[
                    {
                        "warehouse_name": main_wh, "resource_class": "焊材", "resource_code": "RC-001",
                        "resource_name": "J422焊条", "spec": "3.2", "unit": "kg", "material_property": "主材",
                        "begin_qty": Decimal("0.00"), "begin_amt": Decimal("0.00"),
                        "in_qty": Decimal("10.00"), "in_price": Decimal("10.00"), "in_amt": Decimal("100.00"),
                        "out_qty": Decimal("4.00"), "out_price": Decimal("10.00"), "out_amt": Decimal("40.00"),
                        "end_qty": Decimal("6.00"), "end_amt": Decimal("60.00"),
                    },
                    {
                        "warehouse_name": alias_wh, "resource_class": "焊材", "resource_code": "RC-001",
                        "resource_name": "J422焊条", "spec": "3.2", "unit": "kg", "material_property": "主材",
                        "begin_qty": Decimal("0.00"), "begin_amt": Decimal("0.00"),
                        "in_qty": Decimal("3.00"), "in_price": Decimal("33.33"), "in_amt": Decimal("100.00"),
                        "out_qty": Decimal("1.00"), "out_price": Decimal("33.33"), "out_amt": Decimal("33.33"),
                        "end_qty": Decimal("2.00"), "end_amt": Decimal("66.67"),
                    },
                    {
                        "warehouse_name": other_wh, "resource_class": "钢材", "resource_code": "RC-002",
                        "resource_name": "角钢", "spec": "50", "unit": "kg", "material_property": "主材",
                        "begin_qty": Decimal("10.00"), "begin_amt": Decimal("50.00"),
                        "in_qty": Decimal("0.00"), "in_price": Decimal("0.00"), "in_amt": Decimal("0.00"),
                        "out_qty": Decimal("10.00"), "out_price": Decimal("5.00"), "out_amt": Decimal("50.00"),
                        "end_qty": Decimal("0.00"), "end_amt": Decimal("0.00"),
                    },
                ],
            )
            assert stats_setl["inserted"] == 0 and stats_setl["updated"] == 3
            raw_setl_whs = {r.warehouse_name for r in s.scalars(select(SetlDetail).where(SetlDetail.ym == ym))}
            assert {main_wh, alias_wh, other_wh} <= raw_setl_whs

            # 2) 库存单据 API：projects 归并到主仓，rows 保留物理仓名
            inv_payload = P8API._inventory(s, ym)
            assert main_wh in inv_payload["projects"]
            assert alias_wh not in inv_payload["projects"]
            alias_api_rows = [r for r in inv_payload["rows"] if r["doc_no"] == f"CK1-{token}"]
            assert len(alias_api_rows) == 1 and alias_api_rows[0]["warehouse"] == alias_wh

            # 3) 过程资料零容差守恒（原始 + 调整后）
            proc = P6S.build_matrices(s, warehouses=[main_wh, other_wh])
            main_raw = next(r for r in proc["matrices"][main_wh]["raw"] if r["ym"] == ym)
            main_adj = next(r for r in proc["matrices"][main_wh]["adjusted"] if r["ym"] == ym)
            other_raw = next(r for r in proc["matrices"][other_wh]["raw"] if r["ym"] == ym)
            assert main_raw["in_主辅材"] == Decimal("200.50")     # 100.00 + 100.50
            assert main_adj["in_主辅材"] == Decimal("250.50")     # 100.00 + 150.50 (调整单生效)
            assert main_raw["out_工具"] == Decimal("212.04")      # 附属仓出库并入主仓
            assert other_raw["in_主辅材"] == Decimal("30.00")     # 非绑定项目零回归

            # 4) 焊材/气体提取零容差守恒
            amounts = P7I.load_amounts(s)
            assert amounts["焊材"][main_wh][ym] == Decimal("200.50")
            assert alias_wh not in amounts["焊材"]
            assert amounts["焊材"][other_wh][ym] == Decimal("30.00")

            # 5) 特殊费用安全文明施工费自动项零容差守恒
            fee = P9S.build_year_data(s, year="2026", project=main_wh)
            auto_row = next(r for r in fee["rows"] if not r["manual"] and r["item"] == fee["auto_name"])
            assert auto_row["months"][11] == Decimal("212.04")    # 2026-12 自动计入附属仓安全文明施工费

            # 6) 收发结存页面汇总零容差守恒
            setl_page = P7S.build_page_data(s, {"period": ym, "explicit": True})
            by_wh = {r["warehouse"]: r for r in setl_page["rows"]}
            assert alias_wh not in by_wh
            assert by_wh[main_wh]["rows"] == 2
            assert by_wh[main_wh]["in"] == Decimal("200.00")
            assert by_wh[main_wh]["out"] == Decimal("73.33")
            assert by_wh[main_wh]["end"] == Decimal("126.67")
            assert setl_page["balance_ok"] is True

            # 7) 收发结存成品 zip 导出（方案 A：保留原单行与原单价，归并仓库列，verify() 通过）
            monkeypatch.setattr(EX, "EXPORT_ROOT", tmp_path)
            # 只保留本次测试的 ym 明细避免正式副本遗留 2026-12 干扰（回滚事务内安全）
            zip_path = EX.export_settlement(s, ym)
            with zipfile.ZipFile(zip_path) as zf:
                names = set(zf.namelist())
                assert f"{main_wh}.xlsx" in names
                assert f"{alias_wh}.xlsx" not in names
                assert f"{other_wh}.xlsx" in names
                wb = openpyxl.load_workbook(io.BytesIO(zf.read(f"{main_wh}.xlsx")))
                ws = wb["Sheet1"]
                data_rows = list(ws.iter_rows(min_row=2, values_only=True))
                assert len(data_rows) == 2
                # 验证两条重叠 RC-001 保留各自原收单价（10.00 与 33.33），仓库列均归并为主仓
                assert all(r[0] == main_wh for r in data_rows)
                assert sorted(float(r[10]) for r in data_rows) == [10.0, 33.33]
                wb.close()

            # 8) 删除保护：主仓无数据时若附属仓有数据，impact 仍同时报附属仓与库存/收发记录并拒删
            p_only_alias = Project(
                project_type=TYPE_NORMAL,
                name_full=f"仅附属有数据_{token}",
                warehouse_name=f"空主仓_{token}",
                disp=f"空主仓_{token}",
            )
            s.add(p_only_alias)
            s.flush()
            only_alias_wh = f"有数附属仓_{token}"
            s.add(InvDetail(
                ym=ym, warehouse_name=only_alias_wh, bill_name_full=p_only_alias.name_full,
                doc_no=f"ONLY-{token}", seq="1", direction="入库", material_name="螺栓",
                material_property="辅材", spec="M10", unit="个", qty=Decimal("1.00"),
                price_excl=Decimal("1.00"), price_incl=Decimal("1.13"), amount=Decimal("1.00"),
                tax_total=Decimal("1.13"), biz_type="采购", vendor="丁", doc_date="2026-12-09",
                audit_date="2026-12-09", wbs_name="", cbs_name="",
            ))
            P1RPO.bind_warehouse_alias(s, p_only_alias, only_alias_wh, changed_by="alias-tester")
            impact = P1D.impact(s, p_only_alias.id)
            assert not impact["can_delete"]
            by_table = {g["table"]: g["count"] for g in impact["groups"]}
            assert by_table["project_warehouse_alias"] == 1
            assert by_table["inv_detail"] == 1
            with pytest.raises(MustReportError, match="不能删除"):
                P1D.delete_project(s, p_only_alias.id)

            # 9) 解绑附属仓库：源单据零损坏，审计与字段留痕完整
            P1RPO.unbind_warehouse_alias(s, p_main, alias_wh, note="测试解绑", changed_by="alias-tester")
            assert P1RPO.warehouse_alias_map(s).get(alias_wh) is None
            reloaded_inv = s.scalar(select(InvDetail).where(InvDetail.id == inv_alias_in.id))
            assert reloaded_inv is not None and reloaded_inv.warehouse_name == alias_wh
            trails = P1RPO.list_recent_logs(s, limit=5)
            alias_trails = [log for log, _ in trails if log.project_id == p_main.id and log.field == "warehouse_alias"]
            assert len(alias_trails) == 2
            assert alias_trails[0].old_value == alias_wh and alias_trails[0].new_value == ""
            assert alias_trails[1].old_value == "" and alias_trails[1].new_value == alias_wh
    finally:
        audit.set_audit_context()


@pytest.mark.db
def test_concurrent_alias_bind_and_project_create_preserve_global_uniqueness():
    """跨事务并发绑定附属仓与新建项目必须互斥，禁止主仓集合与附属仓集合产生交集。"""
    from sqlalchemy import delete
    from sqlalchemy.orm import Session
    from app.core.db import get_engine

    token = uuid4().hex[:6]
    wh_a = f"并发主仓_{token}"
    wh_b = f"并发争抢仓_{token}"
    wh_c = f"并发反序仓_{token}"
    engine = get_engine()
    created_project_ids: list[int] = []
    created_alias_ids: list[int] = []

    try:
        with Session(engine) as a, Session(engine) as b:
            p = P1RPO.create_project(a, project_type=TYPE_NORMAL, name_full=f"Alpha_{token}", warehouse_name=wh_a)
            a.commit()
            created_project_ids.append(p.id)

            # 方向 1：A 绑定 B 未提交，B 同时新建主仓 B ⇒ B 被拒绝
            alias = P1RPO.bind_warehouse_alias(a, p, wh_b, changed_by="race-a")
            created_alias_ids.append(alias.id)
            with pytest.raises(MustReportError, match="正在被其他操作处理"):
                P1RPO.create_project(b, project_type=TYPE_NORMAL, name_full=f"Beta_{token}", warehouse_name=wh_b)
            b.rollback()
            a.commit()

            # 提交后 B 再试建档 ⇒ 明确命中附属仓库守卫
            with pytest.raises(MustReportError, match="附属仓库"):
                P1RPO.create_project(b, project_type=TYPE_NORMAL, name_full=f"Beta_{token}", warehouse_name=wh_b)
            b.rollback()

            # 方向 2：B 新建主仓 C 未提交，A 同时绑定 C 为附属仓 ⇒ A 被拒绝
            gamma = P1RPO.create_project(b, project_type=TYPE_NORMAL, name_full=f"Gamma_{token}", warehouse_name=wh_c)
            with pytest.raises(MustReportError, match="正在被其他操作处理"):
                P1RPO.bind_warehouse_alias(a, p, wh_c, changed_by="race-a")
            a.rollback()
            b.commit()
            created_project_ids.append(gamma.id)

            aliases = P1RPO.warehouse_alias_map(a)
            primaries = P1RPO.warehouse_index(a)
            assert not (aliases.keys() & primaries.keys())
    finally:
        with Session(engine) as cleanup:
            if created_alias_ids:
                cleanup.execute(delete(ProjectWarehouseAlias).where(ProjectWarehouseAlias.id.in_(created_alias_ids)))
            if created_project_ids:
                cleanup.execute(delete(ProjectFieldLog).where(ProjectFieldLog.project_id.in_(created_project_ids)))
                from app.mod07_setl.models import BigOilBinding
                from app.mod09_fee.models import FeeOilBinding
                cleanup.execute(delete(BigOilBinding).where(BigOilBinding.project_id.in_(created_project_ids)))
                cleanup.execute(delete(FeeOilBinding).where(FeeOilBinding.project_id.in_(created_project_ids)))
                cleanup.execute(delete(Project).where(Project.id.in_(created_project_ids)))
            cleanup.commit()


@pytest.mark.db
def test_sync_and_archive_respects_bound_aliases_and_normalized_names(rollback_db):
    """同步常用项目列表时：归一化全名命中已有项目、非壳分支扣除已绑附属仓，既不崩溃也不与待建档死锁。"""
    from app.mod01_projects import archive_pending as AP
    from app.mod01_projects.domain import norm_full_name
    from app.mod01_projects.sync_service import sync_and_archive

    token = uuid4().hex[:6]
    full_with_code = f"灵宝市新凌铅业改造项目_{token}(TBLX2025040003)"
    base_name = norm_full_name(full_with_code)
    assert base_name != full_with_code

    with session_scope() as s:
        p = P1RPO.create_project(s, project_type=TYPE_NORMAL, name_full=base_name, warehouse_name=f"主仓_{token}")
        bound_sub = f"附属仓_{token}"
        P1RPO.bind_warehouse_alias(s, p, bound_sub, changed_by="sync-test")

        # 场景 1：已有项目全名带尾码 + 仅含已绑附属仓 + 正常新项目
        # 场景 2：未建档项目挂 1 个已绑附属仓 + 1 个空闲仓 ⇒ 应直接用空闲仓建档而非死锁
        # 场景 3：未建档项目唯一仓为已绑附属仓 ⇒ 不崩溃，且不抢占已绑附属仓
        free_wh = f"丁新仓_{token}"
        other_wh = f"丙仓_{token}"
        res = sync_and_archive(
            s,
            load_common=lambda: [
                {"name_full": full_with_code, "phid": f"P1_{token}"},
                {"name_full": f"乙项目_{token}", "phid": f"P2_{token}"},
                {"name_full": f"丙项目_{token}", "phid": f"P3_{token}"},
                {"name_full": f"丁项目_{token}", "phid": f"P4_{token}"},
            ],
            load_warehouses=lambda: [
                {"owner_full_name": full_with_code, "warehouse_name": bound_sub},
                {"owner_full_name": f"乙项目_{token}", "warehouse_name": bound_sub},
                {"owner_full_name": f"丙项目_{token}", "warehouse_name": other_wh},
                {"owner_full_name": f"丁项目_{token}", "warehouse_name": bound_sub},
                {"owner_full_name": f"丁项目_{token}", "warehouse_name": free_wh},
            ],
        )
        created_by_name = {c.name_full: c.warehouse_name for c in res["created"]}
        assert full_with_code not in created_by_name
        assert created_by_name[f"丙项目_{token}"] == other_wh
        assert created_by_name[f"丁项目_{token}"] == free_wh
        assert created_by_name[f"乙项目_{token}"] != bound_sub
        assert res["plan"]["manual"] == []
        assert AP.live_items(s) == []


@pytest.mark.db
def test_alias_long_warehouse_name_and_note_do_not_overflow_field_log(rollback_db):
    """合法长度的仓库名与备注绑定/解绑不触发 VARCHAR(255) DataError，超 255 字符明确报 MustReportError。"""
    token = uuid4().hex[:6]
    with session_scope() as s:
        p = P1RPO.create_project(s, project_type=TYPE_NORMAL, name_full=f"长串项目_{token}", warehouse_name=f"主_{token}")
        long_note = "备" * 245
        wh_short = f"附_{token}"
        alias1 = P1RPO.bind_warehouse_alias(s, p, wh_short, note=long_note, changed_by="len-test")
        assert alias1.note == long_note

        long_wh = ("仓" * 240) + token
        alias2 = P1RPO.bind_warehouse_alias(s, p, long_wh, note="", changed_by="len-test")
        assert alias2.warehouse_name == long_wh

        P1RPO.unbind_warehouse_alias(s, p, wh_short, note="解" * 245, changed_by="len-test")

        with pytest.raises(MustReportError, match="255"):
            P1RPO.bind_warehouse_alias(s, p, "超" * 256, note="")
        with pytest.raises(MustReportError, match="255"):
            P1RPO.bind_warehouse_alias(s, p, f"正常_{token}", note="注" * 256)
        with pytest.raises(MustReportError, match="255"):
            P1RPO.unbind_warehouse_alias(s, p, long_wh, note="注" * 256)

        logs = list(s.scalars(select(ProjectFieldLog).where(ProjectFieldLog.project_id == p.id)))
        assert len(logs) == 3
        assert all(len(log.note) <= 255 for log in logs)

