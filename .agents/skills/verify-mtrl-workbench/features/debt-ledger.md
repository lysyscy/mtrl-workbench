# Debt ledger

## Sub-features

Review company and per-project debt overviews, inspect lazy-loaded supplier breakdown popovers for company and project totals, edit historical auxiliary-material and mechanical monthly settlement/payment cells with next-draft preservation and lost-receipt lock/reload recovery, and export both the per-supplier debt workbook and the three-sheet monthly ledger workbook (`辅材`, `机械`, `特殊费用月报表`).

## How to get to it (user POV)

Open **欠款台账** at `/preview/debt`. Click company or per-project debt totals in the overview cards to open lazy supplier popovers, pick a project via **选择项目** to edit historical monthly rows in **辅材欠款台账** / **机械欠款台账**, or use **按供应商导出…** / **逐月台账导出…** to download Excel workbooks.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_ledger.py::test_supplier_popovers_are_lazy_and_match_company_and_project_totals` to verify lazy `/api/m05/debt/suppliers` loading and company/project total parity. Run `apps/frontend/tests/test_ledger.py::test_mechanical_history_edit_and_supplier_export` for editable mechanical history months, `/api/m05/ledger` readback, and **按供应商导出…** workbook download and remembered project selection. Run `apps/frontend/tests/test_ledger.py::test_actual_ledger_edit_keeps_next_draft_and_reads_back` and `apps/frontend/tests/test_ledger.py::test_actual_ledger_lost_write_receipt_cannot_resubmit` for consecutive cell editing and lost-receipt lock/reload recovery. Use `apps/frontend/tests/test_debt_loading.py` for debt overview card read lanes and failure isolation, `apps/frontend/tests/test_ledger_layout.py` for ledger layout, normal-month remark save, and split-page unsaved-edit guards (see [Payment flows](payment-flows.md) for `/preview/ledger`), and `apps/frontend/tests/test_export_dialogs.py::test_real_ledger_export_scope_is_independent_and_downloads` for the **逐月台账导出…** three-sheet workbook.

## Gotchas

Write nodes (`test_actual_ledger_edit_keeps_next_draft_and_reads_back`, `test_actual_ledger_lost_write_receipt_cannot_resubmit`, `test_mechanical_history_edit_and_supplier_export`) mutate `/api/m05/history/save` in the disposable preview schema and require `disposable`. Supplier popovers must not fire `/api/m05/debt/suppliers` on initial page load; `test_supplier_popovers_are_lazy_and_match_company_and_project_totals` runs read-only without `disposable`.
