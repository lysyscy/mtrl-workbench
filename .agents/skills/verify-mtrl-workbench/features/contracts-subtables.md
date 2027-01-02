# Contracts and subtables

## Sub-features

Single-cell on-demand edit procurement contracts (`ReadModeCell` for inline text/date/payment-term cells; `ContractPaymentMethod` for `payment_method`), select rows with native checkboxes, open supplier-invoice (**供应商发票子表** / **历史未结金额**) / trade-invoice / payment subtable modals (110% warnings apply only to supplier and trade invoices, excluding **历史未结金额**), add and delete supplier/trade invoices and manual payments with `request_id` idempotent recovery (`/api/m11/subtable-operation?request_id=...`), follow **已关联通知书** links from the payment subtable and manage associations in [付款通知书](notice-association.md), scroll long invoice tables to the last row, and export standard/print workbooks.

## How to get to it (user POV)

Open **集采台账** at `/preview/contracts`. Click or focus-and-Enter a contract text/date/payment-term cell to edit (Enter or blur saves, Esc cancels; pressing Enter on empty `arch_no` fills the suggested number; picking a valid return date auto-commits and pointer-clicking opens the native date picker; `ContractPaymentMethod` saves on option change and closes without saving on blur; remarks support double-click full-text editing). Open supplier-invoice or payment subtables from the **子表** button next to the amount cell; for trade-company invoices, click **显示贸易公司列** in the toolbar, then **子表** on a row with a trade company.

When included contracts disappear from an i8 fetch (`missingCount > 0`), the alert banner exposes **只看 i8 已消失** (clicking it clears the tag filter to review all `missing_in_i8` rows and their subtables). `backend/tests/test_acc_jc_fetch_orch.py::test_missing_contract_scope_history_and_preserved_subtables` covers retention.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_invoices.py::test_all_three_real_contract_subtables_open_with_trade_columns_shown` to verify all three subtables against live detail APIs with trade columns enabled. Run `apps/frontend/tests/test_invoices.py::test_long_supplier_invoice_pane_reaches_last_row` to verify virtualization, sticky header/totals, close button, and first/last-row reachability across viewports on a 1,000-row supplier invoice list (modal height is bounded by `.business-modal` pane styles). Run `apps/frontend/tests/test_invoices.py::test_actual_manual_payment_add_delete_roundtrip` for live payment subtable add/retry/delete persistence, `apps/frontend/tests/test_contracts.py::test_real_contract_inline_typing_and_readback_keep_next_input_stable` for inline focus stability and overlapping next-cell draft retention, `apps/frontend/tests/test_contracts.py::test_real_contract_field_bad_receipt_locks_until_readback` / `test_contract_known_field_failure_retries_or_discards_in_the_cell` for save-queue failure and recovery, and `apps/frontend/tests/test_contract_export.py` for standard and print exports. Use `backend/tests/test_acc_jc_subtable_idempotency.py` and `apps/frontend/tests/unit/write-recovery.property.test.mjs` for recovery guarantees.

## Gotchas

`test_long_supplier_invoice_pane_reaches_last_row` injects 1,000 rows on the live `/preview/contracts` route; both `test_actual_manual_payment_add_delete_roundtrip` and `test_real_contract_inline_typing_and_readback_keep_next_input_stable` write real records inside the disposable schema and require `disposable`. `contract_sample()` picks the first uniquely labeled contract from `GET /api/m11/list`, whereas the page defaults to **纳入台账**, so non-included samples require switching the status filter.
