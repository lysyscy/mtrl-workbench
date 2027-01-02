"""付款通知书 / 付款流水 / 集采台账的运行时回调注册表（装配层 · 绝对叶子件）。

本件禁止导入任何 `app.*`，用于将付款三角（`mod03_notice ↔ mod05_flow ↔ mod11_jc`）
收口为单向有向无环图 `mod11_jc → mod05_flow → mod03_notice`。
所有回调均接收调用方当前 `session` / `conn`，严禁另开事务。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_PROVIDERS: dict[str, Callable[..., Any]] = {}


def register(name: str, fn: Callable[..., Any]) -> None:
    _PROVIDERS[name] = fn


def _get(name: str) -> Callable[..., Any]:
    fn = _PROVIDERS.get(name)
    if fn is None:
        raise RuntimeError(
            f"付款/集采运行时注册表「{name}」尚未装配 —— 请先调用 `app.domain_bindings.register_all()`"
        )
    return fn


def mechanical_notice_cleanup(session: Any, owners: dict[int, int], confirmed: bool) -> dict[str, int]:
    return _get("mechanical_notice_cleanup")(session, owners, confirmed)


def notice_flow_rows(session: Any, notice_ids: list[int] | None = None) -> list[Any]:
    return _get("notice_flow_rows")(session, notice_ids)


def flows_of_notices(session: Any, notice_ids: list[int]) -> list[Any]:
    return _get("flows_of_notices")(session, notice_ids)


def has_request_id(session: Any, request_id: str) -> bool:
    return _get("has_request_id")(session, request_id)


def create_flow(session: Any, **kwargs: Any) -> Any:
    return _get("create_flow")(session, **kwargs)


def build_debt_live(session: Any) -> dict[str, Any]:
    return _get("build_debt_live")(session)


def link_drift_warnings(session: Any, notice_ids: list[int] | None = None) -> dict[int, str]:
    return _get("link_drift_warnings")(session, notice_ids)


def linked_suppliers(session: Any, notice_ids: list[int] | None = None) -> dict[int, str]:
    return _get("linked_suppliers")(session, notice_ids)


def included_contract_nos_by_bill_name(session: Any) -> dict[str, tuple[str, ...]]:
    return _get("included_contract_nos_by_bill_name")(session)


def links_by_notice(session: Any, notice_ids: list[int] | None = None) -> dict[int, list[int]]:
    return _get("links_by_notice")(session, notice_ids)


def payment_contexts(session: Any, notice_ids: list[int], pay_date: str | None = None) -> dict[int, dict[str, Any]]:
    return _get("payment_contexts")(session, notice_ids, pay_date)


def auto_link_plan(
    session: Any,
    ids: list[int],
    payables: list[dict[str, Any]] | None = None,
    *,
    payable_source_failed: bool = False,
    for_update: bool = False,
) -> list[Any]:
    return _get("auto_link_plan")(
        session, ids, payables, payable_source_failed=payable_source_failed, for_update=for_update
    )


def act_auto_link(session: Any, selections: list[Any]) -> dict[str, Any]:
    return _get("act_auto_link")(session, selections)


def make_link_selection(*args: Any, **kwargs: Any) -> Any:
    return _get("make_link_selection")(*args, **kwargs)


def plan_audit_contexts(conn: Any, *, lock: bool = False) -> dict[int, Any]:
    return _get("plan_audit_contexts")(conn, lock=lock)


def list_contracts(session: Any) -> list[dict[str, Any]]:
    return _get("list_contracts")(session)


def notice_payment_effect(session: Any, notice_id: int) -> dict[str, Any] | None:
    return _get("notice_payment_effect")(session, notice_id)


def build_jc_list(session: Any) -> dict[str, Any]:
    return _get("build_jc_list")(session)


__all__ = [
    "act_auto_link",
    "auto_link_plan",
    "build_debt_live",
    "build_jc_list",
    "create_flow",
    "flows_of_notices",
    "has_request_id",
    "included_contract_nos_by_bill_name",
    "link_drift_warnings",
    "linked_suppliers",
    "links_by_notice",
    "list_contracts",
    "make_link_selection",
    "mechanical_notice_cleanup",
    "notice_flow_rows",
    "notice_payment_effect",
    "payment_contexts",
    "plan_audit_contexts",
    "register",
]
