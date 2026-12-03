"""Verify the company rental read model through the normal API and Excel entry points."""
from decimal import Decimal
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest
from sqlalchemy import delete, select, text

from app.core.db import session_scope
from app.core.errors import MustReportError
from app.mod01_projects import deletion, repository as projects
from app.mod01_projects.models import Project
from app.mod06_proc import repository, workbench
from app.mod06_proc.models import ProcCompanyRentalHistory, ProcMechManual
from app.mod16_equipment.models import RentalLine, RentalMonth
from app.report_export import service as exports
from tests.test_equipment_ledger import add, request, resolve
from tests.test_equipment_ledger import client as client


def project(s, name):
    row = Project(warehouse_name=name, disp=name, name_full=name)
    s.add(row)
    s.flush()
    return row


def history(s, project_id, ym, amount):
    s.add(ProcCompanyRentalHistory(project_id=project_id, ym=ym, amount=Decimal(amount), audit_batch='isolated'))


def rental(s, ym, name, amount, *, project_id=None, custom=None, category='大型工机具', pending='none'):
    s.add(RentalLine(month=ym, project_name=name, project_id=project_id, project_custom=custom,
                     name='隔离设备', amount=None if amount is None else Decimal(amount),
                     category_label=category, pending_action_type=pending))


def cell_amount(value):
    return None if value is None else Decimal(str(value))


def test_rental_month_values_agree_across_reports_and_exports(client, monkeypatch, tmp_path):
    wh, other = '隔离内租仓', '隔离内租空仓'
    with session_scope() as s:
        pid = project(s, wh).id
        project(s, other)
        history(s, pid, '2026-09', '12.34')
        workbench.write(s, workbench.key('history', wh),
                        {'warehouse': wh, 'category_totals': {'company': '9999.00'},
                         'cumulative_at': {'2026-11': {'company': '9999.00'}}}, 0)
        for ym in ('2026-10', '2027-02'):
            s.add(ProcMechManual(warehouse_name=wh, ym=ym, mech_0=Decimal('999.99'), mech_1=Decimal('7.00')))
        s.add_all(RentalMonth(month=ym) for ym in ('2026-11', '2026-12', '2027-01'))
        s.flush()
        rental(s, '2026-11', wh, '20.11', project_id=pid, pending='transfer_attribution')
        rental(s, '2026-11', wh, '3.22', project_id=pid, category='周转材料')
        rental(s, '2026-11', wh, '6.78', custom='外部位置')
        rental(s, '2026-11', '外部位置', '0.01')
        rental(s, '2026-11', '外部零额', '0.00')
        rental(s, '2026-12', wh, None, project_id=pid)
        rental(s, '2027-01', wh, '0.00', project_id=pid)

    values = {'2026-09': ('12.34', '12.34', 'history'), '2026-10': (None, '12.34', 'history'),
              '2026-11': ('23.33', '35.67', 'equipment'), '2026-12': (None, '35.67', 'equipment'),
              '2027-01': ('0.00', '35.67', 'equipment'), '2027-02': ('0.00', '35.67', 'unopened')}
    screens = client.get('/api/m06/mech-screen').json()
    matrices = client.get('/api/m06/matrix').json()['matrices']
    assert set(matrices) == {wh}
    assert screens['manual_months'][wh] == ['2026-10', '2027-02']
    assert screens['effective_values'][wh]['2027-02']['mech_1'] == '7.00'
    monkeypatch.setattr(exports, 'EXPORT_ROOT', tmp_path)
    for ym, (monthly, cumulative, source) in values.items():
        page = client.get('/api/m06/workbench/page', params={'ym': ym}).json()
        row = next(row for row in page['company_rows'] if row['warehouse'] == wh)
        assert (row['values'][13], row['values'][8]) == (monthly, cumulative)
        assert next(row['values'][8] for row in page['company_rows'] if row['warehouse'] == other) == '0.00'
        alerts = page['company_rental_alerts']
        assert alerts['month_opened'] == (source == 'equipment')
        if ym == '2026-11':
            assert alerts == {'month_opened': True, 'pending_count': 1, 'pending_by_warehouse': {wh: 1},
                              'unlinked_positive': [{'name': '外部位置', 'amount': '6.79', 'line_count': 2}]}
        else:
            assert not alerts['pending_count'] and not alerts['unlinked_positive']
        assert screens['effective_values'][wh][ym]['mech_0'] == monthly
        assert cell_amount(screens['mech'][wh][ym][0]) == cell_amount(monthly)
        assert screens['mech_0_source'][wh][ym] == source
        response = client.get('/api/m06/workbench/export', params={'ym': ym, 'projects': json.dumps([wh])})
        assert response.status_code == 200, response.text if response.status_code != 200 else ''
        book = load_workbook(BytesIO(response.content), data_only=True)
        sheet = book.worksheets[0]
        assert (cell_amount(sheet['N6'].value), cell_amount(sheet['I6'].value)) == (cell_amount(monthly), Decimal(cumulative))
        assert (cell_amount(sheet['N7'].value), cell_amount(sheet['I7'].value)) == (cell_amount(monthly), Decimal(cumulative))
        book.close()
    for tab, mode in enumerate(('raw', 'adjusted')):
        assert {row['ym']: cell_amount(row['mech_0']) for row in matrices[wh][mode]} == {
            ym: cell_amount(monthly) for ym, (monthly, _, _) in values.items()}
        with session_scope() as s:
            path = exports.export_proc(s, [wh], tab, ym='2027-02')
        book = load_workbook(path, data_only=True)
        sheet = book['汇总表']
        assert {row[1].value: cell_amount(row[12].value) for row in sheet.iter_rows()
                if row[1].value in values} == {ym: cell_amount(monthly) for ym, (monthly, _, _) in values.items()}
        book.close()
    with session_scope() as s:
        full = workbench.state(s, '2026-11')
        assert full['company_rental_alerts']['pending_count'] == 1
        assert workbench.cumulative(s, wh, '2027-02')['company'] == '35.67'
        assert s.scalars(select(RentalMonth.month).order_by(RentalMonth.month)).all() == ['2026-11', '2026-12', '2027-01']


