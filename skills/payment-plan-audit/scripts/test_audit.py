"""Small offline checks; no workbench database or source workbook writes."""
from hashlib import sha256
import json
import os
import subprocess
import sys
from pathlib import Path
from xml.dom.minidom import parseString
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import PatternFill
import pytest
from sqlalchemy import create_engine, text

from audit import compare, load_method_history, read_plan
from annotate import META, RULE, INFO_RULE, annotate, instructions
from projects import context
from methods import load_approved
from snapshot import configure, validate

configure(Path(__file__).resolve().parents[3])
from app.mod03_notice.plan_audit_methods import apply_changes  # noqa: E402


@pytest.fixture
def inputs(tmp_path):
    source = tmp_path/'source.xlsx'
    wb = Workbook()
    ws = wb.active
    ws.title = '材机付款计划明细'
    ws.append(['测试甲项目付款计划'])
    ws.append(['单据号', '该流程金额', '本月预付款金额', '收款单位', '付款方式'])
    for row in [('A', 100, 10, '单位甲', '电汇'), ('B', 100, 90, '单位乙', '银承'),
                ('C', 100, 10, '单位丙', '供应链'), ('C', 100, 20, '单位丙', '供应链'),
                ('', 100, 5, '缺号', '现汇'), ('D', None, 5, '缺金额', '现汇'),
                ('E', 100, 5, '待定', '现金'), ('X', 100, 5, '未知', '现汇')]:
        ws.append(row)
    ws.append(['合计', 700, 150])
    ws['L4'] = '人工付款附注'
    ws['D4'].fill = PatternFill('solid', fgColor='FFCC00')
    ws.conditional_formatting.add('D4', CellIsRule(operator='greaterThan', formula=['500'],
                                                 fill=PatternFill('solid', fgColor='00AA00')))
    wb.create_sheet('其他')['A1'] = '=1+2'
    wb.save(source)
    notices = [dict(id=i, bill_no=doc, approved='100.00', paid='20.00',
                    ownership_id=1, project_name='系统甲', payee='系统单位',
                    planned_pay_method='', excluded=False, i8_revoked=False, jc_contract=None)
               for i, doc in enumerate('ABCDE', 1)]
    snapshot = dict(schema=1, complete=True, captured_at='2026-10-15T10:00:00+08:00',
                    scope='测试完整范围', database_fingerprint='offline', method_column_available=True,
                    notices=notices, projects=[dict(id=1, disp='测试甲', warehouse_name='测试甲仓库', name_full='')])
    return source, snapshot


def test_original_read_audit_and_method_candidates(inputs, tmp_path):
    source, snapshot = inputs
    before = source.read_bytes()
    plan = read_plan(source, '2026-10')
    preview = compare(plan, snapshot)
    assert len(plan['rows']) == 8
    assert len(plan['structures']) == 11
    assert [r['audit_result'] for r in plan['rows']] == [
        '完全匹配', '超过未付', '重复上报', '重复上报', '无单据号', '输入待核对', '完全匹配', '单据号查不到']
    assert [c['bill_no'] for c in preview['changes']] == ['A', 'E']
    assert preview['changes'][0]['new'] == '现汇'
    assert plan['rows'][1]['pay_method_raw'] == '银承'
    assert plan['rows'][1]['pay_method'] == '银行承兑'
    assert not plan['source_warnings']
    assert source.read_bytes() == before


def test_flow_amount_difference_marks_workbook_and_suggests_candidate_notice(inputs):
    source, snapshot = inputs
    wb = load_workbook(source)
    ws = wb['材机付款计划明细']
    ws['B3'] = 99
    ws['B11'] = 699
    wb.save(source)
    wb.close()
    snapshot['notices'].append(dict(
        id=99, bill_no='FKTZS_RIGHT_99', approved='99.00', paid='0.00',
        ownership_id=1, project_name='系统甲', payee='单位甲',
        planned_pay_method='', excluded=False, i8_revoked=False, jc_contract=None,
    ))

    plan = read_plan(source, '2026-10')
    preview = compare(plan, snapshot)
    notes, targets, _ = instructions(plan)
    assert plan['rows'][0]['audit_result'] == '金额不符'
    assert '流程金额99元与系统审批100元不符' in notes[3]
    assert '疑似正确单号：FKTZS_RIGHT_99' in notes[3]
    assert 'B3' in targets
    assert '剩余未付80元' in notes[4]
    assert '超付10元' in notes[4]
    assert 'C4' in targets
    assert [c['bill_no'] for c in preview['changes']] == ['E']


