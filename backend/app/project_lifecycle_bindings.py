"""项目生命周期与待处理运行记录查询的装配层（唯一接线处）。

所有回调均以转发函数形式接入目标业务包的 `service`，确保同事务透传 `session`、
保持既有锁序与执行次序，并兼容测试 `monkeypatch`。
"""

from __future__ import annotations

from app import project_lifecycle_registry as REG


def _lock_equipment_ledger(session) -> None:
    from app.mod16_equipment import service as equipment

    equipment.lock_ledger(session)


def _refs_equipment(session, project_id: int, warehouse_name: str, lock: bool):  # noqa: ARG001
    from app.mod16_equipment import service as equipment

    return equipment.project_references(session, project_id, lock=lock)


def _refs_notice(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod03_notice import service as notice

    return notice.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_plan(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod04_plan import service as plan

    return plan.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_flow(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod05_flow import service as flow

    return flow.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_proc(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod06_proc import service as proc

    return proc.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_setl(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod07_setl import service as setl

    return setl.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_inv(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod08_inv import service as inv

    return inv.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_fee(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod09_fee import service as fee

    return fee.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_jc(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod11_jc import service as jc

    return jc.project_references(session, project_id, warehouse_name, lock=lock)


def _refs_oilcard(session, project_id: int, warehouse_name: str, lock: bool):
    from app.mod13_oilcard import service as oilcard

    return oilcard.project_references(session, project_id, warehouse_name, lock=lock)


def _before_delete_fee(session, project_id: int) -> None:
    from app.mod09_fee import service as fee

    fee.remove_initial_oil_binding(session, project_id)


def _before_delete_setl(session, project_id: int) -> None:
    from app.mod07_setl import service as setl

    setl.remove_initial_oil_binding(session, project_id)


def _after_create_oilcard(session, project_id: int, project_type: str) -> None:
    if project_type in ("normal", "small"):
        from app.mod13_oilcard import service as oilcard

        oilcard.add_project_linkage(session, project_id)


def _before_promote_setl(session, project_id: int, real_warehouse_name: str) -> None:
    from app.mod07_setl import service as big

    big.protect_promoted_warehouse_oil(session, project_id, real_warehouse_name)


def _recent_run_records(session, *, run_type: str, limit: int):
    from app.mod02_i8 import service as records

    return records.recent_records(session, run_type=run_type, limit=limit)


def register_all() -> None:
    """装配全部项目生命周期回调与运行记录查询提供者（幂等）。"""
    REG.register_delete_lock(10, "mod16_equipment", _lock_equipment_ledger)

    REG.register_reference_provider(10, "mod16_equipment", _refs_equipment)
    REG.register_reference_provider(20, "mod03_notice", _refs_notice)
    REG.register_reference_provider(30, "mod04_plan", _refs_plan)
    REG.register_reference_provider(40, "mod05_flow", _refs_flow)
    REG.register_reference_provider(50, "mod06_proc", _refs_proc)
    REG.register_reference_provider(60, "mod07_setl", _refs_setl)
    REG.register_reference_provider(70, "mod08_inv", _refs_inv)
    REG.register_reference_provider(80, "mod09_fee", _refs_fee)
    REG.register_reference_provider(90, "mod11_jc", _refs_jc)
    REG.register_reference_provider(100, "mod13_oilcard", _refs_oilcard)

    REG.register_before_delete(10, "mod09_fee", _before_delete_fee)
    REG.register_before_delete(20, "mod07_setl", _before_delete_setl)

    REG.register_after_create(10, "mod13_oilcard", _after_create_oilcard)
    REG.register_before_promote(10, "mod07_setl", _before_promote_setl)

    REG.register_recent_run_records_provider(_recent_run_records)


__all__ = ["register_all"]
