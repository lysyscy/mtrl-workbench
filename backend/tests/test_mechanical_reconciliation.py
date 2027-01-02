"""隔离数据库中的机械费跨月对账、旧记录桥接与采用快照。"""
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from random import Random

from openpyxl import load_workbook
import pytest

pytestmark = pytest.mark.db
from sqlalchemy import select

from app.core.errors import MustReportError
from app.mod01_projects.models import Project
from app.mod03_notice.models import PaymentNotice
from app.mod06_proc import mech_reconciliation as R, workbench as W
from app.mod06_proc.models import ProcMechManual
from app.mod06_proc.notice_matching import manual_selection, match_notices, title_month, title_month_set
from app.mod06_proc.workbench_i8 import normalize
from app.report_export import mechanical_export as export
from app.report_export.save import workbook_bytes
from tests.test_mechanical_export import sample
from tests import test_mechanical_workbench
from tests.test_mechanical_workbench import adopt_i8, save

workbench_session = test_mechanical_workbench.session


@pytest.fixture
def session(workbench_session):
    W.action(workbench_session, 'settings', {'shown_projects': ['甲', '乙'], 'revision': 0})
    return workbench_session


def opening(s, amount='0.00', i6='0.00', *, wh='甲', reference_months=None):
    W.initialize_history(s, {'warehouse': wh, 'base_month': '2025-11', 'revision': 0,
                             'effective_signature': W.history_basis(s, wh)['signature'],
                             'category_totals': {'zero': amount, 'monthly': '0', 'internal': '0'},
                             'i6': i6, 'note': '隔离核验'}, reference_months=reference_months)


def supplier_details(s, ym, category, rows, reported):
    save(s, rows, cat=category, ym=ym)
    W.save_process_mech(s, warehouse='甲', ym=ym, values={W.CATEGORY_COLUMNS[category][0]: Decimal(reported)},
                        confirmed=True, effective_signature=W.effective(s, '甲', ym)['signature'],
                        detail_signature=W.detail_signatures(s)['甲'][ym])


def adopt(s, sources, rid='first'):
    item = {'warehouse': '甲', 'sources': sources, 'complete': dict.fromkeys(R.KINDS, True), 'fetched_at': rid}
    return adopt_i8(s, [item], rid, allow_reduction=True, reduction_reason='隔离核验')


def usage(s, amount, rid='first', ym='2026-01'):
    adopt(s, {'usage': [{'id': 'u', 'amount': amount, 'periodName': ym}],
              'project': [{'id': 'p', 'amount': amount, 'periodName': ym}], 'team': []}, rid)


def edit_month(s, ym, amount):
    return W.action(s, 'internal-save', {'warehouse': '甲', 'ym': ym, 'values': {'mech_1': amount},
                                        'effective_signature': W.effective(s, '甲', ym)['signature']})


def item(s, kind='timing', amount='20.00', **fields):
    return W.action(s, 'reconciling-item-save', {'warehouse': '甲', 'relation': 'report', 'kind': kind,
                    'original_amount': amount, 'origin_month': '2026-01', 'note': '核对单据', 'revision': 0, **fields})


def change(s, action, entry, **fields):
    return W.action(s, 'reconciling-item-' + action, {'id': entry['id'], 'revision': entry['revision'], **fields},
                    operator='核对员')


def legacy_timing(s, amount, *, name='legacy', relation='report', clearings=()):
    from app.mod06_proc.workbench_records import key, write

    entry = {'id': name, 'warehouse': '甲', 'relation': relation, 'kind': 'timing', 'note': '历史待补平',
             'origin_month': '2026-01', 'expected_month': '2026-02', 'original_amount': R.currency(-Decimal(amount)),
             'clearings': list(clearings)}
    entry['revision'] = write(s, key('reconciling-item', name), entry.copy(), 0)
    return entry


def report(state):
    return next(r for r in state['relations'] if (r['warehouse'], r['relation']) == ('甲', 'report'))


def notice_relation(state, warehouse='甲'):
    return next(r for r in state['relations'] if (r['warehouse'], r['relation']) == (warehouse, 'notice'))


def add_notice(s, bill, date, amount, *, warehouse='甲', **overrides):
    owner = s.scalar(select(Project.id).where(Project.warehouse_name == warehouse))
    values = {'category': 'mechanical', 'excluded': False, 'amount_approved': 999, 'stat_paid': 1,
              'payee': '机械供应商', **overrides}
    s.add(PaymentNotice(ph_id='recon-' + bill, bill_no=bill, doc_date=date, stat_settle=Decimal(amount),
                        ownership_id=owner, **values))
    s.flush()


def test_shown_projects_control_all_reconciliation_lines_and_keep_existing_data(session):
    s = session
    for wh, usage_amount, settlement, notice_amount in [('甲', '110', '120', '95'), ('乙', '90', '80', '135')]:
        opening(s, wh=wh)
        s.add(ProcMechManual(warehouse_name=wh, ym='2026-01', mech_2=100))
        add_notice(s, 'scope-' + wh, '2026-02-02', notice_amount, warehouse=wh)
        adopt_i8(s, [{'warehouse': wh, 'complete': dict.fromkeys(R.KINDS, True), 'sources': {
            'usage': [{'id': 'u', 'amount': usage_amount, 'periodName': '2026-01'}],
            'project': [{'id': 'p', 'amount': settlement, 'periodName': '2026-01'}], 'team': [],
        }}], 'scope-' + wh)
    item(s, 'permanent', '-10.00', warehouse='乙', note='历史抵扣')

    def get_rows(state):
        return {(r['warehouse'], r['relation']): r['raw'] for r in state['relations']}

    state = W.reconciliation_state(s, '2026-03')
    assert get_rows(state) == {('甲', 'report'): '10.00', ('甲', 'internal'): '10.00', ('甲', 'notice'): '-5.00',
                               ('乙', 'report'): '-10.00', ('乙', 'internal'): '-10.00', ('乙', 'notice'): '35.00'}
    month, = state['monthly']['乙']['months']
    assert (month['report_diff'], month['internal_diff']) == ('-10.00', '-10.00')
    original_item, = state['reconciling_items']
    assert original_item['original_amount'] == '-10.00'
    settled = next(r for r in state['relations'] if (r['warehouse'], r['relation']) == ('乙', 'report'))
    assert settled['unexplained'] == '0.00'
    more = notice_relation(state, '乙')
    assert (more['over_invoiced'], more['notice_tier']) == (True, 2)
    assert_notice_partition(state, '乙')

    W.action(s, 'settings', {'shown_projects': ['甲'], 'revision': 1})
    hidden = W.reconciliation_state(s, '2026-03')
    assert hidden['shown'] == hidden['warehouses'] == list(hidden['monthly']) == ['甲']
    assert [p['warehouse'] for p in hidden['projects']] == ['甲']
    assert [p['warehouse'] for p in hidden['history_bases']] == ['甲']
    assert get_rows(hidden) == {key: amount for key, amount in get_rows(state).items() if key[0] == '甲'}
    assert hidden['reconciling_items'] == []
    assert '乙' in {p['warehouse'] for p in W.page_state(s, '2026-01')['projects']}

    W.action(s, 'settings', {'shown_projects': ['甲', '乙'], 'revision': 2})
    restored = W.reconciliation_state(s, '2026-03')
    assert get_rows(restored) == get_rows(state)
    assert restored['monthly']['乙'] == state['monthly']['乙']
    assert restored['reconciling_items'] == [original_item]