def test_blank_methods_use_only_matching_effective_history_and_keep_source_blank(inputs, tmp_path, monkeypatch):
    source, snapshot = inputs
    wb = load_workbook(source)
    wb.active['E3'] = None
    wb.active['E4'] = '未知'
    wb.active['E5'] = '=1+1'
    wb.active['E6'] = None
    wb.save(source)
    wb.close()
    plan = read_plan(source, '2026-10')

    def flow(method, day, project=1, payee=' 单位甲 ', status='effective'):
        return dict(status=status, payee=payee, pay_method=method, pay_date=day, project_id=project)

    rows = [flow('电汇', '2026-08-10'), flow('现汇', '2026-09-10'),
            flow('银承', '2026-08-09', project=2),
            flow('其他', '2026-09-30', status='revoked'),
            flow('供应链', '2026-09-29', payee='单位甲分公司')]
    calls = []
    def fetch(path, **kwargs):
        calls.append(path)
        return dict(year_month='', status='effective', paginated=False, rows=rows)

    monkeypatch.setattr('remote.call', fetch)
    assert load_method_history(plan, offline=True)[0] == '离线复核未查付款流水'
    assert not calls
    preview = compare(plan, snapshot, method_history=load_method_history(plan))
    assert calls == ['/api/m05/flows?year_month=&status=effective']
    assert all(change['source_row'] != 3 for change in preview['changes'])
    annotate(plan, tmp_path / 'backups')
    wb = load_workbook(source)
    try:
        sheet = wb.active
        assert sheet['E3'].value is None
        assert sheet['M3'].value == '付款方式待确认，历史候选：本项目现汇（2026-09-10）；其他项目银行承兑（2026-08-09）'
        assert '方式“未知”待确认' in sheet['M4'].value
        assert '历史候选' not in sheet['M5'].value
        assert sheet['E5'].value == '=1+1'
        assert '未查到同收款单位有明确方式的有效流水' in sheet['M6'].value
    finally:
        wb.close()

    def unavailable(*args, **kwargs):
        raise ValueError('offline')

    monkeypatch.setattr('remote.call', unavailable)
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot, method_history=load_method_history(plan))
    assert instructions(plan)[0][3] == '付款方式待确认，付款流水查询失败'


def test_in_place_notes_preserve_business_cells_clear_resolved_and_keep_manual(inputs, tmp_path):
    source, snapshot = inputs
    before = source.read_bytes()
    with ZipFile(source) as z:
        original = {name: z.read(name) for name in z.namelist()}
    original_cells = {c.getAttribute('r'): c.toxml() for c in parseString(original['xl/worksheets/sheet1.xml']).getElementsByTagName('c')}
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot)
    receipt = annotate(plan, tmp_path/'backups')
    assert Path(receipt['backup']).read_bytes() == before
    wb = load_workbook(source)
    ws = wb['材机付款计划明细']
    assert META in wb.sheetnames
    assert wb[META].sheet_state == 'veryHidden'
    assert ws['M3'].value is None
    assert '剩余未付80元' in ws['M4'].value
    assert '超付10元' in ws['M4'].value
    assert ws['M2'].value == '核对说明'
    assert any(RULE in rule.formula for cf in ws.conditional_formatting for rule in ws.conditional_formatting[cf])
    wb.close()
    with ZipFile(source) as z:
        for name, content in original.items():
            if name not in {'xl/worksheets/sheet1.xml', 'xl/styles.xml', 'xl/workbook.xml', 'xl/_rels/workbook.xml.rels', '[Content_Types].xml'}:
                assert z.read(name) == content
        cells = {c.getAttribute('r'): c.toxml() for c in parseString(z.read('xl/worksheets/sheet1.xml')).getElementsByTagName('c')}
        assert all(cells[k] == v for k, v in original_cells.items())
    # 模拟用户改单据数据并在说明列追加人工文字，再复核。
    wb = load_workbook(source)
    ws = wb['材机付款计划明细']
    ws['C4'] = 70
    ws['M4'] = '已与项目联系'
    ws['C5'] = 5
    ws['A6'] = 'Z'
    wb.save(source)
    wb.close()
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot)
    annotate(plan, tmp_path/'backups')
    wb = load_workbook(source)
    ws = wb['材机付款计划明细']
    assert ws['M4'].value == '已与项目联系'
    assert ws['M5'].value in (None, '')
    rules = [rule for cf in ws.conditional_formatting for rule in ws.conditional_formatting[cf] if RULE in rule.formula]
    assert len(rules) == 1
    assert 'C4' not in str(list(ws.conditional_formatting))
    wb.close()


