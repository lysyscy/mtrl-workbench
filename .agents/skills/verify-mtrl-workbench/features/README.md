# Feature verification map

| Feature | React route | Browser pytest |
|---|---|---|
| [Projects](projects.md) | `/projects` | `test_project_history.py` |
| [Home todos](home-todos.md) | `/` | `test_home.py` |
| [i8 access](i8-access.md) | `/i8` | `test_i8_session.py`, `test_i8_fetch_entrypoints.py` |
| [Notice association and statistics](notice-association.md) | `/notices?notice=<id>` | `test_notice_association.py`, `test_notice_statistics.py` |
| [Debt ledger](debt-ledger.md) | `/debt` | `test_ledger.py`, `test_debt_loading.py`, `test_ledger_layout.py` |
| [Payment flows](payment-flows.md) | `/ledger` | `test_ledger_layout.py` |
| [Inventory adjustment](inventory-adjustment.md) | `/inventory` | `test_inventory.py` |
| [Oil-card invoices](oilcard-invoices.md) | `/oilcard` | `test_oilcard_manual.py` |
| [Mechanical reconciliation](mechanical-reconciliation.md) | `/mechanical` | `test_mechanical_reports.py`, `test_mechanical_details.py` |
| [Equipment ledger](equipment-ledger.md) | `/equipment` | `test_equipment_ui.py` |
| [Process differences](process-differences.md) | `/process` | `test_process.py` |
| [Settlement and extraction](settlement-extraction.md) | `/settlement` | `test_settlement.py` |
| [Monthly big table](monthly-big-table.md) | `/big` | `test_big.py` |
| [Special fees](special-fees.md) | `/fees` | `test_fees.py`, `test_fee_items.py` |
| [Contracts and subtables](contracts-subtables.md) | `/contracts` | `test_invoices.py`, `test_contracts.py`, `test_contract_export.py` |
| [Rules configuration](rules-configuration.md) | `/rules` | `test_rules.py` |
| [User management](user-management.md) | `/users` | `test_users.py` |

The registered preview serves these routes under `/preview`. From the repo root, use `backend/.venv/Scripts/python.exe -B -X utf8 -m pytest -c backend/pytest.ini -p no:cacheprovider --basetemp <unique-temp-dir> apps/frontend/tests/<file>::<node>`. The fixtures attach to the current worktree's verified preview. Follow [the skill](../SKILL.md) for isolation, evidence, and cleanup.