def test_notice_reconciliation_uses_effective_external_rent_and_notice_settlement(session):
    s = session
    opening(s, amount='9000.00', i6='8000.00')
    usage(s, '4321')
    s.add_all([
        ProcMechManual(warehouse_name='甲', ym='2025-11', mech_2=999, mech_3=999),
        ProcMechManual(warehouse_name='甲', ym='2025-12', mech_0=50, mech_1=60,
                       mech_2=Decimal('30.20'), mech_3=Decimal('70.05'), mech_4=20, mech_5=30),
        ProcMechManual(warehouse_name='甲', ym='2026-01', mech_3=20),
        ProcMechManual(warehouse_name='甲', ym='2026-03', mech_1=99),
        ProcMechManual(warehouse_name='乙', ym='2025-12', mech_3=3),
    ])
    before = W.reconciliation_state(s)
    add_notice(s, 'history', '2025-11-30', '800.00')
    add_notice(s, 'first', '2025-12-01', '20.00',
               fields={'BillName': '零租付款'}, approve_status='已审批')
    add_notice(s, 'last', '2025-12-31', '50.00')
    add_notice(s, 'excluded', '2025-12-15', '80.00', excluded=True, exclude_source='manual')
    add_notice(s, 'material', '2025-12-15', '90.00', category='material')
    add_notice(s, 'late', '2026-02-01', '10.00')
    add_notice(s, 'second-project', '2025-12-14', '11.00', warehouse='乙')
    add_notice(s, 'unassigned', '2025-12-15', '100.00', warehouse='不存在')

    state = W.reconciliation_state(s, '2026-02')
    row = notice_relation(state)
    assert (row['left'], row['right'], row['raw'], row['unexplained'], row['clue_count']) == (
        '120.25', '80.00', '-40.25', '-40.25', 0)
    assert (row['due_cutoff'], row['due_report_total'], row['grace_report_total'],
            row['overdue_amount'], row['notice_tier']) == ('2025-12', '100.25', '20.00', '20.25', 1)
    second = notice_relation(state, '乙')
    assert (second['raw'], second['over_invoiced'], second['notice_tier']) == ('8.00', True, 2)
    comparison = state['monthly']['甲']['notice']
    months = comparison['unmatched_reports']
    assert [(m['month'], m['amount'], m['is_grace_period']) for m in months] == [
        ('2026-01', '20.00', True), ('2025-12', '100.25', False),
    ]
    assert [(n['doc_no'], n['doc_date'], n['stat_settle']) for n in comparison['unmatched_notices']] == [
        ('first', '2025-12-01', '20.00'), ('last', '2025-12-31', '50.00'), ('late', '2026-02-01', '10.00')]
    assert (comparison['unmatched_notices'][0]['title'], comparison['unmatched_notices'][0]['approve_status']) == ('零租付款', '已审批')
    excluded, = comparison['excluded_notices']
    assert (excluded['doc_no'], excluded['amount_approved'], excluded['stat_settle'], excluded['exclude_reason']) == (
        'excluded', '999.00', '80.00', '人工批量剔除')
    assert_notice_partition(state)
    assert [r for r in state['relations'] if r['relation'] != 'notice'] == [
        r for r in before['relations'] if r['relation'] != 'notice']
    assert state['monthly']['甲']['months'] == before['monthly']['甲']['months']
    assert state['monthly']['甲']['i6_history'] == before['monthly']['甲']['i6_history']


def test_notice_grace_and_exceptions_follow_notice_arrival_without_timing_entry(session):
    s = session
    save(s, ym='2026-01')
    assert notice_relation(W.reconciliation_state(s, '2026-02'))['notice_tier'] == 3
    add_notice(s, 'jan', '2026-01-30', '3.00')
    initial = W.reconciliation_state(s)
    with pytest.raises(MustReportError, match='待补平已停用'):
        item(s, relation='notice')
    with pytest.raises(MustReportError, match='发生月份'):
        item(s, 'permanent', relation='notice', origin_month='2025-11')
    permanent = item(s, 'permanent', '-25.00', relation='notice', origin_month='', note='个人报销')
    with pytest.raises(MustReportError, match='核对关系'):
        change(s, 'save', permanent, relation='internal')
    assert notice_relation(W.reconciliation_state(s, '2026-02'))['notice_tier'] == 2
    assert notice_relation(W.reconciliation_state(s, '2026-03'))['notice_tier'] == 1
    clue = item(s, 'clue', None, relation='notice', origin_month='2026-03')
    state = W.reconciliation_state(s, '2026-02')
    row = notice_relation(state)
    assert (row['raw'], row['permanent_total'], row['unexplained'], row['clue_count'], row['notice_tier']) == (
        '-100.00', '-25.00', '-75.00', 1, 2)
    assert_notice_partition(state)
    assert [m['month'] for m in state['monthly']['甲']['notice']['unmatched_reports']] == ['2026-01']
    assert [r for r in state['relations'] if r['relation'] != 'notice'] == [
        r for r in initial['relations'] if r['relation'] != 'notice']
    change(s, 'save', clue, completed=True)
    assert notice_relation(W.reconciliation_state(s))['clue_count'] == 0

    add_notice(s, 'feb', '2026-02-01', '65.00')
    row = notice_relation(W.reconciliation_state(s, '2026-03'))
    assert (row['overdue_amount'], row['unexplained'], row['notice_tier']) == ('10.00', '-10.00', 1)
    add_notice(s, 'remainder', '2026-02-02', '10.00')
    row = notice_relation(W.reconciliation_state(s, '2026-03'))
    assert (row['raw'], row['overdue_amount'], row['unexplained'], row['notice_tier']) == ('-25.00', '0.00', '0.00', 2)
    add_notice(s, 'duplicate', '2026-02-03', '10.01')
    row = notice_relation(W.reconciliation_state(s, '2026-03'))
    assert (row['unexplained'], row['over_invoiced'], row['notice_tier']) == ('10.01', True, 2)
    assert change(s, 'delete', permanent)['deleted']
    assert notice_relation(W.reconciliation_state(s))['unexplained'] == '-14.99'


def test_zero_unmatched_notice_keeps_settled_project_in_tier_four(session):
    session.add(ProcMechManual(warehouse_name='甲', ym='2026-09', mech_2=100))
    add_notice(session, 'settled', '2026-09-10', '100.00')
    add_notice(session, 'zero', '2026-10-01', '0.00')
    state = W.reconciliation_state(session, '2026-12')
    assert [row['remaining_amount'] for row in state['monthly']['甲']['notice']['unmatched_notices']] == ['0.00']
    assert notice_relation(state)['notice_tier'] == 4