@pytest.mark.parametrize('conflict', ['occupied', 'changed', 'open'])
def test_annotation_refuses_to_overwrite_unknown_notes_changed_or_open_source(inputs, tmp_path, conflict):
    source, snapshot = inputs
    if conflict == 'occupied':
        w = load_workbook(source)
        w.active['M3'] = '人工备注'
        w.save(source)
        w.close()
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot)
    if conflict == 'changed':
        source.write_bytes(source.read_bytes()+b'changed')
    if conflict == 'open':
        source.with_name('~$'+source.name).write_bytes(b'locked')
    before = source.read_bytes()
    with pytest.raises(ValueError, match='原表已变化|正打开此表|M列已有人工内容'):
        annotate(plan, tmp_path/'backups')
    assert source.read_bytes() == before


def test_nonunique_system_bill_and_wrong_project_never_write(inputs):
    source, snapshot = inputs
    snapshot['notices'].append(dict(snapshot['notices'][0], id=99))
    preview = compare(read_plan(source, '2026-10'), snapshot)
    assert [c['bill_no'] for c in preview['changes']] == ['E']
    snapshot['notices'].pop()
    snapshot['notices'][0]['ownership_id'] = 99
    assert [c['bill_no'] for c in compare(read_plan(source, '2026-10'), snapshot)['changes']] == ['E']


def test_ai_project_map_uses_fresh_catalog_and_does_not_override_wrong_notice_owner(inputs):
    source, snapshot = inputs
    plan = read_plan(source, '2026-10')
    for row in plan['rows']:
        row['project'] = '甲方简称'
    decision = dict(schema=1, project_catalog_sha256=context(plan,snapshot)['project_catalog_sha256'],
                    decisions=[dict(source_project='甲方简称',project_id=1,reason='本次AI结合项目全名和原表上下文确定')])
    compare(plan,snapshot,decision)
    assert plan['rows'][0]['final_status'] == '核对通过'
    plan = read_plan(source,'2026-10')
    decision['decisions'][0]['source_project'] = '测试甲'
    snapshot['notices'][0]['ownership_id'] = 99
    compare(plan,snapshot,decision)
    assert '项目未唯一对应系统通知书归属' in plan['rows'][0]['input_issues']
    snapshot['projects'].append(dict(id=2,disp='新项目',warehouse_name='新仓库',name_full='新项目'))
    with pytest.raises(ValueError,match='清单已变化'):
        compare(read_plan(source,'2026-10'),snapshot,decision)


@pytest.mark.parametrize(('day', 'paid_label'), [('2026-10-13',True),('2026-09-30',False),('unknown',False)])
def test_paid_reminder_uses_plan_month_while_all_historical_money_counts(inputs, day, paid_label, tmp_path):
    source, snapshot = inputs
    notice = snapshot['notices'][1]
    notice.update(paid='100',payments=[dict(amount='10',pay_date='2026-08-01'),dict(amount='90',pay_date=day)])
    plan = read_plan(source,'2026-10')
    preview = compare(plan,snapshot)
    row = plan['rows'][1]
    assert row['audit_result'] == '超过未付'
    assert row['plan_already_paid'] is paid_label
    assert row['system']['paid'] == '100'
    notes, _, blue = instructions(plan)
    assert ('10/13已付同金额' in notes[4]) is paid_label
    assert not any(c['id']==2 for c in preview['changes'])
    annotate(plan,tmp_path/'backup')
    wb = load_workbook(source)
    rules = [r for cf in wb.active.conditional_formatting for r in wb.active.conditional_formatting[cf]]
    assert any(INFO_RULE in r.formula for r in rules) is paid_label
    wb.close()


