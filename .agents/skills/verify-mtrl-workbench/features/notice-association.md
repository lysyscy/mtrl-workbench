# Notice association

## Sub-features

Edit a supplier, choose a contract, confirm association, rebind or remove an existing association, and block auto-rebind after manual unlink.

## How to get to it (user POV)

Open `/preview/notices?notice=<id>` for a procurement notice. Open **供应商与合同关联** for its row and choose **下一步：选择合同** (already-linked rows open directly on step 2; revoked or excluded rows still allow viewing and unlinking).

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_notice_association.py::test_real_two_step_association_and_uncertain_hint`. Open `[data-contract-notice="<id>"]`, scope to the named dialog, and select a radio in `.contract-candidates`. Check API readback after **确认关联**. Use `backend/tests/test_notice_association.py` for matching/save rules and `backend/tests/test_jc_link_recommendations.py` for invoice combination recommendations.

## Gotchas

The browser test needs an active, unlinked 集采 notice with a candidate contract whose supplier is nonempty and differs from the notice's current supplier. After manual unlinking, the saved supplier remains and automatic re-linking is blocked until manually re-linked. An uncertain result requires **重读核对** before another write. Batch auto-link (`POST /api/m11/auto-link-preview` and `/api/m11/auto-link`) returns `403` in ordinary disposable `/preview`; verify receipt validation (including numberless manual contracts) via `apps/frontend/tests/unit/notice-selection.property.test.mjs`.
