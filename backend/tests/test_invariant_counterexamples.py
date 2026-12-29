"""Track 4 counterexamples at the payment, import, report and ledger boundaries."""
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal

from openpyxl import load_workbook
import pytest

pytestmark = pytest.mark.db
from sqlalchemy import select

from app.core import db, period, timing
from app.core.errors import MustReportError
from app.mod01_projects.domain import resolve_ownership
from app.mod01_projects.models import Project
from app.mod02_i8 import source_cache
from app.mod03_notice import domain as notices
from app.mod03_notice.models import PaymentNotice
from app.mod06_proc import workbench
from app.mod08_inv import fetch_service, importer
from app.mod08_inv.models import InvDetail
from app.mod09_fee import domain as fees
from app.mod11_jc import domain as jc
from app.mod11_jc.fetch_service import match_projects
from app.mod11_jc.models import JcInvoice, JcPayment
from app.report_export import mechanical_export
from tests import test_acc_inv_fetch as inventory
from tests.m05_helpers import make_project
from tests.test_audit_payment_contract import _paid, _pay, http_case as http_case
from tests.test_inventory_adjustment_values import source_row
from tests.test_mechanical_export import sample
from tests.test_mechanical_reconciliation import change, legacy_timing
from tests.test_mechanical_workbench import session as session


@pytest.mark.parametrize('invalid', ['missing', 'excluded', 'i8_revoked'])
def test_db_one_invalid_selection_leaves_batch_unpaid(http_case, invalid):
    client, ids, _, _ = http_case
    selected = ids.copy()
    if invalid == 'missing':
        selected[1] = -325
    else:
        with db.session_scope() as s:
            setattr(s.get(PaymentNotice, selected[1]), invalid, True)
    result = _pay(client, selected).json()
    assert _paid(ids) == []
    assert result['ok'] is False and result['created'] == []


def test_duplicate_normal_project_names_leave_both_fetches_pending():
    a = make_project(1, '甲仓', name_full=' 同名项目')
    b = make_project(2, '乙仓', name_full='同名项目 ')
    row = {'project_name': '同名项目'}
    for projects in ([a, b], [b, a]):
        decision = resolve_ownership(name_full=row['project_name'], projects=projects)
        assert not decision.settled and decision.target_id is None
        assert decision.matched_ids == [1, 2]
        assert notices.still_unsettled([row], projects)[0]['kind'] == decision.kind
        result = match_projects([row], projects)
        assert result['matched'] == [] and len(result['unmatched']) == result['multi'] == 1
    assert resolve_ownership(name_full=row['project_name'], projects=[a, a]).target_id == a.id


@pytest.mark.parametrize('month', [0, 13, 11.9, '11.9'])
def test_inventory_import_rejects_invalid_source_month(month):
    with pytest.raises(MustReportError):
        importer.parse_rows(inventory._xlsx([inventory._row(month=month)]))


def test_db_inventory_fetch_rejects_mixed_period_before_replacing_rows(rollback_db, tmp_path, monkeypatch):
    monkeypatch.setattr(source_cache, 'DIR', tmp_path)
    wh = '混月验证仓'
    with db.session_scope() as s:
        s.add(Project(warehouse_name=wh, name_full=wh, phid='3700000000000123'))

    def fetch(content, ym):
        return fetch_service.run_fetch(year_month=ym, confirmed=True, operator='测试员',
                                       client_factory=object, export=lambda *_: content)

    originals = {}
    for month in (8, 9):
        ym = f'2026-{month:02}'
        originals[ym] = inventory._xlsx([inventory._row(month=month, wh=wh, doc_no=f'原单{month}')])
        assert fetch(originals[ym], ym)['ok']
    mixed = inventory._xlsx([inventory._row(month=m, wh=wh, doc_no=f'新单{m}') for m in (8, 9)])
    result = fetch(mixed, '2026-08')
    with db.session_scope() as s:
        assert set(s.scalars(select(InvDetail.doc_no).where(InvDetail.warehouse_name == wh))) == {'原单8', '原单9'}
    assert not result['ok'] and '2026-09' in result['message']
    assert source_cache.load('inv', '2026-08') == originals['2026-08']


def test_project_rounding_agrees_in_saved_workbook(tmp_path):
    data = sample()
    data['effective'][0]['values']['mech_2'] = '1.01'
    detail = data['details'][0]
    detail['totals'] = {'gross': '1.01', 'net': '1.01'}
    detail['rows'] = [{'device': '吊车', 'amount': '1.005', 'net': '1.005'}]
    for key in ('projects', 'effective', 'summary', 'histories', 'details'):
        data[key].append({**deepcopy(data[key][0]), 'warehouse': '乙'})
    path = mechanical_export.export(data, tmp_path)
    cached = load_workbook(path, data_only=True)
    formulas = load_workbook(path)
    try:
        company, zero, _ = cached.worksheets
        assert company['J8'].value == zero['G9'].value == 2.02
        assert zero['G6'].value == zero['G8'].value == 1.005
        for column in ('G', 'I'):
            for subtotal in (5, 7):
                assert zero[f'{column}{subtotal}'].value == 1.01
                assert 'ROUND(SUM(' in formulas.worksheets[1][f'{column}{subtotal}'].value
    finally:
        cached.close()
        formulas.close()