@pytest.mark.parametrize(('payments', 'label'), [
    ([('2026-10-12', '40'), ('2026-10-13', '50')], '10/12、10/13累计已付同金额'),
    ([('2026-10-12', '40')], '10/12已付40元'),
])
def test_paid_same_amount_is_shortened_only_when_equal(inputs, payments, label):
    source, snapshot = inputs
    snapshot['notices'][1].update(paid=str(sum(int(v) for _, v in payments)),
                                payments=[dict(pay_date=d, amount=v) for d, v in payments])
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot)
    notes, _, _ = instructions(plan)
    assert label in notes[4]


def test_blank_amount_is_zero_only_for_totals_not_for_row_match(inputs):
    source,snapshot = inputs
    wb=load_workbook(source)
    wb.active['B11']=700
    wb.active['C11']=150
    wb.save(source)
    wb.close()
    plan=read_plan(source,'2026-10')
    assert not plan['source_warnings']
    compare(plan,snapshot)
    assert plan['rows'][5]['audit_result']=='输入待核对'
    wb=load_workbook(source)
    wb.active['B8']='=1+2'
    wb.save(source)
    wb.close()
    assert any('缺失金额' in w['issue'] for w in read_plan(source,'2026-10')['source_warnings'])


@pytest.mark.parametrize('change', ['incomplete', 'duplicate_id', 'unknown_status', 'paid_mismatch'])
def test_snapshot_rejects_incomplete_or_duplicate_ids(inputs, change):
    _, snapshot = inputs
    if change == 'incomplete':
        snapshot['complete'] = False
    elif change == 'duplicate_id':
        snapshot['notices'].append(snapshot['notices'][0])
    elif change == 'unknown_status':
        del snapshot['notices'][0]['i8_revoked']
    else:
        snapshot['notices'][0]['payments'] = [dict(amount='99',pay_date='2026-10-12')]
    with pytest.raises(ValueError, match='快照'):
        validate(snapshot)


@pytest.mark.parametrize(('raw', 'expected'), [('银行承兑', '银行承兑'), ('承兑', '银行承兑'),
                                          ('商承', '商业承兑'), ('商业承兑', '商业承兑')])
def test_plan_acceptance_methods(inputs, raw, expected):
    source, snapshot = inputs
    wb = load_workbook(source)
    wb.active['E3'] = raw
    wb.save(source)
    wb.close()
    assert compare(read_plan(source, '2026-10'), snapshot)['changes'][0]['new'] == expected


def test_zero_row_cli_keeps_supply_chain_for_cash_contract(inputs, tmp_path):
    source, snapshot = inputs
    snapshot['notices'][0]['jc_contract'] = dict(id=61, contract_no='JC', payment_method='现汇')
    wb = load_workbook(source)
    wb.active['C3'] = 0
    wb.active['E3'] = '供应链'
    wb.save(source)
    wb.close()
    plan = read_plan(source, '2026-10')
    assert [c['source_row'] for c in compare(plan, snapshot)['changes']] == [9]
    with pytest.raises(ValueError, match='零金额回写的行号'):
        compare(plan, snapshot, include_zero_planned_rows=[2])
    mapping = dict(schema=1, project_catalog_sha256=context(plan, snapshot)['project_catalog_sha256'],
                   decisions=[dict(source_project='测试甲', project_id=1, reason='测试项目')])
    facts, projects, output = tmp_path/'facts.json', tmp_path/'projects.json', tmp_path/'out'
    facts.write_text(json.dumps(snapshot), encoding='utf-8')
    projects.write_text(json.dumps(mapping), encoding='utf-8')
    subprocess.run([sys.executable, '-B', '-X', 'utf8', str(Path(__file__).with_name('audit.py')),
                    '--source', str(source), '--month', '2026-10', '--snapshot', str(facts),
                    '--project-map', str(projects), '--output-dir', str(output),
                    '--include-zero-planned-row', '3', '--include-zero-planned-row', '9'],
                   cwd=tmp_path, env=dict(os.environ, HOME=str(tmp_path), USERPROFILE=str(tmp_path)), check=True)
    path = output/'method-preview.json'
    preview = load_approved(path, sha256(path.read_bytes()).hexdigest())
    zero, positive = preview['changes']
    assert zero['source_row'] == 3
    assert zero['new'] == '供应链'
    assert zero['allow_zero_planned'] is True
    assert zero['method_exception_confirmed'] is False
    assert 'allow_zero_planned' not in positive
    for flag in (False, 'true', 1, None):
        zero['allow_zero_planned'] = flag
        path.write_text(json.dumps(preview), encoding='utf-8')
        with pytest.raises(ValueError, match='金额核对条件|零金额回写须明确确认'):
            load_approved(path, sha256(path.read_bytes()).hexdigest())


