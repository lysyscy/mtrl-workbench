# Projects

## Sub-features

Search project archives, create normal placeholder projects (`+ 手工建档`, including automatic oil-card linkage initialization on creation) or promote placeholders to real warehouses (with legacy big-table oil protection), edit the display name, reorder/sort with Chinese numeric collation, export filtered order, and recover a lost save reply.

## How to get to it (user POV)

Open **项目档案** at `/preview/projects`. Use **项目搜索** to locate a project or warehouse, **+ 手工建档** / **同步仓库名单** / **同步常用项目列表** / **选择档案扶正**（**扶正**）/ **选择仓库建档** to create or promote archives, drag or edit sequence numbers within the same status group, or click headers to sort with archived rows kept at the end.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_project_history.py::test_project_confirmed_save_refreshes_actual_history_head`. Scope the input with `.project-table .ag-row[row-id="<id>"] input[aria-label^="展示名："]`. Press Enter and check the PUT response, displayed value and **撤销** state. For a lost reply, run `apps/frontend/tests/test_project_history.py::test_project_unknown_readback_refreshes_history_without_resubmission`. It drops the reply after the PUT succeeds and checks that **重读核对** restores editing with the saved value and enables undo. For drag order and export order, run `apps/frontend/tests/test_grid_migration.py::test_project_native_drag_uses_complete_business_order`. Use `backend/tests/test_core_projects.py` for key/display rules, `backend/tests/test_invariant_counterexamples.py::test_duplicate_normal_project_names_leave_both_fetches_pending` for duplicate normal-project ambiguity, and `backend/tests/test_oilcard_fee_linkage.py` / `backend/tests/test_oilcard_big_linkage.py` for automatic oil-linkage initialization and legacy-amount guards on create/promote.

## Gotchas

The history tests and `test_project_native_drag_uses_complete_business_order` mutate the disposable schema and require the `disposable` fixture. Only creating a non-shell project (`create_project`) auto-enables special-fee oil linkage (when no legacy fee basis exists) and big-table oil linkage (when special-fee linkage is enabled and the warehouse has no legacy big-table oil amount; check `GET /api/m13/linkage?ym=YYYY-MM`). Promoting a placeholder (`promote_placeholder`) does **not** auto-enable linkage; instead it protects legacy warehouse oil by stripping initial `project_creation` big-table linkage or rejecting conflicting custom/historical bindings. Concrete-micro (`small`) projects are created via warehouse auto-recovery or API rather than the `+ 手工建档` modal. Use the row ID when names repeat; multiple normal projects sharing a normalized full name remain pending manual choice during notice and contract fetches. In `test_project_unknown_readback_refreshes_history_without_resubmission`, the PUT interception is removed before clicking **重读核对**; readback uses the list GET endpoint rather than a single-row GET.
