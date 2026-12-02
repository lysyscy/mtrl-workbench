"""Real receipt API, cross-upload identities, money and durable original recovery."""
from hashlib import sha256
import json
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.core.db import session_scope
from app.mod13_oilcard.invoice_pdf import recognize_pdf
from app.mod13_oilcard.models import OilContinuationSource, OilInvoice, OilInvoiceAllocation, OilInvoiceRetirement
from tests.oilcard_invoice_samples import CARD, NUMBER, invoice_pdf
from tests.test_oilcard_archives import create, edit, scene as scene
from tests.test_oilcard_ledger import entry, saved_opening, summary


def receive(client, content):
    response = client.post('/api/m13/invoices/receive', files={'file': ('original.pdf', content, 'application/pdf')})
    assert response.status_code == 200, response.text
    return response.json()


def invoices(client):
    response = client.get('/api/m13/invoices')
    assert response.status_code == 200, response.text
    return response.json()


def setup_account(client, project):
    card = create(client, 'cards', card_no=CARD)
    return create(client, 'accounts', name='合成收票账户', project_id=project, card_id=card['id'])


def test_receipt_actual_pdf_reconciliation_repeat_and_original(scene):
    client, (project, _) = scene
    account = setup_account(client, project)
    entry(client, account, '10000')
    entry(client, account, '200', kind='adjustment')
    content = invoice_pdf()
    first = receive(client, content)
    row, original = first['item'], first['original']
    assert row['status'] == 'registered'
    assert (row['invoice_no'], row['invoice_date'], row['amount'], row['card_no']) == (NUMBER, '2026-10-31', '3000.00', CARD)
    assert row['allocations'][0]['account_id'] == account['id']
    assert summary(client)['rows'][0]['total_amount'] == '10200.00'
    assert summary(client)['rows'][0]['invoiced_amount'] == '3000.00'
    assert summary(client)['rows'][0]['difference_amount'] == '7200.00'
    same = receive(client, content)
    assert same['item'] == row and same['original'] == original and same['receipt_status'] == 'duplicate'
    duplicate = receive(client, invoice_pdf(variant='重复输入合成测试'))
    assert duplicate['original']['outcome'] == 'duplicate'
    assert duplicate['original']['id'] != original['id']
    assert duplicate['item']['originals'][0]['id'] == original['id']
    assert invoices(client)['total_amount'] == '3000.00'
    assert len(invoices(client)['invoices']) == 1
    digest = sha256(content).hexdigest()
    assert client.get(f'/api/m13/invoices/receipts/{digest}').json()['received'] is True
    assert client.get('/api/m13/invoices/receipts/' + '0' * 64).json() == {'received': False, 'original': None}
    downloaded = client.get(f"/api/m13/invoices/originals/{original['id']}?download=true")
    assert downloaded.content == content
    from urllib.parse import unquote
    filename = unquote(downloaded.headers['X-Export-Filename'])
    assert filename == f'甲 {CARD[-3:]} 3000.00 {NUMBER}.pdf'
    assert downloaded.headers['Content-Type'] == 'application/pdf'
    assert 'attachment' in downloaded.headers['Content-Disposition']
    assert 'inline' in client.get(f"/api/m13/invoices/originals/{original['id']}").headers['Content-Disposition']
    client.cookies.clear()
    assert client.post('/api/m13/invoices/receive', files={'file': ('x.pdf', content)}).status_code == 401
    assert invoices(client)['total_amount'] == '3000.00'