def test_approval_is_bound_to_preview_and_source(inputs, tmp_path):
    source, snapshot = inputs
    preview = compare(read_plan(source, '2026-10'), snapshot)
    path = tmp_path/'preview.json'
    path.write_text(json.dumps(preview), encoding='utf-8')
    digest = sha256(path.read_bytes()).hexdigest()
    assert load_approved(path, digest)['changes']
    with pytest.raises(ValueError, match='SHA'):
        load_approved(path, '0'*64)
    source.write_bytes(source.read_bytes()+b'changed')
    with pytest.raises(ValueError, match='原表已改变'):
        load_approved(path, digest)


@pytest.mark.parametrize('conflict', ['', 'old', 'project', 'revoked', 'duplicate', 'missing', 'approved', 'paid'])
def test_apply_is_atomic_and_updates_only_planned_method(conflict):
    from app.domain_bindings import register_all
    register_all()
    engine = create_engine('sqlite:///:memory:')
    changes = [dict(id=i, bill_no=f'D{i}', ownership_id=1, old='', new='银行承兑', approved=str(i*100), paid='0') for i in (1, 2)]
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE payment_notice (id INTEGER PRIMARY KEY, bill_no TEXT, '
                             'ownership_id INTEGER, planned_pay_method TEXT, excluded BOOL, '
                             'i8_revoked BOOL, amount_approved NUMERIC)')
        conn.exec_driver_sql("INSERT INTO payment_notice VALUES (1,'D1',1,'',0,0,100),(2,'D2',1,'',0,0,200)")
        conn.exec_driver_sql('CREATE TABLE payment_flow (notice_id INTEGER, amount NUMERIC, status TEXT)')
        if conflict == 'old':
            conn.exec_driver_sql("UPDATE payment_notice SET planned_pay_method='现汇' WHERE id=2")
        if conflict == 'project':
            conn.exec_driver_sql('UPDATE payment_notice SET ownership_id=2 WHERE id=2')
        if conflict == 'revoked':
            conn.exec_driver_sql('UPDATE payment_notice SET i8_revoked=1 WHERE id=2')
        if conflict == 'duplicate':
            conn.exec_driver_sql("INSERT INTO payment_notice VALUES (3,'D2',1,'',0,0,200)")
        if conflict == 'missing':
            conn.exec_driver_sql('DELETE FROM payment_notice WHERE id=2')
        if conflict == 'approved':
            conn.exec_driver_sql('UPDATE payment_notice SET amount_approved=199 WHERE id=2')
        if conflict == 'paid':
            conn.exec_driver_sql("INSERT INTO payment_flow VALUES (2, 190, 'effective')")
    if conflict:
        with pytest.raises(ValueError, match='整批未写入'):
            with engine.begin() as conn:
                apply_changes(conn, {'changes': changes})
    else:
        with engine.begin() as conn:
            apply_changes(conn, {'changes': changes})
    with engine.connect() as conn:
        first = conn.execute(text('SELECT planned_pay_method, amount_approved FROM payment_notice WHERE id=1')).one()
        assert first == ('' if conflict else '银行承兑', 100)
    engine.dispose()



def test_contract_method_conflict_skips_only_that_row_and_marks_original(inputs, tmp_path):
    source, snapshot = inputs
    snapshot['notices'][0]['jc_contract'] = {'id': 61, 'contract_no': 'CGHT-TEST', 'payment_method': '银行承兑'}
    original = source.read_bytes()
    plan = read_plan(source, '2026-10')
    preview = compare(plan, snapshot)
    assert [c['bill_no'] for c in preview['changes']] == ['E']
    assert '合同付款方式' in '；'.join(plan['rows'][0]['input_issues'])
    backup = annotate(plan, tmp_path/'backup')
    wb = load_workbook(source)
    assert wb['材机付款计划明细']['E3'].value == '电汇'
    assert '银行承兑' in wb['材机付款计划明细']['M3'].value
    assert wb['材机付款计划明细']['L4'].value == '人工付款附注'
    assert wb['其他']['A1'].value == '=1+2'
    assert Path(backup['backup']).read_bytes() == original