def test_settled_months_ignore_raw_supplier_differences(session):
    s = session
    for ym in ('2026-09', '2026-10', '2026-11'):
        if ym == '2026-09':
            s.add(ProcMechManual(warehouse_name='甲', ym=ym, mech_2=8000))
        add_notice(s, ym + '-a', ym + '-03', '4500.00', payee='建春机械有限公司')
        add_notice(s, ym + '-b', ym + '-04', '3500.00', payee='另一家机械')
    for ym, second_amount in [('2026-10', '4000.00'), ('2026-11', '4500.00')]:
        supplier_details(s, ym, 'zero', [
            {'id': 'a', 'vendor': '建春机械', 'amount': '3500.00'},
            {'id': 'b', 'vendor': '另一家机械', 'amount': second_amount},
        ], 8000)
    state = W.reconciliation_state(s, '2026-12')
    assert (notice_relation(state)['unexplained'], notice_relation(state)['notice_tier']) == ('0.00', 4)
    comparison = state['monthly']['甲']['notice']
    assert comparison['unmatched_reports'] == []
    november, october, september = (g['report_items'][0] for g in comparison['matched_groups'])
    assert november['is_grace_period']
    assert len(november['details']) == 2
    assert october['details']
    assert not september['details']
    assert comparison['unmatched_notices'] == []


def test_cross_month_settled_and_mixed_grace_residuals(session):
    s = session
    add_notice(s, 'later', '2026-11-03', '100.00', payee='甲机械')
    save(s, [{'id': 'a', 'vendor': '甲机械', 'amount': '100.00'}], ym='2026-09')
    state = W.reconciliation_state(s, '2026-12')
    comparison = state['monthly']['甲']['notice']
    assert comparison['unmatched_reports'] == comparison['unmatched_notices'] == []
    assert notice_relation(state)['notice_tier'] == 4

    s.add(ProcMechManual(warehouse_name='甲', ym='2026-10', mech_2=50))
    s.add(ProcMechManual(warehouse_name='甲', ym='2026-11', mech_2=80))
    add_notice(s, 'other', '2026-12-01', '60.00')
    state = W.reconciliation_state(s, '2026-12')
    comparison = state['monthly']['甲']['notice']
    assert {r['is_grace_period'] for r in comparison['unmatched_reports']} == {False, True}
    assert comparison['unmatched_notices']
    row = notice_relation(state)
    assert (row['overdue_amount'], row['unexplained'], row['notice_tier']) == ('0.00', '-70.00', 2)


def assert_notice_partition(state, warehouse='甲'):
    relation = notice_relation(state, warehouse)
    comparison = state['monthly'][warehouse]['notice']
    reports, notices = comparison['unmatched_reports'], comparison['unmatched_notices']
    groups = comparison['matched_groups']

    def amount(rows, field):
        return sum(Decimal(row[field]) for row in rows)

    for group in groups:
        assert Decimal(group['amount']) == amount(group['report_items'], 'amount') == amount(group['notices'], 'stat_settle')
    matched = amount(groups, 'amount')
    assert amount(reports, 'amount') + matched == Decimal(relation['left'])
    assert amount(notices, 'stat_settle') + matched == Decimal(relation['right'])
    pending = amount(notices, 'stat_settle') - amount(reports, 'amount') - Decimal(relation['permanent_total'])
    assert pending == Decimal(relation['pending'])
    assert pending - Decimal(relation['open_timing_total']) == Decimal(relation['unexplained'])
    ids = [n['id'] for n in notices] + [n['id'] for group in groups for n in group['notices']]
    keys = [row['item_key'] for row in reports] + [r['item_key'] for group in groups for r in group['report_items']]
    assert len(ids) == len(set(ids))
    assert len(keys) == len(set(keys))
    return comparison


@pytest.mark.parametrize(('title', 'expected'), [
    ('2025年12月外租', '2025-12'), ('26年3月 外租', '2026-03'), ('2026年3月外租', '2026-03'),
    ('3月吊车', '2026-03'), ('10月份机械费', '2026-10'), ('12月机械费', None),
    ('9-10月', None), ('9、10月', None), ('9至10月', None), ('9/10月', None), ('9月到10月', None),
    ('2026年9月至2026年10月', None), ('2026年13月', None), ('2026年4月', None), ('吊车机械费', None),
])
def test_title_month_requires_one_unambiguous_report_month(title, expected):
    report_months = {'2025-12', '2026-03', '2026-09', '2026-10', '2026-12'}
    assert title_month(title, report_months, '2026-12') == expected


def test_title_year_uses_latest_report_not_after_document():
    months = {'2025-12', '2026-12'}
    for date, expected in [('2027-12-10', None), ('2026-01-06', '2025-12'), ('2026-12-12', '2026-12'),
                           ('2025-11-30', None), ('invalid', None)]:
        assert title_month('12月', months, '2026-12', date) == expected


@pytest.mark.parametrize('title', ['9月10月', '9、10月', '9和10月', '2026年9月10月', '9-10月份'])
def test_enumerated_titles(title):
    months = {'2026-09', '2026-10'}
    assert title_month_set(title, months, '2026-10') == months
    assert title_month(title, months, '2026-10') is None


@pytest.mark.parametrize('title', ['7-9月', '7至9月', '7~9月', '7月到9月', '7、8、9月'])
def test_complete_title_ranges_only(title):
    months = {'2026-07', '2026-08', '2026-09'}
    assert title_month_set(title, months, '2026-09') == months
    assert not title_month_set(title, months - {'2026-08'}, '2026-09')


def _report(month, total, *details):
    return {'ym': f'2026-{month:02d}', 'total': str(total), 'in_grace': False,
            'details': [{'supplier': name, 'amount': str(amount)} for name, amount in details]}


def _notice(key, amount, title='', payee='乙', date='2026-10-05'):
    return {'id': key, 'stat_settle': f'{amount:.2f}', 'title': title, 'payee': payee, 'doc_date': date}


def test_empty_month_and_prior_title_do_not_pollute_supplier_bucket():
    result = match_notices([_report(9, 0), _report(10, 100, ('甲', 60))],
                           [_notice(1, 30, '9月', '甲'), _notice(2, 60, '', '甲')])
    group, = result['matched_groups']
    assert (group['match_type'], group['notices'][0]['id']) == ('supplier_detail', 2)
    assert [r['item_key'] for r in result['unmatched_reports']] == ['remainder:2026-10']


@pytest.mark.parametrize(('amounts', 'ids'), [
    ([40, 30], [1, 2, 3]), ([40, 30, 5], [1, 2, 3]), ([70, 40, 30], []),
])
def test_next_month_requires_unique_subset(amounts, ids):
    notices = [_notice(1, 30, '9月')] + [_notice(i, amount) for i, amount in enumerate(amounts, 2)]
    result = match_notices([_report(9, 100)], notices)
    assert [n['id'] for g in result['matched_groups'] if g['match_type'] == 'next_month_total'
            for n in g['notices']] == ids
    assert [n['id'] for n in result['unmatched_notices']] == [n['id'] for n in notices[1:] if n['id'] not in ids]


def test_overlapping_titles_cover_split_remainder_and_whole_months():
    result = match_notices([_report(8, 50, ('甲', 20)), _report(9, 60), _report(10, 80)],
                           [_notice(1, 20, '8月', '甲'), _notice(2, 100, '8月9月'), _notice(3, 70, '9-10月')])
    first, second = result['matched_groups']
    assert (first['match_type'], second['match_type'], second['amount']) == ('supplier_detail', 'multi_month_total', '170.00')
    assert [r['item_key'] for r in second['report_items']] == ['remainder:2026-08', 'month:2026-09', 'month:2026-10']
    assert not result['unmatched_reports']
    assert not result['unmatched_notices']


