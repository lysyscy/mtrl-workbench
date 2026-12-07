# Oil-card invoices

## Sub-features

Register a manual amount, reconcile a lost reply, and add the invoice number to the saved row.

## How to get to it (user POV)

Open **油卡管理** at `/preview/oilcard`, select **充值与发票**, and open **手动增行** in the **发票** toolbar.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_oilcard_manual.py::test_manual_invoice_lost_reply_and_same_row_number`. Scope fields to the **手动增行** dialog and use **分配项目 1**, **分配账户 1**, and **登记已开金额**. Use `backend/tests/test_oilcard_invoices.py` and `backend/tests/test_oilcard_invoice_adjustments.py` for originals and amount rules. For the manual registration and same-row number update, see `backend/tests/test_oilcard_archive_delete.py::test_manual_invoice_idempotent_create_undo_and_add_ticket_on_same_row`.

## Gotchas

The test selects the first active account returned by `GET /api/m13/archives` without falling back if its project is absent from the non-shell project picker (single-account projects auto-select that account). Same-row numbering (**修改 → 修改手工登记 → 保存修改**) applies only to registered numberless manual rows and requires a real invoice date plus an 8- or 20-digit invoice number. After a lost reply, use **重读核对** and then choose **已核对，保留输入继续** to clear the lock (if the row exists, editing resumes normally; if the row is missing, **重试原登记** then appears to resend with the same `manual_request_id`).