def test_export_selected_originals_uses_current_attribution_and_exact_bytes(scene):
    client, (project, other) = scene
    setup_account(client, project)
    second_number = '20261031000000000002'
    first_pdf, second_pdf = invoice_pdf(), invoice_pdf(number=second_number)
    first = receive(client, first_pdf)['item']
    second = receive(client, second_pdf)['item']
    receive(client, invoice_pdf(number='20261031000000000003'))
    account = create(client, 'accounts', project_id=other, name='导出归属更正')
    changed = client.put(f"/api/m13/invoices/{first['id']}/allocations", json={
        'version': first['version'],
        'allocations': [{'project_id': other, 'account_id': account['id'], 'amount': first['amount']}],
    })
    assert changed.status_code == 200, changed.text

    export = '/api/m13/invoices/originals/export'
    response = client.get(export, params={'invoice_ids': [first['id'], second['id'], first['id']]})
    assert response.status_code == 200, response.text
    assert response.headers['Content-Type'] == 'application/zip'
    assert 'attachment' in response.headers['Content-Disposition']
    with ZipFile(BytesIO(response.content)) as archive:
        assert len(archive.infolist()) == 2
        assert archive.read(f'乙 {CARD[-3:]} 3000.00 {NUMBER}.pdf') == first_pdf
        assert archive.read(f'甲 {CARD[-3:]} 3000.00 {second_number}.pdf') == second_pdf

    deleted = client.post(f"/api/m13/invoices/{first['id']}/delete", json={'version': changed.json()['item']['version']})
    assert deleted.status_code == 200, deleted.text
    assert client.get(export, params={'invoice_ids': [first['id'], second['id']]}).status_code == 400


@pytest.mark.parametrize(('card_status', 'other_account', 'accounts', 'auto_register'), [
    ('active', None, 1, True),
    ('active', 'archived', 1, True),
    ('active', 'unlinked', 1, True),
    ('active', 'active', 1, False),
    ('active', None, 2, False),
    ('active', None, 0, False),
    ('archived', None, 0, False),
])
def test_primary_card_receipt_requires_unique_active_account(
        scene, card_status, other_account, accounts, auto_register):
    client, (project, _) = scene
    primary_number = '1000111400012345679'
    primary = create(client, 'cards', card_no=primary_number, kind='primary')
    card = create(client, 'cards', card_no=CARD, parent_card_id=primary['id'], status=card_status)
    if other_account is not None:
        other_card = create(client, 'cards', parent_card_id=primary['id'])
        if other_account != 'unlinked':
            create(client, 'accounts', name='另一张副卡的账户', project_id=project,
                   card_id=other_card['id'], status=other_account)
    linked = [create(client, 'accounts', name=f'合成账户{n}', project_id=project, card_id=card['id'])
              for n in range(accounts)]

    content = invoice_pdf(card=primary_number)
    result = receive(client, content)
    row = result['item']
    assert result['original']['recognized']['card_no'] == row['card_no'] == primary_number
    if auto_register:
        assert row['status'] == 'registered' and result['receipt_status'] == 'success'
        allocation, = row['allocations']
        assert (allocation['card_id'], allocation['account_id'], allocation['project_id'], allocation['amount']) == (
            card['id'], linked[0]['id'], project, '3000.00')
        again = receive(client, content)
        assert again['item'] == row and again['receipt_status'] == 'duplicate'
        assert invoices(client)['total_amount'] == '3000.00'
    else:
        assert row['status'] == result['receipt_status'] == 'pending'
        assert '主卡' in row['reason']
        assert not row['allocations']
        assert invoices(client)['total_amount'] == '0.00'
        if other_account == 'active':
            account = linked[0]
            request = {'version': row['version'], 'allocations': [{
                'project_id': project, 'account_id': account['id'], 'amount': row['amount'],
                'account_version': account['version']}]}
            path = f"/api/m13/invoices/{row['id']}/allocations"
            account = edit(client, 'accounts', account, remark='核对期间有变化')
            assert client.put(path, json=request).status_code == 409
            assert invoices(client)['total_amount'] == '0.00'
            request['allocations'][0]['account_version'] = account['version']
            saved = client.put(path, json=request)
            assert saved.status_code == 200, saved.text
            assert invoices(client)['total_amount'] == '3000.00'
            assert receive(client, content)['item']['status'] == 'registered'
            assert len(invoices(client)['invoices']) == 1


