# Projects

## Sub-features

Search project archives, create normal placeholder projects (`手工建档`, including automatic oil-card linkage initialization on creation) or promote placeholders to real warehouses (with legacy big-table oil protection), edit the display name, reorder/sort with Chinese numeric collation, export filtered order, and recover a lost save reply.

## How to get to it (user POV)

Open **项目档案** at `/preview/projects`. Use **项目搜索** to locate a project or warehouse, **手工建档** / **同步仓库名单** / **同步常用项目列表** / **选择档案扶正**（**扶正**）/ **选择仓库建档** to create or promote archives, drag or edit sequence numbers within the same status group, or click headers to sort with archived rows kept at the end.

Use **附属仓** on a non-shell, non-placeholder project with a primary warehouse to bind or unbind another warehouse. For a pending warehouse mismatch, choose **绑定为附属仓库** and check the project’s **附属** list after rereading. See `backend/tests/test_warehouse_alias.py` for conflict and ownership cases.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_project_history.py::test_project_confirmed_save_reads_back_actual_value`. Scope the input with `.project-table .ag-row[row-id="<id>"] input[aria-label^="展示名："]`. Press Enter and check the `PUT /api/m01/projects/{id}` `200` response, returned `disp`, and editable input value (global undo/redo was replaced by database `audit_log`; there is no **撤销** control). For a lost reply, run `apps/frontend/tests/test_preview.py::test_project_inline_write_readback_and_unknown_result`. It edits **项目全名**, drops the reply after the PUT succeeds (keeping the PUT route active), and checks that **重读核对** reads back via `GET /api/m01/projects?status=all`, performs only one write, and restores editing with the saved value. For drag order and export order, run `apps/frontend/tests/test_grid_migration.py::test_project_native_drag_uses_complete_business_order`. Use `backend/tests/test_core_projects.py` for key/display rules, `backend/tests/test_invariant_counterexamples.py::test_duplicate_normal_project_names_leave_both_fetches_pending` for duplicate normal-project ambiguity, and `backend/tests/test_oilcard_fee_linkage.py` / `backend/tests/test_oilcard_big_linkage.py` for automatic oil-linkage initialization and legacy-amount guards on create/promote.

## Gotchas

`test_project_confirmed_save_reads_back_actual_value`, `test_project_inline_write_readback_and_unknown_result`, and `test_project_native_drag_uses_complete_business_order` mutate the disposable schema and require the `disposable` fixture. Only creating a non-shell project (`create_project`) auto-enables special-fee oil linkage (when no legacy fee basis exists) and big-table oil linkage (when special-fee linkage is enabled and the warehouse has no legacy big-table oil amount; check `GET /api/m13/linkage?ym=YYYY-MM`). Promoting a placeholder (`promote_placeholder`) does **not** auto-enable linkage; instead it protects legacy warehouse oil by stripping initial `project_creation` big-table linkage or rejecting conflicting custom/historical bindings. Concrete-micro (`small`) projects are created via warehouse auto-recovery or API rather than the `手工建档` modal. **选择档案扶正** / row **扶正** / **选择仓库建档** render only when `/api/m01/promote-pending` or `/api/m01/archive-pending` returns matching items, and submitting either sync dialog requires a completed `GET /api/m02/config` with `ready: true` and the signed-in account. Use the row ID when names repeat; multiple normal projects sharing a normalized full name remain pending manual choice during notice and contract fetches. Readback after a lost inline-save reply uses the list GET endpoint (`GET /api/m01/projects?status=all`) rather than a single-row GET.