def test_confirmed_method_exception_is_in_preview_and_missing_contract_method_skips(inputs):
    source, snapshot = inputs
    snapshot['notices'][0]['jc_contract'] = {'id': 61, 'contract_no': 'CGHT-TEST', 'payment_method': '银行承兑'}
    plan=read_plan(source,'2026-10')
    preview=compare(plan,snapshot,confirmed_method_rows=[3])
    a=next(c for c in preview['changes'] if c['bill_no']=='A')
    assert a['method_exception_confirmed'] is True
    assert a['jc_contract']==snapshot['notices'][0]['jc_contract']
    assert a['new']=='现汇'
    snapshot['notices'][0]['jc_contract']['payment_method']=''
    plan=read_plan(source,'2026-10')
    preview=compare(plan,snapshot)
    assert [c['bill_no'] for c in preview['changes']]==['E']
    assert '未填写' in '；'.join(plan['rows'][0]['input_issues'])



def test_old_snapshot_missing_contract_context_cannot_write_methods(inputs):
    source, snapshot = inputs
    snapshot['notices'][0].pop('jc_contract')
    plan=read_plan(source,'2026-10')
    preview=compare(plan,snapshot,confirmed_method_rows=[3])
    assert [c['bill_no'] for c in preview['changes']]==['E']
    assert '上下文缺失' in '；'.join(plan['rows'][0]['input_issues'])


def test_paid_plan_keeps_blue_state_even_if_contract_method_changed(inputs):
    source,snapshot=inputs
    snapshot['notices'][0].update(jc_contract={'id':61,'contract_no':'CGHT-TEST','payment_method':'银行承兑'},
        paid='20',payments=[{'amount':'20','pay_date':'2026-10-01'}])
    plan=read_plan(source,'2026-10')
    preview=compare(plan,snapshot)
    assert plan['rows'][0]['final_status']=='本月已付'
    assert [c['bill_no'] for c in preview['changes']]==['E']


def test_qtzc_not_found_suppressed_real_payee_resolved_and_unique_method_prefilled(tmp_path, monkeypatch):
    source = tmp_path / 'plan.xlsx'
    wb = Workbook()
    ws = wb.active
    ws.title = '材机付款计划明细'
    ws.append(['测试甲项目付款计划'])
    ws.append(['单据号', '该流程金额', '本月预付款金额', '收款单位', '付款方式', '备注'])
    ws.append(['QTZC2025020477', 100, 100, '集团公司资产管理部集采户', '银行承兑', ''])
    ws.append(['A', 100, 10, '资产处/洛阳桐玺商贸有限公司', None, ''])
    ws.append(['B', 100, 10, '资产处集中采购', None, '鄂旗 灿宁管件'])
    ws.append(['合计', 300, 120])
    wb.save(source)
    wb.close()

    notices = [
        dict(id=1, bill_no='A', approved='100.00', paid='0.00', ownership_id=1,
             project_name='系统甲', payee='资产处集中采购', planned_pay_method='',
             excluded=False, i8_revoked=False, jc_contract=None),
        dict(id=2, bill_no='B', approved='100.00', paid='0.00', ownership_id=1,
             project_name='系统甲', payee='资产处集中采购', planned_pay_method='',
             excluded=False, i8_revoked=False,
             jc_contract={'id': 77, 'contract_no': 'CGHT2026110010', 'payment_method': ''}),
    ]
    snapshot = dict(schema=1, complete=True, captured_at='2026-10-15T10:00:00+08:00',
                    scope='测试完整范围', database_fingerprint='offline', method_column_available=True,
                    notices=notices, projects=[dict(id=1, disp='测试甲', warehouse_name='测试甲仓库', name_full='')])
    flows = [
        dict(status='effective', payee='洛阳桐玺商贸有限公司', pay_method='现汇', pay_date='2026-11-20', project_id=1),
        dict(status='effective', payee='洛阳桐玺商贸有限公司', pay_method='电汇', pay_date='2026-11-25', project_id=2),
        dict(status='effective', payee='内蒙古灿宁管件有限公司', pay_method='银行承兑', pay_date='2026-10-18', project_id=1),
    ]
    monkeypatch.setattr('remote.call', lambda path, **kw: dict(year_month='', status='effective', paginated=False, rows=flows))

    plan = read_plan(source, '2026-10')
    compare(plan, snapshot, method_history=load_method_history(plan))
    notes, _, _ = instructions(plan)
    assert 3 not in notes
    assert plan['rows'][1]['resolved_payee'] == '洛阳桐玺商贸有限公司'
    assert plan['rows'][1]['method_prefill'] == '现汇'
    assert plan['rows'][2]['resolved_payee'] == '灿宁管件'
    assert plan['rows'][2]['method_prefill'] == '银行承兑'

    annotate(plan, tmp_path / 'backups')
    out = load_workbook(source)
    try:
        s = out['材机付款计划明细']
        assert s['M3'].value is None
        assert s['E4'].value == '现汇'
        assert '已按唯一历史方式预填：现汇（洛阳桐玺商贸有限公司）' in s['M4'].value
        assert s['E5'].value == '银行承兑'
        assert '已按唯一历史方式预填：银行承兑（灿宁管件）' in s['M5'].value
    finally:
        out.close()


