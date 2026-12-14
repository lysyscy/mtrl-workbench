# User management

## Sub-features

List active, disabled, and soft-deleted accounts (`/api/m15/users`), enforce admin vs ordinary-user/anonymous controls, create accounts, update passwords and per-account i8 bindings, view plaintext passwords (admin only), enable/disable/soft-delete/restore accounts with last-admin protection, transfer admin role, and persist per-account appearance preferences.

## How to get to it (user POV)

Open **用户管理** at `/preview/users`. Admins can use **+ 新增账号**, **转让管理员**, and per-row **改密** / **看密码** / **停用** / **启用** / **删除** / **恢复**; ordinary users can only change their own password and i8 binding on their own row. Account appearance preferences (**外观与字号**) live in the top-right account menu.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_users.py::test_real_users_counts_and_anonymous_controls` to verify live account counts (`在用` / `停用` / `已删除`) and disabled admin/write controls for anonymous sessions. Run `apps/frontend/tests/test_users.py::test_actual_appearance_persists_and_keeps_other_account` to verify per-account theme/scale persistence without affecting other accounts.

## Gotchas

The last active admin cannot be disabled or deleted until admin privileges are transferred via **转让管理员**. Deleting an account is a soft delete that preserves audit history and supports **恢复**; clearing an account's **新密码** in **改密** saves an empty password, whereas leaving **i8 密码** blank keeps the existing i8 password unless **i8 账号** is cleared.
