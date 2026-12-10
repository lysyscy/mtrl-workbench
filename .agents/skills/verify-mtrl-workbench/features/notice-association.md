# Notice association and statistics

## Sub-features

Edit a supplier, choose a contract, confirm association, rebind or remove an existing association, block auto-rebind after manual unlink, toggle statistics columns with manual approval-amount overrides (`ReadModeCell`), and verify procurement over-settlement/missing-settlement payment warnings.

## How to get to it (user POV)

Open `/preview/notices?notice=<id>` for a procurement notice. Open **供应商与合同关联** for its row and choose **下一步：选择合同** (already-linked rows open directly on step 2; revoked, excluded, or changed-to-non-procurement rows still allow viewing and unlinking when an existing contract association is present). Toggle **显示统计列** in the toolbar to inspect read-only statistics columns, open **调整统计口径** to edit statistics overrides, edit manual **审批金额** inline (`ReadModeCell`, available regardless of the toggle), or open payment execution to review over-settlement warnings.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_notice_association.py::test_real_two_step_association_and_uncertain_hint`. Open `[data-contract-notice="<id>"]`, scope to the named dialog, and select a radio in `.contract-candidates`. Check API readback after **确认关联**. Run `apps/frontend/tests/test_notice_statistics.py::test_notice_statistics_disclosure_and_manual_approval_widths` and `test_notice_contract_warning_allows_real_payment` for statistics columns, manual approval widths, and procurement over-settlement warnings. Use `backend/tests/test_notice_association.py` for two-step draft/authority/unlink rules, `backend/tests/test_jc_auto_link.py` for batch auto-link rules, `backend/tests/test_acc_sup_match.py` for supplier fuzzy matching, `backend/tests/test_jc_payment_context.py` for over-settlement checks, and `backend/tests/test_jc_link_recommendations.py` for invoice combination recommendations.

## Gotchas

The association browser test needs an active, unlinked 集采 notice with a candidate contract whose supplier is nonempty and differs from the notice's current supplier; it triggers **重读核对** by dropping the reply on **记住供应商，稍后关联** before confirming association and unlinking. After manual unlinking, the saved supplier remains and automatic re-linking is blocked until manually re-linked. An uncertain result requires **重读核对** before another write. Batch auto-link (`POST /api/m11/auto-link-preview` and `/api/m11/auto-link`) returns `403` in ordinary disposable `/preview`; verify receipt validation (including numberless manual contracts) via `apps/frontend/tests/unit/notice-selection.property.test.mjs`.