@pytest.mark.parametrize('scenario', ['unknown', 'short', 'ambiguous', 'archived', 'unreliable'])
def test_uncertain_card_or_layout_never_guesses_account(scene, scenario):
    client, (project, _) = scene
    account = setup_account(client, project)
    options = {}
    if scenario == 'unknown':
        options['card'] = '1000111400099999999'
    if scenario == 'short':
        options['card'] = CARD[-5:]
    if scenario == 'ambiguous':
        create(client, 'accounts', name='同卡第二账户', project_id=project, card_id=account['card_id'])
    if scenario == 'archived':
        edit(client, 'accounts', account, status='archived')
    if scenario == 'unreliable':
        options['subtotal'] = '2600.00'
    row = receive(client, invoice_pdf(**options))['item']
    assert row['status'] == 'pending' and row['reason']
    assert not row['allocations']
    assert invoices(client)['total_amount'] == '0.00'
    assert summary(client)['invoiced_amount'] == '0.00'
    if scenario == 'short':
        assert row['card_no'] is None


def test_invoice_number_conflict_keeps_both_originals_and_confirmed_money(scene):
    client, (project, _) = scene
    setup_account(client, project)
    first_content = invoice_pdf()
    first = receive(client, first_content)
    conflict_content = invoice_pdf(amount='3100.00', subtotal='2743.36', tax='356.64')
    conflict = receive(client, conflict_content)
    assert conflict['original']['outcome'] == 'conflict'
    assert conflict['item']['id'] == first['item']['id']
    assert conflict['item']['amount'] == '3000.00'
    assert conflict['item']['allocations'] == first['item']['allocations']
    assert invoices(client)['total_amount'] == '3000.00'
    assert summary(client)['invoiced_amount'] == '3000.00'
    for result, content in ((first, first_content), (conflict, conflict_content)):
        assert client.get(f"/api/m13/invoices/originals/{result['original']['id']}").content == content
    from urllib.parse import unquote
    conflict_name = unquote(client.get(f"/api/m13/invoices/originals/{conflict['original']['id']}?download=true").headers['X-Export-Filename'])
    assert conflict_name == f"待确认 {CARD[-3:]} 3100.00 {NUMBER} 待核原件-{conflict['original']['id']}.pdf"
    main_name = unquote(client.get(f"/api/m13/invoices/originals/{first['original']['id']}?download=true").headers['X-Export-Filename'])
    assert main_name == f'甲 {CARD[-3:]} 3000.00 {NUMBER}.pdf'
    assert receive(client, conflict_content) == conflict


@pytest.mark.parametrize('changed', [{'buyer': '另一家合成测试购买方'}, {'subtotal': '2600.00', 'tax': '400.00'}])
def test_same_four_facts_but_other_visible_content_changes_is_conflict(scene, changed):
    client, (project, _) = scene
    setup_account(client, project)
    first = receive(client, invoice_pdf())
    metadata_only = receive(client, invoice_pdf(variant='PDF metadata only'))
    assert metadata_only['original']['outcome'] == 'duplicate'
    conflict = receive(client, invoice_pdf(**changed))
    assert conflict['original']['outcome'] == 'conflict'
    assert conflict['item']['allocations'] == first['item']['allocations']
    assert conflict['item']['amount'] == '3000.00'
    assert invoices(client)['total_amount'] == '3000.00'
    assert len(conflict['item']['originals']) == 3