@pytest.mark.parametrize('title', ['2026年10月15日补开8月机械费', '2026年8月26日至9月25日机械费',
                                   '2026年12月、1月', '8月补开9月', '8月9月25号'])
def test_dates_prose_and_implicit_year_rollover_are_not_month_sets(title):
    months = {'2026-01', '2026-08', '2026-09', '2026-10', '2026-12'}
    assert not title_month_set(title, months, '2026-12')


def test_next_month_prefers_earlier_report_in_both_orders():
    reports = [_report(9, 100), _report(10, 100)]
    notices = [_notice(1, 100), _notice(2, 5)]
    result = match_notices(reports, notices)
    assert result == match_notices(reports[::-1], notices)
    group, = result['matched_groups']
    assert group['match_type'] == 'next_month_total'
    assert group['report_items'][0]['month'] == '2026-09'


@pytest.mark.parametrize('manual', [True, False])
def test_settling_auto_partial_remainder_preserves_original_notice(manual):
    reports = [_report(9, 100)]
    notices = [_notice(1, 60, '9月')]
    if manual:
        notices.append(_notice(2, 40, date='2026-11-01'))
    initial = match_notices(reports, notices)
    row, = initial['unmatched_reports']
    assert row['remaining_amount'] == '40.00'
    if manual:
        match = manual_selection(initial, [row['item_key']], [2], '')
        result = match_notices(reports, notices, [match])
    else:
        permanent = {'id': 1, 'original_amount': '-40.00',
                     'notice_target': {'kind': 'report', 'item_key': row['item_key']}}
        result = match_notices(reports, notices, permanent_items=[permanent])
    group = result['matched_groups'][-1]
    assert group['match_type'] == 'title_month_total'
    assert group['amount'] == '60.00'
    assert [n['id'] for n in group['notices']] == [1]
    assert result['unmatched_reports'] == result['unmatched_notices'] == []


@pytest.mark.parametrize('credit', [-30, 0])
def test_auto_partial_skips_nonpositive_title_notices(credit):
    result = match_notices([_report(9, 100)], [_notice(1, 80, '9月'), _notice(2, credit, '9月')])
    assert not result['matched_groups']
    assert len(result['unmatched_notices']) == 2


def test_permanent_deduction_allows_partial_but_excludes_merged_match():
    reports = [_report(9, 100), _report(10, 50)]
    permanent = [{'id': 1, 'original_amount': '-10.00',
                  'notice_target': {'kind': 'report', 'item_key': 'month:2026-09'}}]
    merged = match_notices(reports, [_notice(1, 140, '9月10月')], permanent_items=permanent)
    assert not merged['matched_groups']
    assert merged['unmatched_reports'][0]['remaining_amount'] == '90.00'
    result = match_notices(reports, [_notice(1, 30, '9月')], permanent_items=permanent)
    assert result['matched_groups'][0]['match_type'] == 'auto_partial'
    assert result['unmatched_reports'][0]['remaining_amount'] == '60.00'
    assert result['due_adjustment'] == Decimal('-10.00')


def test_auto_partial_preserves_exact_balance_and_skips_conflicts():
    reports = [_report(9, '100.12'), _report(10, 0)]
    notices = [_notice(1, 20, '9月'), _notice(2, 40, '9月')]
    result = match_notices(reports, notices)
    group, = result['matched_groups']
    assert (group['match_type'], group['partial'], group['can_undo'], group['note'], group['evidence_label']) == (
        'auto_partial', True, False, None, '标题月份部分冲抵')
    row, = result['unmatched_reports']
    assert (row['item_key'], row['amount'], row['remaining_amount']) == ('month:2026-09', '100.12', '40.12')
    assert not result['unmatched_notices']
    for extra in [_notice(3, 50, '9月'), _notice(3, 5, '9月10月')]:
        assert not match_notices(reports, [*notices, extra])['matched_groups']


def test_typo_suggestion_requires_unique_amount_and_similar_core_without_consumption():
    supplier = '安徽茗泽机械租赁有限公司'
    payee = '安徽泽茗机械租赁有限公司'
    reports = [_report(10, 110, ('甲', 30), (supplier, 25))]
    notices = [_notice(1, 30, '', '甲'), _notice(2, 25, '', payee)]
    result = match_notices(reports, notices)
    key = f'supplier:2026-10:{supplier}'
    assert result['suggested_matches'] == [{
        'suggestion_id': f'typo:{key}:2', 'reason': '同月金额相等，供应商名称疑似笔误',
        'month': '2026-10', 'amount': '25.00', 'report_keys': [key], 'notice_ids': [2],
        'report_supplier': supplier, 'notice_payee': payee,
    }]
    assert result['unmatched_reports'][0]['item_key'] == key
    assert [n['id'] for n in result['unmatched_notices']] == [2]
    assert not match_notices(reports, [*notices, _notice(3, 25)])['suggested_matches']
    assert not match_notices(reports, [notices[0], _notice(2, 25, '', '江苏华信机械租赁有限公司')])['suggested_matches']
    duplicate = _report(10, 110, ('甲', 30), (supplier, 25), ('丙', 25))
    assert not match_notices([duplicate], notices)['suggested_matches']


def test_notice_matching_folds_whole_months_and_supplier_slices_without_guessing(session):
    s = session
    for ym, zero, monthly, detail in [
        ('2025-12', 100, None, {}),
        ('2026-03', 200, None, {}),
        ('2026-08', 99, None, {}),
        ('2026-09', 100, None, {'zero': [('北方机械', 20), ('其他供应商', 80)]}),
        ('2026-10', 65, 45, {'zero': [('甲机械（租赁）', 40), ('泽茗', 25)], 'monthly': [('甲机械(租赁)', 20)]}),
        ('2026-11', 90, None, {'zero': [('北方机械', 30), ('其他供应商', 60)]}),
    ]:
        if not detail:
            s.add(ProcMechManual(warehouse_name='甲', ym=ym, mech_2=zero, mech_3=monthly))
        for category, lines in detail.items():
            rows = [{'id': str(i), 'vendor': name, 'amount': str(amount)} for i, (name, amount) in enumerate(lines)]
            supplier_details(s, ym, category, rows, zero if category == 'zero' else monthly)

    add_notice(s, 'dec-a', '2025-12-02', '70.00')
    add_notice(s, 'dec-b', '2025-12-05', '30.00')
    add_notice(s, 'dec-extra', '2026-01-01', '4.00', fields={'BillName': '2025年12月租赁'})
    add_notice(s, 'mar-title', '2026-04-01', '200.00', fields={'BillName': '26年3月零租'})
    add_notice(s, 'ambiguous', '2026-04-02', '99.00', fields={'BillName': '8/9月零租'})
    add_notice(s, 'same-supplier', '2026-10-02', '60.00', payee='甲机械 (租赁)')
    add_notice(s, 'similar-spelling', '2026-10-03', '25.00', payee='茗泽')
    add_notice(s, 'cross-month-supplier', '2026-05-01', '50.00', payee='北方机械')
    add_notice(s, 'other-project', '2026-09-02', '140.00', payee='其他供应商', warehouse='乙')
    item(s, 'permanent', '8.50', relation='notice')

    state = W.reconciliation_state(s, '2026-12')
    result = assert_notice_partition(state)
    assert [(g['match_type'], g['amount']) for g in result['matched_groups']] == [
        ('same_month_total', '100.00'), ('title_month_total', '200.00'),
        ('supplier_detail', '60.00'), ('supplier_detail', '50.00'),
    ]
    assert [n['doc_no'] for n in result['unmatched_notices']] == ['dec-extra', 'ambiguous', 'similar-spelling']
    assert [(r['month'], r['kind'], r['supplier'], r['amount'], r['status_tag']) for r in result['unmatched_reports']] == [
        ('2026-11', 'supplier_detail', '其他供应商', '60.00', '宽限内'),
        ('2026-10', 'supplier_detail', '泽茗', '25.00', '已超期'),
        ('2026-10', 'month_remainder', None, '25.00', '已超期'),
        ('2026-09', 'supplier_detail', '其他供应商', '80.00', '已超期'),
        ('2026-08', 'month_total', None, '99.00', '已超期'),
    ]
    assert result['matched_groups'] == W.reconciliation_state(s, '2026-12')['monthly']['甲']['notice']['matched_groups']
    assert_notice_partition(state, '乙')