def test_excluded_notice_shows_source_and_bill_name_with_online_fallback(inputs, monkeypatch):
    source, snapshot = inputs
    from audit import enrich_excluded_details

    snapshot['notices'][0].update(excluded=True, exclude_source='rule', bill_name='四分安徽国风11月电费（11833.37）')
    snapshot['notices'][1].update(excluded=True)
    monkeypatch.setattr(
        'remote.call',
        lambda path, **kw: {'items': [{'notice_id': 2, 'bill_name': '四分新疆慧能/苏生英/包月吊车', 'exclude_source': 'manual'}]},
    )
    enrich_excluded_details(snapshot)
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot)
    notes, _, _ = instructions(plan)
    assert notes[3] == '系统已剔除（规则）：四分安徽国风11月电费（11833.37）'
    assert '系统已剔除（人工）：四分新疆慧能/苏生英/包月吊车' in notes[4]


def test_overpaid_and_fully_paid_notes_show_payment_dates_and_amounts(inputs):
    source, snapshot = inputs
    snapshot['notices'][1].update(
        approved='100.00', paid='100.00',
        payments=[{'amount': '40.00', 'pay_date': '2026-08-27'}, {'amount': '60.00', 'pay_date': '2026-10-13'}],
    )
    snapshot['notices'][0].update(
        approved='100.00', paid='95.00',
        payments=[{'amount': '95.00', 'pay_date': '2026-09-20'}],
    )
    plan = read_plan(source, '2026-11')
    compare(plan, snapshot)
    notes, _, _ = instructions(plan)
    assert notes[3] == '系统已付95元（2026/09/20），剩余未付5元；本次计划10元，超付5元'
    assert notes[4] == '系统已全额付清（2026/08/27付40元、2026/10/13付60元，合计100元），未付0元，无需再付'


def test_duplicate_and_missing_bill_suggest_correct_notice_by_project_and_amount(tmp_path):
    source = tmp_path / 'dup.xlsx'
    wb = Workbook()
    ws = wb.active
    ws.title = '材机付款计划明细'
    ws.append(['测试甲项目付款计划'])
    ws.append(['单据号', '该流程金额', '本月预付款金额', '收款单位', '付款方式'])
    ws.append(['FKTZS1', 24271, 24271, '肥东县恒荣五金商行', '电汇'])
    ws.append(['FKTZS1', 28975, 28975, '肥东县恒荣五金商行', '电汇'])
    ws.append(['', 13400, 13400, '邵武市向武货物运输服务部', '现汇'])
    ws.append(['合计', 66646, 66646])
    wb.save(source)
    wb.close()

    notices = [
        dict(id=1, bill_no='FKTZS1', approved='24271.00', paid='0.00', ownership_id=1,
             project_name='系统甲', payee='肥东县恒荣五金商行', planned_pay_method='',
             excluded=False, i8_revoked=False, jc_contract=None),
        dict(id=2, bill_no='FKTZS2', approved='28975.00', paid='0.00', ownership_id=1,
             project_name='系统甲', payee='肥东县恒荣五金商行', planned_pay_method='',
             excluded=False, i8_revoked=False, jc_contract=None),
        dict(id=3, bill_no='FKTZS3', approved='13400.00', paid='0.00', ownership_id=1,
             project_name='系统甲', payee='邵武市向武货物运输服务部', planned_pay_method='',
             excluded=False, i8_revoked=False, jc_contract=None),
    ]
    snapshot = dict(schema=1, complete=True, captured_at='2026-10-15T10:00:00+08:00',
                    scope='测试完整范围', database_fingerprint='offline', method_column_available=True,
                    notices=notices, projects=[dict(id=1, disp='测试甲', warehouse_name='测试甲仓库', name_full='')])

    plan = read_plan(source, '2026-11')
    compare(plan, snapshot)
    notes, _, _ = instructions(plan)
    assert '本行金额与该单审批一致' in notes[3]
    assert '疑似正确单号：FKTZS2' in notes[4]
    assert '疑似正确单号：FKTZS3' in notes[5]