def test_note_safe_undo_version_and_all_saved_export(scene):
    client, (project, _) = scene
    setup_account(client, project)
    first = receive(client, invoice_pdf())['item']
    pending = receive(client, invoice_pdf(number='20261031000000000002', card='12345'))['item']
    result = client.put(f"/api/m13/invoices/{first['id']}/remark", json={'version': first['version'], 'remark': '发票独立备注'})
    assert result.status_code == 200, result.text
    assert result.headers['X-Operation-History'] == 'recorded'
    assert client.put(f"/api/m13/invoices/{first['id']}/remark", json={'version': first['version'], 'remark': '覆盖'}).status_code == 409
    operation = client.get('/api/history/status').json()['undo']
    assert client.post('/api/history/undo', json={'operation_id': operation['id']}).json()['ok']
    assert invoices(client)['invoices'][0]['remark'] == ''
    assert client.get(f"/api/m13/invoices/originals/{first['originals'][0]['id']}").content == invoice_pdf()
    assert client.post('/api/history/redo', json={'operation_id': operation['id']}).json()['ok']
    assert invoices(client)['invoices'][0]['remark'] == '发票独立备注'
    exported = client.get('/api/m13/export')
    assert exported.status_code == 200
    sheet = load_workbook(BytesIO(exported.content))['发票台账']
    assert sheet.max_row == 4
    assert sheet['C2'].value == NUMBER and sheet['C2'].data_type == 's'
    assert sheet['H2'].value == '发票独立备注'
    assert sheet['C3'].value == pending['invoice_no']
    assert sheet['G3'].value == 0 and sheet['G4'].value == 3000


def saved_continuation(session, targets=(), *, note=''):
    source_id = str(uuid4())
    manifest = {'source_id': source_id, 'rows': [
        {'key': 'invoice', 'kind': 'invoice', 'raw': {'amount': '3000.00'}},
        {'key': 'pending-invoice', 'kind': 'invoice', 'raw': {'amount': '123.00', 'original_date_text': '原始数据'}},
    ]}
    receipts = {'invoice': {'decision': {'note': note}, 'targets': targets}} if targets else {}
    session.add(OilContinuationSource(source_id=source_id, fingerprint=sha256(source_id.encode()).hexdigest(),
        manifest_json=json.dumps(manifest), confirmations_json=json.dumps(receipts)))


def test_historical_continuation_audit_note_stays_out_of_invoice_read_and_export(scene):
    client, (project, _) = scene
    setup_account(client, project)
    invoice = receive(client, invoice_pdf())['item']
    note = '历史接续核定说明'
    with session_scope() as session:
        session.get(OilInvoice, invoice['id']).change_note = note
        saved_continuation(session, [{'id': invoice['id'], 'kind': 'invoice', 'snapshot': {'change_note': note}}], note=note)

    def exported_note():
        response = client.get('/api/m13/export')
        assert response.status_code == 200, response.text
        return load_workbook(BytesIO(response.content), data_only=True)['发票台账']['L2'].value

    read = invoices(client)
    assert len(read['invoices']) == 1 and read['total_amount'] == '3000.00'
    assert read['invoices'][0]['change_note'] == '' and exported_note() is None
    with session_scope() as session:
        row = session.get(OilInvoice, invoice['id'])
        assert row.change_note == note
        row.change_note = '更正票面归属'
    assert invoices(client)['invoices'][0]['change_note'] == '更正票面归属'
    assert exported_note() == '更正票面归属'


@pytest.mark.parametrize('protected_kind', ['invoice', 'pdf'])
def test_historical_continuation_reference_prevents_retirement_and_reregistration(scene, protected_kind):
    client, (project, _) = scene
    setup_account(client, project)
    content = invoice_pdf()
    received = receive(client, content)
    invoice, original = received['item'], received['original']
    target_id = invoice['id'] if protected_kind == 'invoice' else original['id']
    with session_scope() as session:
        saved_continuation(session, [{'id': target_id, 'kind': protected_kind, 'snapshot': {}}])

    response = client.post(f"/api/m13/invoices/{invoice['id']}/delete", json={'version': invoice['version']})
    assert response.status_code == 200, response.text
    assert invoices(client) == {'invoices': [], 'total_amount': '0.00'}
    assert summary(client)['invoiced_amount'] == '0.00'
    with session_scope() as session:
        assert session.get(OilInvoiceRetirement, invoice['id']) is None
        assert session.get(OilInvoice, invoice['id']).deleted
    assert client.get(f"/api/m13/invoices/originals/{original['id']}").content == content
    replayed = receive(client, content)
    assert replayed['receipt_status'] == 'deleted'
    assert replayed['item']['id'] == invoice['id'] and replayed['original']['id'] == original['id']
    assert invoices(client) == {'invoices': [], 'total_amount': '0.00'}