def test_manual_remainder_keeps_the_already_matched_supplier_separate(session):
    s = session
    supplier_details(s, '2026-01', 'zero', [{'id': 'a', 'vendor': '甲机械', 'amount': '60.00'}], 100)
    add_notice(s, 'title-supplier', '2026-03-01', '60.00', payee='甲机械', fields={'BillName': '26年1月零租'})
    add_notice(s, 'other-month', '2026-04-01', '40.00', payee='乙机械')
    add_notice(s, 'title-reject-global', '2026-05-01', '2.00', payee='甲机械')
    initial = assert_notice_partition(W.reconciliation_state(s))
    assert [(g['match_type'], g['amount']) for g in initial['matched_groups']] == [('supplier_detail', '60.00')]
    remainder, = initial['unmatched_reports']
    assert (remainder['item_key'], remainder['amount']) == ('remainder:2026-01', '40.00')
    notice = next(n for n in initial['unmatched_notices'] if n['doc_no'] == 'other-month')
    group = W.create_notice_match(s, {'warehouse': '甲', 'report_keys': [remainder['item_key']], 'notice_ids': [notice['id']]})
    result = assert_notice_partition(W.reconciliation_state(s))
    assert result['unmatched_reports'] == []
    assert [g['match_type'] for g in result['matched_groups']] == ['manual', 'supplier_detail']
    W.undo_notice_match(s, '甲', int(group['group_id']))
    assert assert_notice_partition(W.reconciliation_state(s)) == initial


def test_existing_notice_timing_items_can_still_be_reconciled(session):
    from app.mod06_proc.workbench_records import key, write

    s = session
    save(s, ym='2026-01')
    entry = {'id': 'old-timing', 'warehouse': '甲', 'relation': 'notice', 'kind': 'timing',
             'origin_month': '2026-01', 'expected_month': '2026-02', 'original_amount': '75.00',
             'note': '历史待补平项', 'clearings': [
                 {'id': 'old-clearing', 'amount': '5.00', 'mode': 'retrospective', 'target_month': '2026-01',
                  'note': '历史销账', 'created_at': '2026-02-03T12:00:00+08:00', 'operator': '核对员',
                  'undone_at': None, 'undone_by': None}]}
    entry['revision'] = write(s, key('reconciling-item', entry['id']), entry.copy(), 0)
    state = W.reconciliation_state(s)
    assert notice_relation(state)['unexplained'] == '-33.00'
    assert notice_relation(state)['pending'] == '-103.00'
    assert_notice_partition(state)
    old = state['reconciling_items'][0]
    assert (old['original_amount'], old['remaining_amount'], old['clearings'][0]['amount']) == ('-75.00', '-70.00', '-5.00')
    with pytest.raises(MustReportError, match='停止新增销账'):
        change(s, 'clear', entry, amount='70.00')
    with pytest.raises(MustReportError, match='先撤销'):
        change(s, 'delete', entry)
    undone = change(s, 'unclear', entry, clearing_id='old-clearing')
    assert undone['remaining_amount'] == '-75.00'
    assert undone['clearings'][0]['undone_by'] == '核对员'
    assert change(s, 'delete', undone)['deleted']
    assert notice_relation(W.reconciliation_state(s))['unexplained'] == '-103.00'


@pytest.mark.parametrize('relation', ['report', 'internal'])
def test_month_offsets_preserve_cumulative_gap_and_surface_stale_pairs(session, relation):
    s = session
    opening(s)
    edit_month(s, '2026-01', '104')
    edit_month(s, '2026-02', '94.69')
    sources = {
        'usage': [{'id': ym, 'amount': '100', 'periodName': ym} for ym in ('2026-01', '2026-02')],
        'project': [{'id': ym, 'amount': value, 'periodName': ym} for ym, value in
                    [('2026-01', '96'), ('2026-02', '105.31')]],
        'team': [],
    }
    adopt(s, sources)

    def balances(expected, stale=None):
        result = W.reconciliation_state(s)
        monthly = result['monthly']['甲']
        field = f'{relation}_remaining'
        assert {m['ym']: m[field] for m in monthly['months']} == expected
        net = next(r['unexplained'] for r in result['relations']
                   if (r['warehouse'], r['relation']) == ('甲', relation))
        assert sum(map(Decimal, expected.values())) == Decimal(net)
        assert [o['stale'] for o in monthly['month_offsets']] == ([] if stale is None else [stale])

    payload = {'warehouse': '甲', 'relation': relation, 'negative_ym': '2026-01', 'positive_ym': '2026-02'}
    balances({'2026-01': '-4.00', '2026-02': '5.31'})
    for invalid in ({'amount': '4.01'}, {'amount': '0.001'}, {'amount': '0'}, {'positive_ym': '2026-01'},
                    {'negative_ym': '2026-02', 'positive_ym': '2026-01'}, {'relation': 'notice'}):
        with pytest.raises(MustReportError):
            W.create_month_offset(s, {**payload, **invalid})
    first = W.create_month_offset(s, {**payload, 'amount': '1.25'})
    balances({'2026-01': '-2.75', '2026-02': '4.06'}, False)
    W.undo_month_offset(s, int(first['offset_id']), '甲')
    final = W.create_month_offset(s, payload)
    assert final['amount'] == '4.00'
    balances({'2026-01': '0.00', '2026-02': '1.31'}, False)
    if relation == 'report':
        edit_month(s, '2026-01', '103.50')
    else:
        sources['project'][0]['amount'] = '96.50'
        adopt(s, sources, 'changed')
    balances({'2026-01': '-3.50', '2026-02': '5.31'}, True)
    W.undo_month_offset(s, int(final['offset_id']), '甲')
    balances({'2026-01': '-3.50', '2026-02': '5.31'})
    item(s, 'permanent', '-3.50', relation=relation, quick=True)
    balances({'2026-01': '0.00', '2026-02': '5.31'})


