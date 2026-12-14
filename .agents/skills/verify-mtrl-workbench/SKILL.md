---
name: verify-mtrl-workbench
description: Verify mtrl-workbench through its registered local preview and isolated pytest entry points. Use for project, home todo, i8 access, notice association and statistics, debt ledger, payment flows, inventory adjustment, oil-card invoice, mechanical reconciliation, equipment ledger, process difference, settlement and extraction, monthly big table, special fees, contract subtables, rules configuration, and user management checks.
---

# Verify mtrl-workbench

Run from the repository root with its existing backend virtual environment. Select the path in the [feature map](features/README.md).

## Doctor

List previews and check the staged files from the checkout under test. Run the doc-ops check from the primary checkout, which owns the current run records.

~~~powershell
backend/.venv/Scripts/python.exe -B -X utf8 tools/dev/frontend_preview.py --list
backend/.venv/Scripts/python.exe -B -X utf8 tools/audit/doc_ops.py check --config tools/audit/doc-ops.config.json
backend/.venv/Scripts/python.exe -B -X utf8 tools/audit/directory_audit.py --root . --manifest tools/audit/directory-manifest.json --staged
~~~

For closeout verification, run the strict plan from the primary checkout.

~~~powershell
backend/.venv/Scripts/python.exe -B -X utf8 tools/audit/doc_ops.py closeout-plan --config tools/audit/doc-ops.config.json --strict
~~~

Exit 1 flags pending actions, blocked items, items for review, configured active runs, disk orphans, or an unverified remote ref; exit 2 flags diagnostics. Check `blocked` and `retained` for anything that needs to stay, and do not treat `closeout-plan` as a substitute for `frontend_preview.py --list`.

Before a browser test, confirm the registered owner, current worktree, loopback port, actual `/visual-version`, source commit, product-source digest, and disposable schema (`registered_preview()` in `tools/dev/frontend_preview_runtime.py` performs this HTTP and build-asset identity check for browser pytest). Also ensure Playwright's Chromium headless-shell binary matches the installed `playwright` package version in `backend/.venv` (after a Playwright dependency bump, missing binaries fail `preview_browser` fixture setup at `apps/frontend/tests/conftest.py` and require explicit authorization to run `backend/.venv/Scripts/python.exe -m playwright install chromium`). Follow the database identity checks in the [verification reference](../../../docs/guides/development-and-verification.md) and the `--source-env` workflow in the [preview guide](../../../docs/guides/frontend-preview.md). Pass an approved `--source-env` file (such as the primary checkout's `.env`, declaring both read-only source `DATABASE_URL` and a distinct dedicated `TEST_DATABASE_URL`): `frontend_preview.py --copy-source --disposable` takes a read-only snapshot into a disposable schema in `mtrl_workbench_test`, strips source credentials, blocks i8/printer calls, and never writes to the production database or restarts the production service. Stop at Doctor only if that `--source-env` or dedicated `TEST_DATABASE_URL` is missing or fails identity verification.

## Launch

Use [frontend_preview.py](../../../tools/dev/frontend_preview.py) and the [preview guide](../../../docs/guides/frontend-preview.md). Register a run via `tools/artifact_lifecycle.py register --group <name> --owner <owner> --kind evidence --reason <purpose> --development` (omit `--root`, which is fixed to the project artifact root; from a secondary worktree pass `--workspace <worktree-abs-path>` so preview ownership matches). Before starting a new instance, prepare its frontend build from the repository root using a fresh directory under the registered run's `work` folder (reusing an existing build directory fails).

~~~powershell
backend/.venv/Scripts/python.exe -B -X utf8 tools/dev/frontend_preview.py --run "$run" --prepare-build "$run/work/<fresh-build-dir>"
~~~

Start the instance with that same run, port `8065` by default (per the user's single-preview rule, stop any existing preview on `8065` via `frontend_preview.py --stop --port 8065` before launching or running `--print-command`; only use `8066`/`8067` when parallel previews are explicitly requested), and explicit `--source-env <approved-env> --copy-source --disposable` (see [preview guide](../../../docs/guides/frontend-preview.md)). When handing off a long-lived preview command to the user, generate the validated one-line command via `frontend_preview.py --print-command` with the same flags instead of assembling it by hand. The file must declare the read-only source `DATABASE_URL` and a distinct dedicated `TEST_DATABASE_URL`. The entry verifies effective identities before connecting. Use local writes only in the run's own disposable schema. External i8 and printer calls require separate authorization.

Fresh `--copy-source --disposable` previews enable automatic loopback sign-in (`preview-admin`) on the first `/preview` document navigation to the registered `127.0.0.1:<port>` host. API/asset requests do not trigger auto-login, existing ordinary user sessions are preserved, and explicit logout writes a 30-minute suppression cookie (`--existing` and `--browser-notice-check` still use explicit login). Anonymous browser checks must sign out before navigating (`open_page(..., authenticated=False)` handles this).

For database-backed pytest, use [backend_verify.py](../../../tools/dev/backend_verify.py) with the same isolation policy, required `--source-env <env>`, and repeatable `--test <path-relative-to-backend>`. It owns the temporary `backend_verify_` schema and allocates its pytest temp directory via `TemporaryDirectory`; verify both `cleanup_completed` and `temporary_cleanup_completed` in its output.

## Evidence

Run the feature's Playwright pytest node against its registered instance. Use `--junitxml <run>/reports/browser.xml` when a machine-readable result is needed (note that `--junitxml` controls only the XML path; screenshots and sidecar metadata are placed via `workspace_paths`, so report their actual paths). A node that calls `preview_screenshot(label)` also records an image, `identity_verified` flag, and metadata via `capture_preview()` in [frontend_capture.py](../../../tools/dev/frontend_capture.py). The browser fixture attempts a screenshot on failure. Use [frontend_layout.py](../../../tools/dev/frontend_layout.py) for layout measurements. Pass the verified owner run as `--preview-run` and the affected route as `--route` to the layout tool; it also verifies the temporary account's actual font scale (default `--scale 1.12`). Report the action, response, or persisted result you observed.

## Cleanup

Use `frontend_preview.py --stop --port <owned-port>` after checking the run's registration and owner (stopping by port can target another worktree's registration). A zero exit confirms the process and listening port exited; verify disposable schema cleanup separately in `reports/real_owner.json` (`stopped-disposable`) or `ISOLATION cleaned schema=...` logs. For stale residue after an abnormal exit, use `--prune --files-only` (registrations/runtime dirs only) or `--prune` (also prunes eligible test-DB schemas). Use [artifact_lifecycle.py](../../../tools/artifact_lifecycle.py) (`register`, `lease`, `close`) to manage or retain evidence under the [artifact lifecycle rules](../../../docs/guides/artifact-lifecycle.md). Confirm the owned preview exited and record any retained evidence and its release condition.

After approved worktree closeout, verify all five outcomes.

1. The local refs and any remote or tracking refs approved for deletion are absent.
2. Retired worktrees are absent from Git's worktree list and from disk. Named in-use worktrees remain registered.
3. The strict plan reports an empty `disk_orphans` list.
4. Retained evidence still exists at its recorded location and has a release condition.
5. The strict plan exits 0 with empty `actions` and `review` lists. Applying a fresh zero-action plan makes no changes.