def test_live_rental_edits_transfer_and_undo_are_read_immediately(client):
    a, b = '调拨甲', '调拨乙'
    with session_scope() as s:
        a_id, b_id = project(s, a).id, project(s, b).id
    created = add(client, purchase_project_id=a_id, purchase_price='100.00')
    equipment_id = created['equipment'][0]['id']
    line = created['rental_line_ids'][0]
    resolve(client, line, 'this_month')
    request(client, 'GET', '/rental?month=2026-12')

    def values(ym, warehouse):
        page = client.get('/api/m06/workbench/page', params={'ym': ym}).json()
        row = next(row for row in page['company_rows'] if row['warehouse'] == warehouse)
        return row['values'][13], row['values'][8]

    before = client.get('/api/m06/mech-screen').json()['effective_signatures'][a]['2026-11']
    assert values('2026-12', a) == ('5.00', '10.00')
    request(client, 'PATCH', f'/rental/lines/{line}', {'custom_unit_price': '12.34', 'quantity': '2'})
    assert values('2026-11', a) == ('24.68', '24.68')
    assert values('2026-12', a) == ('24.68', '49.36')
    assert client.get('/api/m06/mech-screen').json()['effective_signatures'][a]['2026-11'] == before
    result = request(client, 'POST', '/transfers', {'equipment_ids': [equipment_id], 'to_project_id': b_id,
                                                    'transfer_date': '2026-11-24'})
    assert values('2026-11', a) == ('24.68', '24.68')
    resolve(client, result['rental_line_ids'][0], 'to_project')
    assert values('2026-12', a) == (None, '0.00')
    assert values('2026-12', b) == ('24.68', '49.36')
    request(client, 'DELETE', f"/transfers/{result['transfers'][0]['id']}")
    assert values('2026-12', a) == ('24.68', '49.36')
    assert values('2026-12', b) == (None, '0.00')


