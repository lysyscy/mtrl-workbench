# Contracts and subtables

## Sub-features

Inline-edit procurement contracts, open supplier-invoice / trade-invoice / payment subtable modals, add and delete manual payments with idempotent request recovery, and scroll long invoice tables to the last row.

## How to get to it (user POV)

Open **集采台账** at `/preview/contracts`. Edit contract fields inline, or open the invoice or payment subtable modal from a contract's amount cell.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_invoices.py::test_long_supplier_invoice_pane_reaches_last_row` to verify bounded modal height, virtualization, sticky header/totals, close button, and last-row reachability on a 1,000-row supplier invoice list. Run `apps/frontend/tests/test_invoices.py::test_actual_manual_payment_add_delete_roundtrip` for live payment subtable add/retry/delete persistence, and `apps/frontend/tests/test_contracts.py::test_real_contract_inline_typing_and_readback_keep_next_input_stable` for inline contract edits. Use `backend/tests/test_acc_jc_subtable_idempotency.py` and `apps/frontend/tests/unit/write-recovery.property.test.mjs` for recovery guarantees.

## Gotchas

`test_long_supplier_invoice_pane_reaches_last_row` injects 1,000 rows on the live `/preview/contracts` route; both `test_actual_manual_payment_add_delete_roundtrip` and `test_real_contract_inline_typing_and_readback_keep_next_input_stable` write real records inside the disposable schema and require `disposable`.
