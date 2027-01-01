# i8 access

## Sub-features

Configure the active i8 server address (`/api/m14/settings`), switch between **浏览器已有会话** (`browser`, default per account in `sessionStorage`) and **工作台直连** (`http`) fetch modes via the shared `I8SessionProvider` and browser relay extension, inspect recent fetch/sync run summaries by source (`notices`, `settlement`, `inventory`, `contracts`, `warehouses`, `common-projects`), filter execution history (`/api/m02/fetch/records`, including `print` and `export_pdf` runs), and open per-run receipt modals (`I8FetchReceiptDialog` / `JcFetchReceipt`, shown for `notices`/`settlement`/`inventory`/`contracts`).

## How to get to it (user POV)

Open **i8 接入层** at `/preview/i8` (or `/preview/i8#execution-records` to jump directly to the expanded **执行记录** section). Select an i8 server and click **保存**, toggle **取数方式** between **工作台直连** and **浏览器已有会话** (direct mode stops this page’s automatic connection). Use the explicit disconnect control to close the server relay. Filter **执行记录** by **读取范围** (`50`/`100`/`200`) and **动作**, or click **查看明细** / **查看原因** on a run row.

## Driving it with Playwright/pytest

Run `apps/frontend/tests/test_i8_session.py::test_i8_records_first_read_failure_and_retry` to verify initial `/api/m02/fetch/records` failure recovery and retry on `/preview/i8`. Use the remaining tests in `apps/frontend/tests/test_i8_session.py` (`test_relay_stop_wins_over_server_side_connected`, `test_reload_recovers_selected_browser_but_explicit_disconnect_stays_off`, `test_browser_mode_survives_session_loss_for_the_same_account`, `test_browser_mode_without_connection_sends_nothing`, `test_http_mode_submit_keeps_scope_and_requires_kick_confirmation`) for browser-relay state transitions and HTTP kick-confirmation guards. Use `apps/frontend/tests/test_i8_fetch_entrypoints.py::test_settlement_fetch_entry_and_shared_report_dialog` for shared report-fetch dialog entry points.

## Gotchas

Ordinary disposable `/preview` runs with `i8_enabled=false`, omits `run_record`/`app_setting`/`app_setting_log` tables, and returns `403` for all `/api/m02/*` routes except `GET`/`HEAD` on `/api/m02/config`, `/api/m02/fetch/records`, and `/api/m02/browser/state`; browser tests verify session/relay/retry UI state via mocked routes or local readback without touching the real i8 server. Fetch mode defaults to **浏览器已有会话** (`browser`), where without the **工作台 i8 会话桥** browser extension installed, **连接浏览器会话** remains disabled and shows the extension warning banner; switching to **工作台直连** (`http`) hides the relay status, connect button, and extension warning banner.
