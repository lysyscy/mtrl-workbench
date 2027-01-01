# Inventory adjustment

## Sub-features

Find an inventory row, check recomputed amounts, save an adjustment, and revoke it.

## How to get to it (user POV)

Open **库存单据与调整单** at `/preview/inventory`. Choose the inventory period and filter to the material before selecting **办理调整** (or **查看 / 调整** on already-adjusted rows).

If an adjusted row disappears from i8, it still counts toward totals. Choose **只看 i8 已消失行**, then **i8已消失 · 核对**. `backend/tests/test_acc_inv_fetch.py::test_重抓不动调整单且消失的有调整行被保留` covers retention and reappearance.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_inventory.py::test_actual_inventory_adjustment_save_readback_and_revoke`. Select **全部**, filter the **物料** column with **仅筛选此项**, and locate the row in `.inventory-grid`. Change quantity and both unit prices, override the amount and check the recalculated unit price, then update **调整后物料性质** and the required remark. Save and read back the adjustment alongside original values and `c5` classification. Choose **撤销调整单…** and **确认撤销调整单**, then check that the original row is restored and its adjustment is gone. Use `backend/tests/test_inventory_adjustment_values.py` for field/amount rules and `backend/tests/test_invariant_counterexamples.py` for exact decimal-string money serialization.

## Gotchas

The test needs an unadjusted row with positive quantity in the disposable preview; select **全部** if the default inventory period hides it. Adjustment list and save receipts serialize `before_amount` and `amount` as 2-decimal strings (`_money()`) to avoid `float` rounding loss on large `numeric(18,2)` values. Uncertain save replies require **重读核对** followed by **已核对，继续编辑** to unlock editing. Monthly fetch (**按月抓取…**, or **核对抓取…** when a fetch is pending) mounts `I8ReportFetch` directly (`inventory-fetch.tsx` was retired).