def test_write_guards_month_project_removal_and_warehouse_promotion(client):
    wh = '未建仓-联动测试'
    with session_scope() as s:
        linked, historical = project(s, wh), project(s, '核定历史仓')
        pid, history_id = linked.id, historical.id
        equipment_only = project(s, '仅设备仓').id
        history(s, pid, '2026-10', '8.00')
        history(s, history_id, '2026-10', '0.00')
        s.add(RentalMonth(month='2026-11'))
        s.flush()
        rental(s, '2026-11', wh, '0.00', project_id=pid)
        rental(s, '2026-11', '仅设备仓', None, project_id=equipment_only)
        repository.save_mech(s, ym='2026-11', warehouse=wh, values={'mech_1': '1.00'})
    for path in ('/api/m06/mech-cell', '/api/m06/workbench/internal-save'):
        response = client.post(path, json={'warehouse': wh, 'ym': '2026-11', 'values': {'mech_0': '2', 'mech_1': '99'}})
        assert not response.json().get('ok') and '只读' in response.text
    assert client.post('/api/m06/mech-cell', json={
        'warehouse': wh, 'ym': '2026-11', 'values': {'mech_2': '2', 'mech_3': '3', 'mech_4': '4', 'mech_5': '5'}
    }).json()['ok']
    with session_scope() as s:
        state = workbench.effective(s, wh, '2026-11')
        assert state['values']['mech_1'] == '1.00'
        for save in (lambda: repository.save_mech(s, ym='2026-11', warehouse=wh, values={'mech_0': None}),
                     lambda: workbench.source_manual(s, {'warehouse': wh, 'ym': '2026-11',
                                                         'columns': ['mech_0', 'mech_2']})):
            with pytest.raises(MustReportError, match='只读'):
                save()
        for name, ym in ((wh, '2026-11'), ('核定历史仓', '2026-10')):
            with pytest.raises(MustReportError, match='核定记录或设备租赁明细'):
                workbench.empty_month_remove(s, {'warehouse': name, 'ym': ym, 'confirmed': True})
        for key, table in ((equipment_only, 'm16_rental_lines'), (history_id, 'proc_company_rental_history')):
            result = deletion.impact(s, key)
            assert any(group['table'] == table and group['count'] for group in result['groups'])
            with pytest.raises(MustReportError, match='不能删除'):
                deletion.delete_project(s, key)
        projects.promote_placeholder(s, s.get(Project, pid), '新仓库键')
        assert workbench.effective(s, '新仓库键', '2026-10')['values']['mech_0'] == '8.00'
        assert workbench.effective(s, '新仓库键', '2026-11')['values']['mech_0'] == '0.00'
        assert workbench.cumulative(s, '新仓库键', '2026-11')['company'] == '8.00'


def test_backfill_cli_dry_run_apply_retry_and_conflict(tmp_path):
    root = Path(__file__).resolve().parents[2]
    tool = root / 'tools/mut/backfill_company_rental_history.py'
    source_env = tmp_path / 'isolated.env'
    source_env.touch()
    path = tmp_path / 'input.json'
    approved = os.environ.get('MTRL_COMPANY_RENTAL_APPROVED')
    if approved:
        path = Path(approved)
        entries = json.loads(path.read_text(encoding='utf-8'))
    else:
        entries = [dict(project_id=987654, ym='2026-10', amount='0.00', audit_batch='isolated')]
        path.write_text(json.dumps(entries), encoding='utf-8')
    project_ids = {entry['project_id'] for entry in entries}
    with session_scope() as s:
        assert s.scalar(text('SELECT current_schema()')).startswith('backend_verify_')
        s.add_all(Project(id=pid, warehouse_name=f'回填测试-{pid}') for pid in project_ids)

    def run(*args, input_file=path):
        return subprocess.run([sys.executable, '-B', '-X', 'utf8', str(tool), '--input', str(input_file),
                               '--source-env', str(source_env), *args],
                              cwd=root, capture_output=True, encoding='utf-8', check=False)

    try:
        result = run()
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {'mode': 'dry-run', 'new': len(entries), 'unchanged': 0,
            'total': format(sum((Decimal(entry['amount']) for entry in entries), Decimal(0)), '.2f')}
        with session_scope() as s:
            assert not s.scalars(select(ProcCompanyRentalHistory)).all()
        first, second = run('--apply'), run('--apply')
        assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
        assert json.loads(first.stdout)['new'] == len(entries)
        assert json.loads(second.stdout)['unchanged'] == len(entries)
        conflict = tmp_path / 'conflict.json'
        conflict.write_text(json.dumps([dict(entries[0], amount='999999.99'),
                                        dict(entries[0], ym='2020-01')]), encoding='utf-8')
        result = run('--apply', input_file=conflict)
        assert result.returncode == 1 and '金额冲突' in result.stderr
        with session_scope() as s:
            saved = {(row.project_id, row.ym): row.amount for row in s.scalars(select(ProcCompanyRentalHistory))}
            assert saved == {(entry['project_id'], entry['ym']): Decimal(entry['amount']) for entry in entries}
    finally:
        with session_scope() as s:
            s.execute(delete(ProcCompanyRentalHistory).where(ProcCompanyRentalHistory.project_id.in_(project_ids)))
            s.execute(delete(Project).where(Project.id.in_(project_ids)))