@pytest.mark.parametrize(('mode', 'target'), [
    ('retrospective', '2026-02'), ('prospective', '2025-12'), ('prospective', '2026-01'),
])
def test_db_disabled_clearing_keeps_legacy_balance(session, mode, target):
    entry = legacy_timing(session, '20.00')
    with pytest.raises(MustReportError, match='停止新增销账'):
        change(session, 'clear', entry, mode=mode, target_month=target, amount='8', note='复核')
    workbench.action(session, 'settings', {'shown_projects': ['甲'], 'revision': 0})
    saved, = workbench.reconciliation_state(session)['reconciling_items']
    assert saved['clearings'] == [] and saved['revision'] == entry['revision']
    assert saved['remaining_amount'] == '20.00'


@pytest.mark.parametrize(('mode', 'target'), [('retrospective', '2026-01'), ('prospective', '2026-02')])
def test_db_legacy_clearing_requires_undo_before_withdrawal(session, mode, target):
    clearing = {'id': 'old', 'mode': mode, 'target_month': target, 'amount': '-8.00',
                'note': '复核', 'operator': '原经办人', 'created_at': '2026-02-03T12:00:00+08:00',
                'undone_at': None, 'undone_by': None}
    entry = legacy_timing(session, '20.00', clearings=[clearing])
    with pytest.raises(MustReportError, match='待补平已停用'):
        change(session, 'save', entry, origin_month='2026-02')
    with pytest.raises(MustReportError, match='先撤销'):
        change(session, 'delete', entry)
    workbench.action(session, 'settings', {'shown_projects': ['甲'], 'revision': 0})
    saved, = workbench.reconciliation_state(session)['reconciling_items']
    assert saved['origin_month'] == '2026-01' and saved['clearings'] == [{**clearing, 'amount': '8.00'}]
    assert saved['revision'] == entry['revision']
    undone = change(session, 'unclear', entry, clearing_id='old')
    assert undone['remaining_amount'] == '20.00'
    assert undone['clearings'][0]['undone_by'] == '核对员'
    assert change(session, 'delete', undone)['deleted']


@pytest.mark.parametrize('parse', [fees.parse_amount, jc.parse_amount])
@pytest.mark.parametrize(('raw', 'expected'), [('1.005', '1.01'), ('0.005', '0.01')])
def test_amounts_round_half_up(parse, raw, expected):
    assert parse(raw) == Decimal(expected)


@pytest.mark.parametrize('parse', [fees.parse_amount, jc.parse_amount])
@pytest.mark.parametrize('raw', ['NaN', 'Infinity', '-Infinity'])
def test_money_input_rejects_nonfinite(parse, raw):
    with pytest.raises(ValueError):
        parse(raw)


def test_fee_annual_total_rejects_nonfinite_stored_amount():
    with pytest.raises(ValueError):
        fees.annual_rows(year='2026', project_key='甲', inv_rows=[],
                         items=[{'name': '运费', 'ym': '2026-01', 'amount': Decimal('NaN')}])


@pytest.mark.parametrize('validate', [jc.invoice_problem, jc.payment_problem])
def test_jc_date_must_exist_on_calendar(validate):
    assert validate('2026-02-30', '1.00')
    assert validate('2025-02-29', '1.00')
    assert validate('2024-02-29', '1.00') is None


def test_db_jc_stores_the_validated_date(http_case):
    client, _, _, project = http_case
    cid = client.post('/api/m11/add', json={'project_key': project, 'contract_amt': '10'}).json()['id']
    payload = {'id': cid, 'date': ' 2024-02-29 ', 'amount': '1.005'}
    for endpoint, model, field in [('invoice', JcInvoice, 'invoice_date'), ('payment', JcPayment, 'pay_date')]:
        reply = client.post(f'/api/m11/{endpoint}/add', json=payload).json()
        assert reply['ok']
        with db.session_scope() as s:
            saved = s.get(model, reply['id'])
            assert saved is not None
            assert (getattr(saved, field), saved.amount) == ('2024-02-29', Decimal('1.01'))


def test_default_month_at_beijing_new_year(monkeypatch):
    instant = datetime(2026, 12, 31, 16, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    class LocalDate(date):
        @classmethod
        def today(cls):
            return instant.date()

    monkeypatch.setattr(period, 'datetime', Clock)
    monkeypatch.setattr(period, 'date', LocalDate)
    monkeypatch.setattr(timing, 'datetime', Clock)
    assert period.default_period('notice') == '2027-01'
    assert period.default_period('inventory') == '2026-12'
    assert period.export_filename('流水', '') == '流水-2027-01'


def test_db_inventory_adjustment_round_trips_exact_cents(http_case):
    client = http_case[0]
    before, after = '70368744177664.01', '9999999999999999.99'
    with db.session_scope() as s:
        source = source_row(s)
        source.amount = Decimal(before)
        row_id = source.id
    result = client.post('/api/m08/adjust', json={'row_id': row_id, 'amount': after, 'remark': '核分'}).json()
    listing = client.get('/api/m08/inventory').json()
    adjustment = next(a for a in listing['adjustments'] if a['row_id'] == row_id)
    for receipt in (result, adjustment):
        assert (receipt['before_amount'], receipt['amount']) == (before, after)
    row = next(r for r in listing['rows'] if r['id'] == row_id)
    assert (row['amount'], row['adj_amount']) == (before, after)
