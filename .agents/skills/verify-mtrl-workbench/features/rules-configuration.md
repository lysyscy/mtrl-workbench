# Rules configuration

## Sub-features

Manage fetch-exclusion rules across two business tabs—**付款通知书** (`/api/m14/rules`) and **集采台账** (`/api/m14/jc-ignore`)—search across both rule sets with jump-to-row highlighting, create/edit/delete rules with anonymous write protection, and recover from uncertain rule-creation replies without duplicate resubmission.

## How to get to it (user POV)

Open **规则配置** at `/preview/rules`. Switch between **付款通知书** and **集采台账**, use **搜索全部规则** to locate a rule across both tabs, or click **增加规则**, **编辑**, and **删除** in **付款通知书** (**新增剔除规则** and **删除** in **集采台账**).

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_rules.py::test_actual_rules_and_anonymous_write_protection` to verify live rule listing and that anonymous sessions cannot mutate `/api/m14/rules` or `/api/m14/jc-ignore`. Run `apps/frontend/tests/test_rules.py::test_procurement_rule_create_search_filter_delete` for **集采台账** rule CRUD and cross-tab search, `test_actual_rule_edit_preserves_notice_exclusion_flags` for non-recompute edit guarantees, and `test_actual_rule_add_lost_response_never_resubmits` / `test_rejected_rule_stays_editable_and_confirmed_rule_retries_only_the_read` for uncertain-add recovery.

## Gotchas

Rule edits and deletions apply only to future first-time fetches and never recompute exclusion flags on existing notices. Deleting the last notice-exclusion rule falls back to factory defaults (**出厂默认**). Write tests in `apps/frontend/tests/test_rules.py` mutate the disposable preview schema and require `disposable`.
