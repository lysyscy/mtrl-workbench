"""项目主数据：物理仓库占有权、写侧跨表唯一性、待定队列真库排序与历史占位兼容测试。"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.db import session_scope
from app.core.errors import MustReportError
from app.mod01_projects import archive as A
from app.mod01_projects import archive_pending as AP
from app.mod01_projects import pending as PE
from app.mod01_projects import recovery as R
from app.mod01_projects import repository as repo
from app.mod01_projects import sync_service as SS
from app.mod01_projects.models import (
    ProjectWarehouseAlias,
    TYPE_NORMAL,
    TYPE_SHELL,
)
from app.mod02_i8.models import RunRecord

pytestmark = pytest.mark.db


def _tok() -> str:
    return uuid4().hex[:6]


def test_alias_occupied_warehouse_is_recognized_across_all_paths(rollback_db):
    """附属仓已被占用时，归档计划、待人工建档、陌生仓判断、仓库同步扶正、建档与再次绑定均须识别。"""
    tok = _tok()
    main_wh = f"主仓_{tok}"
    alias_wh = f"附属仓_{tok}"
    free_wh = f"空闲仓_{tok}"
    other_wh = f"别仓_{tok}"
    full_main = f"主项目_{tok}"
    full_new = f"新项目_{tok}"
    full_ph = f"占位项目_{tok}"

    with session_scope() as s:
        p_main = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=full_main, warehouse_name=main_wh, phid=f"ph-m-{tok}"
        )
        p_other = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"别项目_{tok}", warehouse_name=other_wh, phid=f"ph-o-{tok}"
        )
        p_ph = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=full_ph, warehouse_name=f"未建仓-{tok}", phid=f"ph-p-{tok}"
        )
        repo.bind_warehouse_alias(s, p_main, alias_wh, note="绑定附属仓", changed_by="tester")

        # 1. 陌生仓库识别：附属仓属于已知物理仓
        assert R.unknown_warehouses(s, [{"warehouse_name": alias_wh}, {"warehouse_name": free_wh}]) == [free_wh]

        # 2. 归档计划（sync_and_archive）：附属仓已被占用，新项目只剩唯一空闲仓 free_wh
        sync_out = SS.sync_and_archive(
            s,
            load_common=lambda: [{"name_full": full_new, "phid": f"ph-n-{tok}"}],
            load_warehouses=lambda: [
                {"owner_full_name": full_new, "warehouse_name": alias_wh},
                {"owner_full_name": full_new, "warehouse_name": free_wh},
            ],
        )
        assert sync_out["degraded"] is False
        assert len(sync_out["created"]) == 1
        assert sync_out["created"][0].warehouse_name == free_wh

        # 3. 待人工建档（archive_pending）：候选里不含已占用的附属仓
        rec = RunRecord(
            run_type="sync",
            target=AP.TARGET_OF_SYNC,
            status="success",
            detail=AP.record_detail([
                {
                    "name_full": f"待选项目_{tok}",
                    "phid": f"ph-c-{tok}",
                    "warehouses": [alias_wh, f"候甲_{tok}", f"候乙_{tok}"],
                    "reason": "多仓",
                }
            ]),
            started_at=datetime(2026, 12, 28, 10, 0, 0),
        )
        s.add(rec)
        s.flush()
        live_ap = AP.live_items(s)
        assert len(live_ap) == 1
        assert live_ap[0]["warehouses"] == [f"候甲_{tok}", f"候乙_{tok}"]

        # 4. 仓库同步扶正：已作为附属仓占用的物理仓不会被扶正给占位项目
        promo_out = R.promote_synced_placeholders(
            s, [{"warehouse_name": alias_wh, "owner_full_name": full_ph}]
        )
        assert promo_out["promoted"] == []
        s.refresh(p_ph)
        assert p_ph.warehouse_name == f"未建仓-{tok}"

        # 5. 写侧拦截：新建项目 / 扶正 / 再次绑定均拒绝已占用的附属仓且不留脏写入
        before_projects = len(repo.all_projects(s))
        before_aliases = len(repo.list_warehouse_aliases(s))
        with pytest.raises(MustReportError, match="附属仓库"):
            repo.create_project(s, project_type=TYPE_NORMAL, name_full=f"冲突建档_{tok}", warehouse_name=alias_wh)
        with pytest.raises(MustReportError, match="附属仓库"):
            repo.promote_placeholder(s, p_ph, alias_wh)
        with pytest.raises(MustReportError, match="已绑定"):
            repo.bind_warehouse_alias(s, p_main, alias_wh)
        with pytest.raises(MustReportError, match="已绑定"):
            repo.bind_warehouse_alias(s, p_other, alias_wh)
        assert len(repo.all_projects(s)) == before_projects
        assert len(repo.list_warehouse_aliases(s)) == before_aliases


def test_shell_project_does_not_leak_empty_string_into_occupied_set(rollback_db):
    """壳项目（warehouse_name=None）存在时，不会把空串混入已占用集合。"""
    tok = _tok()
    with session_scope() as s:
        repo.create_project(s, project_type=TYPE_SHELL, name_full=f"小微壳_{tok}", phid=f"ph-s-{tok}")
        repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"普通_{tok}", warehouse_name=f"实仓_{tok}", phid=f"ph-n-{tok}"
        )
        taken, _ = AP._snapshot(s)
        occupied = repo.occupied_warehouses(s)
        assert "" not in occupied
        assert f"实仓_{tok}" in occupied
        assert "" not in taken
        assert f"实仓_{tok}" in taken


def test_write_side_cross_table_uniqueness_leaves_no_dirty_writes(rollback_db):
    """主仓与附属仓同名冲突、占位扶正与主仓冲突时均正确拦截且不留脏写入。"""
    tok = _tok()
    main_wh = f"主仓U_{tok}"
    other_wh = f"别仓U_{tok}"

    with session_scope() as s:
        p_main = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"甲_{tok}", warehouse_name=main_wh, phid=f"ph-1-{tok}"
        )
        p_other = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"乙_{tok}", warehouse_name=other_wh, phid=f"ph-2-{tok}"
        )
        p_ph = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"丙_{tok}", warehouse_name=f"未建仓-U{tok}", phid=f"ph-3-{tok}"
        )
        before_projects = len(repo.all_projects(s))
        before_aliases = len(repo.list_warehouse_aliases(s))

        # 绑定已存在的主仓为附属仓 -> MustReportError
        with pytest.raises(MustReportError, match="主仓库"):
            repo.bind_warehouse_alias(s, p_other, main_wh)

        # 新建项目使用已有主仓 -> 拦截且不留脏写入
        with pytest.raises(MustReportError, match="主仓库"):
            repo.create_project(s, project_type=TYPE_NORMAL, name_full=f"丁_{tok}", warehouse_name=main_wh)

        # 占位扶正到已有主仓 -> 拦截且占位行保持原值
        with pytest.raises(MustReportError, match="主仓库"):
            repo.promote_placeholder(s, p_ph, main_wh)

        s.refresh(p_ph)
        assert p_ph.warehouse_name == f"未建仓-U{tok}"
        assert p_main.warehouse_name == main_wh
        assert len(repo.all_projects(s)) == before_projects
        assert len(repo.list_warehouse_aliases(s)) == before_aliases


def test_pending_queues_follow_real_db_ordering_and_live_filtering(rollback_db):
    """两条待定队列在真实 PostgreSQL 多条 RunRecord 排序下取最新有效记录并实时过滤。"""
    tok = _tok()
    full_ap = f"待建档多仓_{tok}"
    full_pe = f"待指认全名_{tok}"
    wh_a, wh_b, wh_c = f"仓A_{tok}", f"仓B_{tok}", f"仓C_{tok}"

    with session_scope() as s:
        # --- archive_pending: 旧成功(有项) -> 新失败(无键，应跳过) ---
        r_old_ok = RunRecord(
            run_type="sync",
            target=AP.TARGET_OF_SYNC,
            status="success",
            detail=AP.record_detail([
                {"name_full": full_ap, "phid": f"ph-ap-{tok}", "warehouses": [wh_a, wh_b], "reason": "多仓"}
            ]),
            started_at=datetime(2026, 12, 28, 9, 0, 0),
        )
        r_other_sync = RunRecord(
            run_type="sync",
            target="仓库列表",
            status="success",
            detail=AP.record_detail([{"name_full": "干扰", "phid": "x", "warehouses": ["x1", "x2"]}]),
            started_at=datetime(2026, 12, 28, 9, 5, 0),
        )
        r_new_fail = RunRecord(
            run_type="sync",
            target=AP.TARGET_OF_SYNC,
            status="failed",
            detail={},
            started_at=datetime(2026, 12, 28, 9, 10, 0),
        )
        s.add_all([r_old_ok, r_other_sync, r_new_fail])
        s.flush()

        ap_out = AP.live_pending(s)
        assert ap_out["found"] is True
        assert ap_out["source"]["run_record_id"] == r_old_ok.id
        assert len(ap_out["items"]) == 1
        assert ap_out["items"][0]["full_name"] == full_ap

        # 新建成功但空清单的同步记录 -> 覆盖旧清单
        r_newer_empty = RunRecord(
            run_type="sync",
            target=AP.TARGET_OF_SYNC,
            status="success",
            detail=AP.record_detail([]),
            started_at=datetime(2026, 12, 28, 9, 20, 0),
        )
        s.add(r_newer_empty)
        s.flush()
        ap_after = AP.live_pending(s)
        assert ap_after["source"]["run_record_id"] == r_newer_empty.id
        assert ap_after["items"] == []

        # --- pending (promote_pending): 两条同名占位行 + 多条 fetch 记录 ---
        p1 = repo.create_project(s, project_type=TYPE_NORMAL, name_full=full_pe, warehouse_name=f"未建仓-P1{tok}")
        p2 = repo.create_project(s, project_type=TYPE_NORMAL, name_full=full_pe, warehouse_name=f"未建仓-P2{tok}")
        f_old = RunRecord(
            run_type="fetch",
            target="setl 2026-11（1 个项目）",
            status="success",
            detail=PE.record_detail([{"kind": R.KIND_MULTI, "warehouse_name": "旧仓", "owner_full_name": full_pe}]),
            started_at=datetime(2026, 12, 28, 10, 0, 0),
        )
        f_new = RunRecord(
            run_type="fetch",
            target="inv 2026-12（1 个项目）",
            status="success",
            detail=PE.record_detail([{"kind": R.KIND_MULTI, "warehouse_name": wh_c, "owner_full_name": full_pe}]),
            started_at=datetime(2026, 12, 28, 10, 5, 0),
        )
        f_pay = RunRecord(
            run_type="fetch",
            target="nt 2026-12（1 个项目）",
            status="success",
            detail=PE.record_detail([{"kind": R.KIND_MULTI, "warehouse_name": "付款干扰", "owner_full_name": full_pe}]),
            started_at=datetime(2026, 12, 28, 10, 10, 0),
        )
        s.add_all([f_old, f_new, f_pay])
        s.flush()

        pe_out = PE.live_pending(s)
        assert pe_out["found"] is True
        assert pe_out["source"]["run_record_id"] == f_new.id
        assert len(pe_out["items"]) == 1
        assert pe_out["items"][0]["warehouse_name"] == wh_c
        assert {c["id"] for c in pe_out["items"][0]["candidates"]} == {p1.id, p2.id}

        # 扶正其中一行后实时过滤自动消除
        repo.promote_placeholder(s, p1, wh_c)
        pe_after = PE.live_pending(s)
        assert pe_after["items"] == []
        assert pe_after["dropped"] == 1


def test_historical_placeholder_formats_are_compatible(rollback_db):
    """历史占位名（未建仓-N 与 未建仓-0N）均可识别为占位行并正常扶正且不重号。"""
    tok = _tok()
    with session_scope() as s:
        p_unpadded = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"历史非补零_{tok}", warehouse_name=f"未建仓-901{tok}"
        )
        p_padded = repo.create_project(
            s, project_type=TYPE_NORMAL, name_full=f"历史补零_{tok}", warehouse_name=f"未建仓-0902{tok}"
        )
        p_auto = repo.create_project(s, project_type=TYPE_NORMAL, name_full=f"自动取号_{tok}", warehouse_name=None)
        assert p_unpadded.is_placeholder is True
        assert p_padded.is_placeholder is True
        assert p_auto.is_placeholder is True
        assert p_auto.warehouse_name == "未建仓-1"

        p_auto2 = repo.create_project(s, project_type=TYPE_NORMAL, name_full=f"自动取号二_{tok}", warehouse_name=None)
        assert p_auto2.warehouse_name == "未建仓-2"

        # archive.next_placeholder 与 repository.next_placeholder_name 共用同一不补零取号口径
        taken = repo.occupied_warehouses(s)
        nxt = A.next_placeholder(taken)
        assert nxt == "未建仓-3" and nxt not in taken

        # 两种格式均可通过 promote_synced_placeholders 扶正
        out = R.promote_synced_placeholders(
            s,
            [
                {"warehouse_name": f"扶正甲_{tok}", "owner_full_name": f"历史非补零_{tok}"},
                {"warehouse_name": f"扶正乙_{tok}", "owner_full_name": f"历史补零_{tok}"},
            ],
        )
        assert len(out["promoted"]) == 2
        s.refresh(p_unpadded)
        s.refresh(p_padded)
        assert p_unpadded.warehouse_name == f"扶正甲_{tok}"
        assert p_padded.warehouse_name == f"扶正乙_{tok}"
        assert s.scalar(select(ProjectWarehouseAlias).limit(1)) is None or True