def test_permanent_explains_only_original_amount_and_aging_changes_priority(session):
    s = session
    opening(s)
    usage(s, '100')
    edit_month(s, '2026-01', '120')
    entry = legacy_timing(s, '-20.00')
    feb = W.reconciliation_state(s, '2026-02')
    assert (feb['projects'][0]['tier'], feb['reconciling_items'][0]['aging_months']) == (3, 1)
    assert feb['reconciling_items'][0]['expected_month'] == '2026-02'
    march = W.reconciliation_state(s, '2026-03')
    assert (march['projects'][0]['tier'], march['reconciling_items'][0]['overdue']) == (2, True)
    with pytest.raises(MustReportError, match='待补平已停用'):
        change(s, 'save', entry, kind='permanent')
    change(s, 'delete', entry)
    item(s, 'permanent', '-20.00')
    assert W.reconciliation_state(s, '2026-03')['projects'][0]['tier'] == 4
    edit_month(s, '2026-02', '0.01')
    state = W.reconciliation_state(s, '2026-02')
    assert (report(state)['unexplained'], state['projects'][0]['tier']) == ('-0.01', 1)
    assert W.page_state(s, '2024-01')['reconciliations'][0]['pending'] == '-0.01'


def test_retired_legacy_actions_are_rejected(session):
    s = session
    opening(s)
    usage(s, '10')
    with pytest.raises(MustReportError, match='不支持的机械费操作'):
        W.action(s, 'ignore', {'warehouse': '甲', 'relation': 'report', 'revision': 0})
    with pytest.raises(MustReportError, match='不支持的机械费操作'):
        W.action(s, 'matter-save', {'id': 'm1', 'warehouse': '甲', 'text': '待核票号'})
    clue = W.action(s, 'reconciling-item-save', {
        'warehouse': '甲', 'relation': 'report', 'kind': 'clue', 'note': '待核票号',
        'revision': 0, 'metadata': {'凭据': ['A']},
    })
    assert clue['kind'] == 'clue' and clue['metadata'] == {'凭据': ['A']}
    finished = change(s, 'save', clue, completed=True)
    assert finished['completed'] is True
    assert finished['metadata'] == {'凭据': ['A']}
    converted = change(s, 'save', finished, kind='permanent', original_amount='4.55', origin_month='2025-12')
    assert converted['id'] == clue['id']
    assert converted['origin_month'] == '2025-12'
    assert converted['metadata'] == {'凭据': ['A']}
    assert [i['id'] for i in W.reconciliation_state(s)['reconciling_items']] == [clue['id']]


