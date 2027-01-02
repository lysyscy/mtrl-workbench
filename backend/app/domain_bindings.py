"""业务域间反向查询、油卡联动与付款/集采运行时回调的装配层（唯一接线处）。

所有回调以转发函数形式接入目标业务包的 `service`，确保同事务透传 `session` / `conn`
并兼容测试 `monkeypatch`。
"""

from __future__ import annotations

from app import domain_query_registry as QUERY_REG
from app import oil_linkage_registry as OIL_REG
from app import payment_enrichment_registry as PAY_REG


def _has_big_custom(session, project_id: int) -> bool:
    from app.mod13_oilcard import service as oilcards

    return oilcards.has_big_custom(session, project_id)


def _big_oil_amounts(session, *, project_ids, ym: str):
    from app.mod13_oilcard import service as oilcards

    return oilcards.big_oil_amounts(session, project_ids=project_ids, ym=ym)


def _fee_facts(session, *, project_id: int, end_ym: str):
    from app.mod13_oilcard import service as oilcards

    return oilcards.fee_facts(session, project_id=project_id, end_ym=end_ym)


def _load_mech(session, **kwargs):
    from app.mod06_proc import service as proc

    return proc.load_mech(session, **kwargs)


def _mechanical_notice_cleanup(session, owners, confirmed):
    from app.mod06_proc import service as proc

    links = proc.inspect_notice_links(session, owners)
    if confirmed:
        proc.cleanup_notice_links(session, links)
    return {'matches': len(links.matches), 'permanent': len(links.permanent)}


def _notice_flow_rows(session, notice_ids=None):
    from app.mod05_flow import service as flow_service

    return flow_service.notice_flow_rows(session, notice_ids)


def _flows_of_notices(session, notice_ids):
    from app.mod05_flow import service as flow_service

    return flow_service.flows_of_notices(session, notice_ids)


def _has_request_id(session, request_id: str) -> bool:
    from app.mod05_flow import service as flow_service

    return flow_service.has_request_id(session, request_id)


def _create_flow(session, **kwargs):
    from app.mod05_flow import service as flow_service

    return flow_service.create_flow(session, **kwargs)


def _build_debt_live(session):
    from app.mod05_flow import service as flow_service

    return flow_service.build_debt_live(session)


def _link_drift_warnings(session, notice_ids=None):
    from app.mod11_jc import service as contracts

    return contracts.link_drift_warnings(session, notice_ids)


def _linked_suppliers(session, notice_ids=None):
    from app.mod11_jc import service as contracts

    return contracts.linked_suppliers(session, notice_ids)


def _included_contract_nos_by_bill_name(session):
    from app.mod11_jc import service as contracts

    return contracts.included_contract_nos_by_bill_name(session)


def _links_by_notice(session, notice_ids=None):
    from app.mod11_jc import service as contracts

    return contracts.links_by_notice(session, notice_ids)


def _payment_contexts(session, notice_ids, pay_date=None):
    from app.mod11_jc import service as contracts

    if pay_date is None:
        return contracts.payment_contexts(session, notice_ids)
    return contracts.payment_contexts(session, notice_ids, pay_date)


def _auto_link_plan(session, ids, payables=None, *, payable_source_failed=False, for_update=False):
    from app.mod11_jc import service as jc

    if payables is None and not payable_source_failed and not for_update:
        return jc.auto_link_plan(session, ids)
    return jc.auto_link_plan(
        session, ids, payables, payable_source_failed=payable_source_failed, for_update=for_update
    )


def _act_auto_link(session, selections):
    from app.mod11_jc import service as jc

    return jc.act_auto_link(session, selections)


def _make_link_selection(*args, **kwargs):
    from app.mod11_jc import service as jc

    return jc.LinkSelection(*args, **kwargs)


def _plan_audit_contexts(conn, *, lock=False):
    from app.mod11_jc import service as jc

    return jc.plan_audit_contexts(conn, lock=lock)


def _list_contracts(session):
    from app.mod11_jc import service as contracts

    return contracts.list_contracts(session)


def _notice_payment_effect(session, notice_id: int):
    from app.mod11_jc import service as jc

    return jc.notice_payment_effect(session, notice_id)


def _build_jc_list(session):
    from app.mod11_jc import service as m11

    return m11.build_list(session)


def register_all() -> None:
    """装配油卡联动、跨域只读查询与付款/集采运行时回调（幂等）。"""
    OIL_REG.register_has_big_custom(_has_big_custom)
    OIL_REG.register_big_oil_amounts(_big_oil_amounts)
    OIL_REG.register_fee_facts(_fee_facts)

    QUERY_REG.register_load_mech(_load_mech)

    PAY_REG.register("mechanical_notice_cleanup", _mechanical_notice_cleanup)
    PAY_REG.register("notice_flow_rows", _notice_flow_rows)
    PAY_REG.register("flows_of_notices", _flows_of_notices)
    PAY_REG.register("has_request_id", _has_request_id)
    PAY_REG.register("create_flow", _create_flow)
    PAY_REG.register("build_debt_live", _build_debt_live)

    PAY_REG.register("link_drift_warnings", _link_drift_warnings)
    PAY_REG.register("linked_suppliers", _linked_suppliers)
    PAY_REG.register("included_contract_nos_by_bill_name", _included_contract_nos_by_bill_name)
    PAY_REG.register("links_by_notice", _links_by_notice)
    PAY_REG.register("payment_contexts", _payment_contexts)
    PAY_REG.register("auto_link_plan", _auto_link_plan)
    PAY_REG.register("act_auto_link", _act_auto_link)
    PAY_REG.register("make_link_selection", _make_link_selection)
    PAY_REG.register("plan_audit_contexts", _plan_audit_contexts)
    PAY_REG.register("list_contracts", _list_contracts)
    PAY_REG.register("notice_payment_effect", _notice_payment_effect)
    PAY_REG.register("build_jc_list", _build_jc_list)


__all__ = ["register_all"]
