"""真实API、费用服务和成品工作簿核对月度用油及显式旧值接续。"""
from decimal import Decimal
from uuid import uuid4

import openpyxl
import pytest

pytestmark = pytest.mark.db

from app.core.db import session_scope
from app.core.errors import MustReportError
from app.mod01_projects.models import Project
from app.mod09_fee import oil_linkage, service as fees
from app.mod09_fee.models import FeeItem, FeeManualItem, FeeOilBinding
from app.mod09_fee.oil_linkage import OIL_NAME
from app.mod13_oilcard import linkage
from app.mod13_oilcard.models import OilFeeCustom
from tests.test_oilcard_archives import create, scene as scene
from tests.test_oilcard_ledger import entry, saved_opening


def row(client, project, ym='2026-10'):
    result = client.get('/api/m13/linkage', params={'ym': ym})
    assert result.status_code == 200, result.text
    return next(item for item in result.json()['rows'] if item['project_id'] == project)


def save(client, current, amount, remark=''):
    result = client.put(f"/api/m13/linkage/{current['project_id']}/{current['ym']}/fee", json={
        'amount': amount, 'remark': remark, 'version': current['version']})
    assert result.status_code == 200, result.text
    return result.json()['item']


def enable(client, project):
    result = client.post(f'/api/m13/linkage/{project}/enable')
    assert result.status_code == 200, result.text
    assert result.json()['enabled']


def test_promoting_a_historical_placeholder_does_not_enable_linkage(scene):
    client, _ = scene
    name = '__historical_oil_project_' + uuid4().hex
    with session_scope() as session:
        project = Project(project_type='normal', name_full=name, warehouse_name='未建仓-旧项目')
        session.add(project)
        session.flush()
        pid = project.id

    promoted = client.post('/api/m01/promote', json={'project_id': pid, 'warehouse_name': name, 'full_name': name})
    assert promoted.status_code == 200, promoted.text
    current = row(client, pid)
    assert not current['enabled']
    assert not current['big']['enabled']


def test_manual_historical_linkage_remains_a_project_deletion_reference(scene):
    client, (project, _) = scene
    enable(client, project)
    big_enabled = client.post(f'/api/m13/linkage/{project}/big/enable')
    assert big_enabled.status_code == 200, big_enabled.text
    deleted = client.delete(f'/api/m01/projects/{project}', params={'confirmed': 'true'})
    assert deleted.status_code >= 400, deleted.text
    current = row(client, project)
    assert current['enabled']
    assert current['big']['enabled']


def test_unreadable_binding_evidence_blocks_project_deletion(scene):
    client, (project, _) = scene
    enable(client, project)
    with session_scope() as session:
        session.query(FeeOilBinding).filter_by(project_id=project).one().reviewed_json = 'unreadable'
    deleted = client.delete(f'/api/m01/projects/{project}', params={'confirmed': 'true'})
    assert deleted.status_code == 400
    assert '用油接续依据' in deleted.text


def test_rejected_conversion_keeps_callers_transaction_and_leaves_no_partial_binding(scene):
    _, (project, _) = scene
    with session_scope() as session:
        item_id, _ = legacy_item(session, project, amount='100')
        session.add(FeeManualItem(fee_item_id=item_id, project_id=project, item_name='工程用油', ym='2026-11', amount=Decimal('200')))
        session.flush()
        reviewed = oil_linkage.review(session, project_id=project)
        converted = [{'ym': '2026-10', 'amount': '10', 'remark': ''},
            {'ym': '2026-11', 'amount': 'invalid', 'remark': ''}]
        with pytest.raises(MustReportError):
            linkage.enable_fee(session, project_id=project, fee_item_id=item_id,
                reviewed_items=reviewed, converted_customs=converted, source_note='核对失败反例')
        assert not fees.oil_linkage_status(session, project_id=project)['enabled']
        assert session.query(OilFeeCustom).filter_by(project_id=project).count() == 0
        assert oil_linkage.review(session, project_id=project) == reviewed
        converted[1]['amount'] = '20'
        assert linkage.enable_fee(session, project_id=project, fee_item_id=item_id,
            reviewed_items=reviewed, converted_customs=converted, source_note='有效核对')['enabled']