def test_retirelegacy261225_migrates_active_legacy_rows_and_drops_big_project_table(session):
    from app.mod06_proc.workbench_records import key, write

    import importlib.util
    from pathlib import Path
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import inspect as sa_inspect, text

    path = Path(__file__).resolve().parents[1] / 'alembic' / 'versions' / 'retirelegacy261225.py'
    spec = importlib.util.spec_from_file_location('retirelegacy261225', path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    conn = session.connection()
    ctx = MigrationContext.configure(conn)
    with Operations.context(ctx):
        mod.downgrade()
        assert 'analysis_big_project' in sa_inspect(conn).get_table_names()
        write(session, key('matter', 'm-active'), {
            'id': 'm-active', 'warehouse': '甲', 'text': '9月漏做4000元压路机',
            'completed': False, 'metadata': {'ref': 'x'},
        }, 0)
        write(session, key('matter', 'm-withdrawn'), {
            'id': 'm-withdrawn', 'warehouse': '甲', 'text': '已撤回事项',
            'completed': False, 'withdrawn': True,
        }, 0)
        write(session, key('ignore', '甲', 'report'), {
            'warehouse': '甲', 'relation': 'report', 'amount': '-10.00',
        }, 0)
        write(session, key('ignore', '乙', 'report'), {
            'warehouse': '乙', 'relation': 'report', 'amount': '0.00',
        }, 0)
        session.flush()
        mod.upgrade()
    assert 'analysis_big_project' not in sa_inspect(conn).get_table_names()
    leftover = session.execute(text(
        "SELECT count(*) FROM mechanical_workbench_record WHERE key LIKE 'matter:%' OR key LIKE 'ignore:%'"
    )).scalar_one()
    assert leftover == 0
    opening(session)
    usage(session, '10')
    items_out = W.reconciliation_state(session)['reconciling_items']
    by_kind = {i['kind']: i for i in items_out}
    assert set(by_kind) == {'clue', 'permanent'}
    assert by_kind['clue']['id'] == 'm-active'
    assert by_kind['clue']['note'] == '9月漏做4000元压路机'
    assert by_kind['clue']['metadata'] == {'ref': 'x'}
    assert by_kind['permanent']['original_amount'] == '10.00'
    assert by_kind['permanent']['note'] == '历史存量忽略'


def test_adoption_diff_added_changed_removed_and_moved_months(session):
    s = session
    usage(s, '100')
    sources = {'usage': [{'id': 'u', 'amount': '109.99', 'bill': 'B', 'periodName': '2026年2月', 'title': '补记'}],
               'project': [], 'team': [{'id': 't', 'amount': '90', 'approval': '91', 'periodName': '202603'}]}
    preview = adopt(s, sources, 'second')
    state = W.reconciliation_state(s)
    diff = state['i8_diffs']['甲']
    assert datetime.fromisoformat(diff['adopted_at']).tzinfo
    assert diff['previous_fetched_at'] == 'first'
    assert diff['affected_months'] == ['2026-01', '2026-02', '2026-03']
    assert diff['changed'] == [{'kind': 'usage', 'id': 'u', 'bill': 'B', 'title': '补记', 'month': '2026-02',
                                'before_month': '2026-01', 'before_amount': '100.00', 'after_amount': '109.99',
                                'before_approval': None, 'after_approval': None}]
    assert diff['added'] == [{'kind': 'team', 'id': 't', 'bill': '', 'title': '', 'month': '2026-03',
                              'amount': '90.00', 'approval': '91.00'}]
    assert diff['removed'] == [{'kind': 'project', 'id': 'p', 'bill': '', 'title': '', 'month': '2026-01',
                                'amount': '100.00', 'approval': None}]
    affected = {m['ym'] for m in state['monthly']['甲']['months'] if m['has_recent_change']}
    assert affected == set(diff['affected_months'])
    for field in ('added', 'changed', 'removed', 'affected_months'):
        assert preview['projects'][0]['diff'][field] == diff[field]
    assert 'adopted_at' not in preview['projects'][0]['diff']
    old = W.state(s)['i8']
    repeat = adopt(s, sources, 'same-bills-new-fetch')
    assert repeat['projects'][0]['changed'] is False
    assert repeat['projects'][0]['diff']['affected_months'] == []
    assert W.state(s)['i8'] == old
    assert W.reconciliation_state(s)['i8_diffs']['甲'] == diff


def test_preview_shows_both_relation_impacts_and_original_unmapped_period(session):
    s = session
    opening(s, '120.00')
    adopt(s, {'usage': [{'id': 'u', 'amount': '100', 'periodName': '2026-11'}],
              'project': [{'id': 'p', 'amount': '80', 'periodName': '2026-11'}], 'team': []})
    legacy_timing(s, '-20.00')
    legacy_timing(s, '-20.00', name='legacy-internal', relation='internal')
    sources = {'usage': [{'id': 'u', 'amount': '109', 'periodName': '2026-12', 'periodKey': 'unverified'},
                         {'id': 'unknown', 'amount': '1', 'periodName': '未知', 'periodKey': 'unknown'}],
               'project': [{'id': 'p', 'amount': '95', 'periodName': '2026-11'}], 'team': []}
    result = W.i8_preview(s, {'projects': [{'warehouse': '甲', 'sources': sources,
                                          'complete': dict.fromkeys(R.KINDS, True)}]})
    project, = result['projects']
    assert project['diff']['affected_months'] == ['2026-11', '2026-12', 'unmapped']
    assert project['diff']['unmapped_count'] == 1
    unknown, = project['unmapped_bills']
    assert (unknown['id'], unknown['amount'], unknown['periodName'], unknown['periodKey']) == (
        'unknown', '1.00', '未知', 'unknown')
    assert project['impact'] == {'report': {'delta': '10.00', 'needs_clearing_review': True},
                                 'internal': {'delta': '5.00', 'needs_clearing_review': True}}
    assert R.VERIFIED_CYCLES.get('unverified') is None
    assert report(W.reconciliation_state(s))['raw'] == '-20.00'


def test_cycle_and_bill_overrides_preserve_monthly_identity_and_real_details(session):
    s = session
    opening(s, '85.06', '85.06', reference_months={'2025-10': {'mech_2': '15.55'}})
    save(s, ym='2026-01')
    save(s, ym='2026-01', cat='monthly')
    docs = [{'id': str(i), 'periodKey': '370000000000' + suffix, 'amount': '10.01'} for i, suffix in
            enumerate(['0360', '0418', '0419', '0420', '0421'])]
    docs[2]['title'] = '6月使用费'
    docs.append({'id': 'x', 'amount': '0.11', 'periodKey': 'future', 'periodName': '',
                 'title': '7月', 'updatedAt': '2026-07-02', 'billDate': '2026-07-02'})
    adopt(s, {'usage': docs, 'team': [], 'project': []})

    def breakdown():
        state = W.reconciliation_state(s, '2024-05')
        monthly = state['monthly']['甲']
        hist, months, unknown = monthly['i6_history'], monthly['months'], monthly['unmapped_bills']
        assert (hist['opening_remainder'], hist['report_total'], hist['cutoff_month']) == ('69.51', '85.06', '2025-11')
        assert Decimal(hist['diff']) + sum(Decimal(m['report_diff']) for m in months) + Decimal(
            unknown['usage_total']) == Decimal(report(state)['raw'])
        return {m['ym']: m for m in months}, unknown

    months, unknown = breakdown()
    assert list(months) == ['2026-04', '2026-03', '2026-02', '2026-01', '2025-12']
    assert [m['bills']['usage'][0]['id'] for m in months.values()] == ['4', '3', '2', '1', '0']
    assert months['2026-02']['bills']['usage'][0]['cross_month_hint']
    assert not months['2026-01']['bills']['usage'][0]['cross_month_hint']
    assert months['2026-01']['report']['detail_counts'] == {'zero': 1, 'monthly': 1}
    assert months['2026-01']['report_details']['zero'][0]['device'] == '升降车'
    assert (unknown['usage'][0]['id'], unknown['usage_total']) == ('x', '0.11')
    W.action(s, 'i8-period-map', {'revision': 0, 'cycle_keys': {'future': '2026-12'}})
    assert breakdown()[0]['2026-12']['i8']['usage'] == '0.11'
    with pytest.raises(MustReportError):
        W.action(s, 'i8-period-map', {'revision': 0, 'cycle_keys': {'future': ''}})
    W.action(s, 'i8-period-map', {'revision': 1, 'bills': {'甲:usage:x': '2025-11'}})
    assert '2026-12' not in breakdown()[0]
    W.action(s, 'i8-period-map', {'revision': 2, 'bills': {'甲:usage:x': ''}, 'cycle_keys': {'future': None}})
    assert breakdown()[1]['usage_total'] == '0.11'
    with pytest.raises(MustReportError):
        W.action(s, 'i8-period-map', {'revision': 3, 'periodKey': 'future', 'ym': '2026-13'})


def test_annual_archive_reference_and_explicit_clears():
    history = {'base_month': '2026-09', 'annual_rows': [{'category': 'zero', 'source': {'year': 2026},
               'cells': {'C': '9999', 'D': '10', 'O': '20', 'P': '30', 'AA': '40', 'AH': '99'}}],
               'reference_at': {'2026-09': {'2026-03': {'mech_2': '72'}, '2026-02': {'mech_2': '4850.00'}}},
               'reference_months': {'2026-03': {'mech_2': '71'}, '2026-02': {'mech_2': '4850.00'}},
               'effective_base': {'2026-02': {'mech_2': '4850.00'}},
               'original_months': {'2025-05': {'mech_2': '60', 'mech_3': '61'}}}
    effective = [{'ym': '2025-01', 'values': {'mech_2': '2'}}, {'ym': '2025-05', 'values': {'mech_2': None},
                  'sources': {'mech_2': {'basis': {'amount': None}}}},
                 {'ym': '2026-02', 'values': {'mech_2': None}}]
    amounts = R.annual_values(history, effective, 'zero')
    assert amounts == {k: Decimal(v) for k, v in [('2023-02', 99), ('2025-01', 2), ('2025-12', 20),
                                                   ('2026-01', 30), ('2026-03', 72), ('2026-12', 40)]}
    assert R.annual_values(history, effective, 'monthly') == {'2025-05': Decimal(61)}
    history['annual_rows'][0]['source'] = {}
    del history['base_month']
    with pytest.raises(MustReportError, match='年份依据'):
        R.annual_values(history, effective, 'zero')


def test_i8_dates_are_optional_evidence_and_conflicting_cycles_are_unmapped():
    raw = {'phid': 'i', 'phid_pc': 'p', 'bill_dt': '2026-12-01', 'app_dt': '2026-12-15'}
    clean = normalize(raw, 'usage')
    assert (clean['billDate'], clean['approvedAt']) == (raw['bill_dt'], raw['app_dt'])
    assert 'billDate' not in normalize({'phid': 'i', 'phid_pc': 'p'}, 'usage')
    assert R.bill_month('甲', 'usage', clean, {}) == 'unmapped'
    for ym in ['2026-11', '2026年11月', '202611']:
        assert R.bill_month('甲', 'usage', {**clean, 'periodName': ym}, {}) == '2026-11'
    assert R.bill_month('甲', 'usage', {**clean, 'periodName': '202610', 'periodKey': '3700000000000428'}, {}) == 'unmapped'
    for i in range(1, 13):
        assert R.bill_month('甲', 'usage', {**clean, 'periodName': f'{i:02}', 'periodKey': str(3700000000000417+i)}, {}) == f'2026-{i:02}'
    assert R.bill_month('甲', 'usage', {**clean, 'periodName': '12', 'periodKey': '3700000000000429'}, {}) == '2026-12'
    assert R.bill_month('甲', 'usage', {**clean, 'periodName': '2026年的第一个季度', 'periodKey': '3700000000000430'}, {}) == 'unmapped'
    assert R.bill_month('甲', 'usage', {**clean, 'periodName': '01', 'periodKey': '3700000000000487'}, {}) == '2027-01'
    assert R.bill_month('甲', 'usage', {**clean, 'periodName': '12', 'periodKey': '3700000000000498'}, {}) == '2027-12'
    assert R.bill_month('甲', 'usage', {**clean, 'periodName': '12', 'periodKey': '3700000000000706'}, {}) == '2030-12'


def test_export_bytes_keep_confirmed_cumulatives_and_both_detail_formulas():
    data = sample()
    data['summary'][0]['cumulative'] = {'zero': '1200.23', 'monthly': '38.19', 'internal': '9.01'}
    data['effective'][0]['values'].update(mech_2='99.00', mech_3='32.10')
    data['details'].append({'warehouse': '甲', 'category': 'monthly', 'rows': [{'device': '吊车', 'amount': '32.10',
                            'net': '30.00'}], 'totals': {'gross': '32.10', 'net': '30.00'}})
    wb = export.build(data)
    stream = workbook_bytes(wb)
    wb.close()
    formulas = load_workbook(BytesIO(stream))
    cached = load_workbook(BytesIO(stream), data_only=True)
    try:
        assert formulas.sheetnames == ['工程公司汇总表', '零租设备月报表', '包月外租设备月报']
        assert all('年度汇总' not in str(c.value) and '#REF!' not in str(c.value)
                   for workbook in (formulas, cached) for sheet in workbook for row in sheet for c in row)
        for col, expected in [('E', '1200.23'), ('F', '38.19'), ('H', '9.01')]:
            assert formulas.worksheets[0][col+'6'].data_type == 'n'
            assert Decimal(str(cached.worksheets[0][col+'7'].value)) == Decimal(expected)
        for col, formula, value in [('J', "='零租设备月报表'!G5", '99.00'), ('K', "='包月外租设备月报'!H5", '32.10')]:
            assert formulas.worksheets[0][col+'6'].value == formula
            assert Decimal(str(cached.worksheets[0][col+'7'].value)) == Decimal(value)
    finally:
        formulas.close()
        cached.close()


def test_seeded_accounting_across_revisions_and_reversals(session):
    s = session
    rng = Random(619)
    opening(s)
    usage_amount = Decimal('10.00')
    usage(s, str(usage_amount))
    month_values, ledger, seen = {}, {}, set()
    for step in range(110):
        operations = ['new', 'month', 'adopt']
        if ledger:
            operations += ['convert', 'delete', 'edit']
        if ledger:
            operations.append('conflict')
        untried = [o for o in operations if o not in seen]
        op = rng.choice(untried or operations)
        seen.add(op)
        value = Decimal(rng.randint(1, 19000)).scaleb(-2)
        if op == 'new':
            value *= rng.choice((-1, 1))
            entry = item(s, 'permanent', str(value))
            ledger[entry['id']] = {'kind': 'permanent', 'amount': value, 'receipt': entry}
        elif op == 'month':
            ym = f'2026-{rng.randint(1, 3):02}'
            edit_month(s, ym, str(value))
            month_values[ym] = value
        elif op == 'adopt':
            usage_amount = value
            usage(s, str(value), str(step))
        elif op == 'conflict':
            model = rng.choice(list(ledger.values()))
            stale = {**model['receipt'], 'revision': model['receipt']['revision'] - 1}
            with pytest.raises(MustReportError):
                change(s, 'save', stale, note='过期版本')
        else:
            k = rng.choice(list(ledger))
            model = ledger[k]
            if op == 'delete':
                change(s, 'delete', model['receipt'])
                del ledger[k]
            else:
                kind = (rng.choice([v for v in ('permanent', 'clue') if v != model['kind']])
                        if op == 'convert' else model['kind'])
                amount = None if kind == 'clue' else value * rng.choice((-1, 1))
                receipt = change(s, 'save', model['receipt'], kind=kind,
                                 original_amount=str(amount) if amount is not None else None)
                model.update(kind=kind, amount=amount, receipt=receipt)
        state = W.reconciliation_state(s, '2026-03')
        assert {i['id'] for i in state['reconciling_items']} == set(ledger)
        row = report(state)
        expected_raw = usage_amount - sum(month_values.values())
        permanent = sum(v['amount'] for v in ledger.values() if v['kind'] == 'permanent')
        assert [Decimal(row[k]) for k in ('raw', 'open_timing_total', 'permanent_total', 'unexplained')] == [
            expected_raw, 0, permanent, expected_raw - permanent]
        for relation in state['relations']:
            if relation['raw'] is None:
                assert relation['unexplained'] is None
            else:
                assert Decimal(relation['raw']) == sum(Decimal(relation[k]) for k in
                                                        ('open_timing_total', 'permanent_total', 'unexplained'))
    assert seen == {'new', 'month', 'adopt', 'convert', 'delete', 'edit', 'conflict'}


def test_missing_basis_empty_warehouse_and_bill_attention(session):
    s = session
    state = W.reconciliation_state(s)
    assert [(p['tier'], p['has_data']) for p in state['projects']] == [(4, False), (4, False)]
    assert report(state)['unexplained'] is None
    opening(s)
    edit_month(s, '2026-02', '10')
    assert W.reconciliation_state(s)['projects'][0]['tier'] == 2
    adopt(s, {'usage': [{'id': 'u', 'amount': '10'}], 'project': [],
              'team': [{'id': 't', 'amount': '9.95', 'approval': '10'}]})
    assert W.reconciliation_state(s)['projects'][0]['tier'] == 2
    W.action(s, 'document-ignore', {'warehouse': '甲', 'document_id': 't', 'revision': 0})
    assert W.reconciliation_state(s)['projects'][0]['tier'] == 4

@pytest.mark.parametrize(('raw', 'timing', 'review'), [
    ('0.00', '8.00', True), ('2.00', '8.00', True), ('12.00', '-8.00', True),
    ('-12.00', '-8.00', False), ('8.00', '8.00', False), (None, '8.00', False)])
def test_clearing_review_uses_sign_and_absolute_balance(raw, timing, review):
    account = R.account(raw, [{'kind': 'timing', 'remaining_amount': timing, 'status': 'open'}])
    assert account['needs_clearing_review'] is review


def test_old_amount_only_snapshot_carries_undated_remainder(session):
    from app.mod06_proc.workbench_records import key, write

    opening(session, '13.02', '4.10')
    write(session, key('i8', '甲'), {'warehouse': '甲', 'totals': {'usage': '7.09'}}, 0)
    state = W.reconciliation_state(session)
    monthly = state['monthly']['甲']
    assert monthly['unmapped_bills']['settlement_plus_approval_total'] is None
    assert monthly['unmapped_bills']['undetailed_totals'] == {'usage': '7.09'}
    assert Decimal(monthly['i6_history']['diff']) + Decimal(monthly['unmapped_bills']['usage_total']) == Decimal(
        report(state)['raw'])
