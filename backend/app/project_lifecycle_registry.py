"""项目生命周期与待处理记录查询注册表（装配层 · 绝对叶子件）。

本件禁止导入任何 `app.*`，确保 `mod01_projects` 调用生命周期钩子时零反向依赖。
所有回调首参均接收调用方当前 `session`（同事务、严禁另开 Session），并按
`(order, module_name)` 确定性排序执行。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

DeleteLockFn = Callable[[Any], None]
ReferenceProviderFn = Callable[[Any, int, str, bool], list[dict[str, Any]]]
BeforeDeleteFn = Callable[[Any, int], None]
AfterCreateFn = Callable[[Any, int, str], None]
BeforePromoteFn = Callable[[Any, int, str], None]
RecentRunRecordsFn = Callable[..., list[Any]]

_DELETE_LOCKS: dict[tuple[int, str], DeleteLockFn] = {}
_REFERENCE_PROVIDERS: dict[tuple[int, str], ReferenceProviderFn] = {}
_BEFORE_DELETE_HOOKS: dict[tuple[int, str], BeforeDeleteFn] = {}
_AFTER_CREATE_HOOKS: dict[tuple[int, str], AfterCreateFn] = {}
_BEFORE_PROMOTE_HOOKS: dict[tuple[int, str], BeforePromoteFn] = {}
_RECENT_RUN_RECORDS_PROVIDER: RecentRunRecordsFn | None = None


def _ensure_registered(table: dict[Any, Any], label: str) -> None:
    if not table:
        raise RuntimeError(
            f"项目生命周期注册表「{label}」尚未装配 —— 请先调用 "
            "`app.project_lifecycle_bindings.register_all()`"
        )


def register_delete_lock(order: int, module_name: str, fn: DeleteLockFn) -> None:
    _DELETE_LOCKS[(order, module_name)] = fn


def run_delete_locks(session: Any) -> None:
    _ensure_registered(_DELETE_LOCKS, "delete_locks")
    for key in sorted(_DELETE_LOCKS):
        _DELETE_LOCKS[key](session)


def register_reference_provider(order: int, module_name: str, fn: ReferenceProviderFn) -> None:
    _REFERENCE_PROVIDERS[(order, module_name)] = fn


def collect_project_references(
    session: Any, project_id: int, warehouse_name: str, *, lock: bool = False
) -> list[dict[str, Any]]:
    _ensure_registered(_REFERENCE_PROVIDERS, "reference_providers")
    groups: list[dict[str, Any]] = []
    for key in sorted(_REFERENCE_PROVIDERS):
        groups.extend(_REFERENCE_PROVIDERS[key](session, project_id, warehouse_name, lock))
    return groups


def register_before_delete(order: int, module_name: str, fn: BeforeDeleteFn) -> None:
    _BEFORE_DELETE_HOOKS[(order, module_name)] = fn


def run_before_delete(session: Any, project_id: int) -> None:
    _ensure_registered(_BEFORE_DELETE_HOOKS, "before_delete_hooks")
    for key in sorted(_BEFORE_DELETE_HOOKS):
        _BEFORE_DELETE_HOOKS[key](session, project_id)


def register_after_create(order: int, module_name: str, fn: AfterCreateFn) -> None:
    _AFTER_CREATE_HOOKS[(order, module_name)] = fn


def run_after_create(session: Any, project_id: int, project_type: str) -> None:
    _ensure_registered(_AFTER_CREATE_HOOKS, "after_create_hooks")
    for key in sorted(_AFTER_CREATE_HOOKS):
        _AFTER_CREATE_HOOKS[key](session, project_id, project_type)


def register_before_promote(order: int, module_name: str, fn: BeforePromoteFn) -> None:
    _BEFORE_PROMOTE_HOOKS[(order, module_name)] = fn


def run_before_promote(session: Any, project_id: int, real_warehouse_name: str) -> None:
    _ensure_registered(_BEFORE_PROMOTE_HOOKS, "before_promote_hooks")
    for key in sorted(_BEFORE_PROMOTE_HOOKS):
        _BEFORE_PROMOTE_HOOKS[key](session, project_id, real_warehouse_name)


def register_recent_run_records_provider(fn: RecentRunRecordsFn) -> None:
    global _RECENT_RUN_RECORDS_PROVIDER
    _RECENT_RUN_RECORDS_PROVIDER = fn


def get_recent_run_records(session: Any, *, run_type: str, limit: int) -> list[Any]:
    if _RECENT_RUN_RECORDS_PROVIDER is None:
        raise RuntimeError(
            "项目生命周期注册表「recent_run_records」尚未装配 —— 请先调用 "
            "`app.project_lifecycle_bindings.register_all()`"
        )
    return _RECENT_RUN_RECORDS_PROVIDER(session, run_type=run_type, limit=limit)


__all__ = [
    "collect_project_references",
    "get_recent_run_records",
    "register_after_create",
    "register_before_delete",
    "register_before_promote",
    "register_delete_lock",
    "register_recent_run_records_provider",
    "register_reference_provider",
    "run_after_create",
    "run_before_delete",
    "run_before_promote",
    "run_delete_locks",
]