def test_monthly_result_adjustments_transfers_invoice_exclusion_and_export(scene, tmp_path, monkeypatch):
    client, (project, other) = scene
    first = create(client, 'accounts', project_id=project, name='第一账户')
    second = create(client, 'accounts', project_id=project, name='同项目账户')
    target = create(client, 'accounts', project_id=other, name='另一项目')
    entry(client, first, '10000', date_text='2026-10-01')
    entry(client, second, '200', kind='adjustment', date_text='2026-10-31')
    entry(client, first, '9000', date_text='原始数据')
    entry(client, first, '8000', date_text='2026-11-01')
    entry(client, first, '70', date_text='2025-12-31')
    with session_scope() as session:
        saved_opening(session, source_key='fee-opening', source_note='合成已核期初', account_id=first['id'],
            project_id=project, amount='500', cutoff_ym='2025-11', confirmed=True)
        # 开票仅参与核对，绝不冲减报表充值。
        from app.mod13_oilcard.models import OilInvoice, OilInvoiceAllocation
        invoice = OilInvoice(invoice_no='461-isolated', status='registered', amount=Decimal('3000'))
        session.add(invoice)
        session.flush()
        session.add(OilInvoiceAllocation(invoice_id=invoice.id, account_id=first['id'], project_id=project, amount=Decimal('3000')))
    assert row(client, project)['recharge_amount'] == '10200.00'
    enable(client, project)
    current = save(client, row(client, project), '50', '当月额外费用')
    assert current['fee_amount'] == '10250.00'
    next_month = row(client, project, '2026-11')
    assert next_month['custom_amount'] is None
    assert next_month['remark'] == ''
    assert next_month['fee_amount'] == '8000.00'
    assert save(client, next_month, '-20', '次月减少')['fee_amount'] == '7980.00'
    assert save(client, row(client, project, '2026-11'), '0', '真实零')['custom_amount'] == '0.00'
    transfer = client.post('/api/m13/ledger/transfers', json={'request_id': str(uuid4()),
        'out_project_id': project, 'out_account_id': first['id'], 'in_project_id': other,
        'in_account_id': target['id'], 'amount': '30', 'date_text': '2026-10-15'})
    assert transfer.status_code == 200, transfer.text
    assert row(client, project)['fee_amount'] == '10220.00'
    assert row(client, other)['recharge_amount'] == '30.00'
    with session_scope() as session:
        data = fees.build_year_data(session, year='2026', project='__oilcard_a__')
        oil = next(item for item in data['rows'] if item['item'] == OIL_NAME)
        assert oil['prior'] == Decimal('70')
        assert oil['months'][9] == Decimal('10220')
        assert not oil['manual']
        assert not oil.get('item_id')
        assert fees.build_year_data(session, year='2026', project='__oilcard_a__')['months'][9] == Decimal('10220')
        export = fees.build_export_data(session, end_ym='2026-10', project='__oilcard_a__')
        exported = next(item for item in export['rows'] if item['item'] == OIL_NAME)
        assert exported['months'][-1] == Decimal('10220')
        assert exported['total'] == Decimal('10290')
        from app.report_export import service as exports
        monkeypatch.setattr(exports, 'EXPORT_ROOT', tmp_path)
        path = exports.export_ledger(session, ['__oilcard_a__'], ym='2026-10')
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        sheet = workbook['特殊费用月报表']
        month_col = next(cell.column for cell in sheet[2] if cell.value == '2026-10')
        oil_row = next(values for values in sheet.iter_rows() if values[0].value == OIL_NAME)
        assert oil_row[month_col - 1].value == 10220
        assert oil_row[-1].value == 10290
    finally:
        workbook.close()


def legacy_item(session, project, name='工程用油', ym='2026-10', amount='12000'):
    item = FeeItem(project_id=project, name=name)
    session.add(item)
    session.flush()
    monthly = FeeManualItem(fee_item_id=item.id, project_id=project, item_name=name, ym=ym, amount=Decimal(amount))
    session.add(monthly)
    session.flush()
    return item.id, monthly.id