@pytest.mark.parametrize('method', ['银行承兑', '商业承兑', '承兑', '银承'])
def test_acceptance_history_reminds_when_cash_or_wire_planned(inputs, monkeypatch, method):
    source, snapshot = inputs
    flows = [
        dict(status='effective', payee='单位甲', pay_method=method, pay_date='2026-09-15', project_id=1),
        dict(status='effective', payee='单位甲', pay_method='现汇', pay_date='2026-10-01', project_id=1),
    ]
    monkeypatch.setattr('remote.call', lambda path, **kw: dict(year_month='', status='effective', paginated=False, rows=flows))
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot, method_history=load_method_history(plan))
    notes, targets, _ = instructions(plan)
    assert '历史上付过承兑（最近2026-09-15）' in notes[3]
    assert '本次计划为电汇' in notes[3]
    assert 'E3' in targets


def test_jc_supplier_indexes_jc_flows_and_flags_unlinked_jc_notice(inputs, monkeypatch):
    source, snapshot = inputs
    snapshot['notices'][0].update(payee='资产处集中采购', jc_supplier='河南国烨实业发展有限公司', jc_contract=None)
    snapshot['notices'].append(dict(
        id=90, bill_no='OLD_JC', approved='50.00', paid='50.00', ownership_id=1,
        project_name='系统甲', payee='资产处集中采购', jc_supplier='河南国烨实业发展有限公司',
        planned_pay_method='银行承兑', excluded=False, i8_revoked=False, jc_contract=None,
    ))
    flows = [
        dict(status='effective', notice_id=90, payee='资产处集中采购', pay_method='银行承兑', pay_date='2026-08-20', project_id=1),
    ]
    monkeypatch.setattr('remote.call', lambda path, **kw: dict(year_month='', status='effective', paginated=False, rows=flows))
    plan = read_plan(source, '2026-10')
    compare(plan, snapshot, method_history=load_method_history(plan))
    notes, _, _ = instructions(plan)
    assert '工作台未关联集采合同，付款方式待核实' in notes[3]
    assert '（河南国烨实业发展有限公司）历史上付过承兑（最近2026-08-20）' in notes[3]


def test_multi_contract_method_requires_explicit_confirmation(inputs):
    from annotate import method_note

    source, snapshot = inputs
    contract = dict(id=61, contract_no='A、B', payment_method='现汇', method_conflict=False,
                    contracts=[dict(id=61, payment_method='现汇'), dict(id=62, payment_method='')])
    snapshot['notices'][0]['jc_contract'] = contract
    preview = compare(read_plan(source, '2026-10'), snapshot)
    assert any(c['bill_no'] == 'A' and not c['method_exception_confirmed'] for c in preview['changes'])
    contract.update(payment_method='', method_conflict=True)
    contract['contracts'][1]['payment_method'] = '银行承兑'
    plan = read_plan(source, '2026-10')
    preview = compare(plan, snapshot)
    assert all(c['bill_no'] != 'A' for c in preview['changes'])
    assert '多合同付款方式冲突，待人工核实' in plan['rows'][0]['input_issues']
    assert method_note(plan['rows'][0]) == '多合同付款方式冲突，待人工核实'
    preview = compare(read_plan(source, '2026-10'), snapshot, confirmed_method_rows=[3])
    assert next(c for c in preview['changes'] if c['bill_no'] == 'A')['method_exception_confirmed']
