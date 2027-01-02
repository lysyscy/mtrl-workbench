# Oil-card invoices

## Sub-features

Register a manual amount, reconcile a lost reply (including recovery after switching tabs within the oil-card page), add the invoice number to the saved row, edit recharge ledger dates, and verify archive/linkage behavior.

## How to get to it (user POV)

Open **油卡管理** at `/preview/oilcard` (defaults to **油卡工作台**), switch to **发票明细**, and click **手动增行**. Recharge dates (text and calendar picker) live under **充值流水**, and account/card archive and oil-linkage controls live in their workspace tabs.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_oilcard_manual.py::test_manual_invoice_lost_reply_and_same_row_number`. Scope fields to the **手动增行** dialog and use **分配项目 1**, **分配账户 1**, and **登记已开金额**. Use `apps/frontend/tests/test_oilcard_manual.py` for recharge date entry (requires a visible recharge or adjustment row), `apps/frontend/tests/test_contract_oilcard_read_lanes.py` for workbench tabs/keyboard navigation, `apps/frontend/tests/test_shared_controls.py` for archive drag-lock and transfer/manual-invoice calendar behavior, and `apps/frontend/tests/unit/oilcard-invoices.test.mjs` for `OilManualRegistration` recovery rules. Use `backend/tests/test_oilcard_invoices.py` (including `test_historical_manual_invoice_and_boundary_transfer_keep_original_facts`), `backend/tests/test_oilcard_fee_linkage.py`, and `backend/tests/test_oilcard_big_linkage.py` for originals, manual invoices, and linkage projections.

## Gotchas

The test selects the first active account returned by `GET /api/m13/archives` without falling back if its project is absent from the non-shell project picker (single-account projects auto-select that account). Same-row numbering (**修改 → 修改手工登记 → 保存修改**) applies only to registered numberless manual rows and requires a real invoice date plus an 8- or 20-digit invoice number when supplying `invoice_no`. After a lost reply, if you switched tabs click **核对保存结果** to return to **发票明细**, then use **重读核对** and choose **已核对，保留输入继续** to clear the lock (if the row exists, editing resumes normally; **重试原登记** appears only when an initial create had an uncertain reply, readback confirms the row is missing, the user confirmed readback, and the request remains retryable with the same `request_id` (stored/returned as `manual_request_id` in the read model)).