def test_historical_manual_invoice_and_boundary_transfer_keep_original_facts(scene):
    client, (project, _) = scene
    account = create(client, 'accounts', name='保留账户', project_id=project)
    with session_scope() as session:
        saved_opening(session, source_key='historical-boundary-transfer', source_note='已结项目转出，仅接续在建侧',
            project_id=project, account_id=account['id'], amount='70', cutoff_ym='2025-12', confirmed=True)
    response = client.post('/api/m13/invoices/manual', json={'request_id': str(uuid4()),
        'date_text': '原始数据', 'cutoff_ym': '2025-12', 'amount': '23.45',
        'allocations': [{'account_id': account['id'], 'project_id': project, 'amount': '23.45'}]})
    assert response.status_code == 200, response.text
    data = invoices(client)
    invoice = data['invoices'][0]
    assert invoice['invoice_no'] is invoice['invoice_date'] is None and not invoice['originals']
    assert (invoice['manual_date_text'], invoice['manual_cutoff_ym'], invoice['change_note']) == ('原始数据', '2025-12', '')
    assert data['total_amount'] == '23.45'
    totals = summary(client)['rows'][0]
    assert (totals['opening_amount'], totals['invoiced_amount'], totals['difference_amount']) == ('70.00', '23.45', '46.55')
    assert client.get('/api/m13/ledger').json()['entries'] == []
    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content), data_only=True)
    header, exported, *_ = workbook['发票台账'].values
    exported = dict(zip(header, exported, strict=True))
    assert (exported['开票日期'], exported['发票号'], exported['历史截至月'], exported['票据关系']) == (
        '原始数据', None, '2025-12', '手工登记')
    edited = client.put(f"/api/m13/invoices/{invoice['id']}/remark",
        json={'version': invoice['version'], 'remark': '人工修订'})
    assert edited.status_code == 200, edited.text
    assert invoices(client)['invoices'][0]['remark'] == '人工修订'


def test_invalid_and_unreadable_pdf_keep_boundaries(scene):
    client, (project, _) = scene
    setup_account(client, project)
    assert client.post('/api/m13/invoices/receive', files={'file': ('x.pdf', b'not pdf')}).status_code == 400
    assert not invoices(client)['invoices']
    broken = b'%PDF-1.7\nmalformed synthetic PDF'
    row = receive(client, broken)['item']
    assert row['status'] == 'pending' and row['amount'] is None
    assert client.get(f"/api/m13/invoices/originals/{row['originals'][0]['id']}").content == broken


def test_registered_allocation_mismatch_refuses_partial_money(scene):
    client, (project, _) = scene
    setup_account(client, project)
    row = receive(client, invoice_pdf())['item']
    with session_scope() as session:
        allocation = session.scalar(select(OilInvoiceAllocation).where(OilInvoiceAllocation.invoice_id == row['id']))
        allocation.amount = '2999.00'
    assert client.get('/api/m13/invoices').status_code == 400
    assert client.get('/api/m13/reconciliation').status_code == 400


def test_pdf_bank_number_and_two_text_modes():
    result = recognize_pdf(invoice_pdf())
    assert {k: v for k, v in result.items() if k != 'text_sha256'} == {'invoice_no': NUMBER, 'invoice_date': '2026-10-31', 'amount': '3000.00', 'card_no': CARD, 'reliable': True, 'reason': ''}
    assert len(result['text_sha256']) == 64
    assert not recognize_pdf(invoice_pdf(card='12345'))['reliable']
    assert not recognize_pdf(invoice_pdf(card='', bank=CARD))['reliable']
