# User management

## Sub-features

List active, disabled, and soft-deleted accounts (`/api/m15/users`), enforce admin vs ordinary-user/anonymous controls, create accounts, update passwords and per-account i8 bindings, view plaintext passwords (admin only), enable/disable/soft-delete/restore accounts with last-admin protection, transfer admin role, and persist per-account appearance preferences.

## How to get to it (user POV)

Open **用户管理** at `/preview/users`. Admins can use **新增账号**, **转让管理员**, and per-row **改密** / **看密码** / **停用** / **启用** / **删除** (**删除** is hidden on the signed-in user’s own row, and `已删除` rows show **恢复** only); ordinary users can only change their own password and i8 binding on their own row. Account appearance preferences (**外观与字号**) live in the top-right account menu.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_users.py::test_real_users_counts_and_anonymous_controls` to verify `.users-block` rendering, `counts.total >= len(users)`, disabled **新增账号**, and HTTP `401` on anonymous `POST /api/m15/actions/create`. Run `apps/frontend/tests/test_users.py::test_actual_appearance_persists_and_keeps_other_account` to verify per-account `ui_scale` persistence across the 4 scale radios (while the sole theme `精工深墨松绿` remains unchanged) without affecting other accounts.

## Gotchas

The last active admin cannot be disabled or deleted until admin privileges are transferred via **转让管理员**. Deleting an account is a soft delete that preserves audit history and supports **恢复**; **改密** submits two sequential POSTs (`/api/m15/actions/password` then `/api/m15/actions/i8`) and always sends the **新密码** field (initialized blank), so leaving **新密码** blank clears the system password, whereas leaving **i8 密码** blank keeps the existing i8 password unless **i8 账号** is cleared.
