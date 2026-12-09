"""Card retirement and local invoice removal retain identity, money and safe undo."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook
import pytest

from app.core import history
from app.core import session as SESS
from app.core.db import session_scope
from app.mod13_oilcard.models import OilAccountAssignment, OilCard, OilInvoice, OilInvoiceAllocation
from tests.oilcard_invoice_samples import CARD, invoice_pdf
from tests.test_oilcard_archives import create, edit, read, scene as scene
from tests.test_oilcard_invoice_adjustments import allocation, allocate, correct, credit, replay
from tests.test_oilcard_invoices import invoices, receive, setup_account
from tests.test_oilcard_ledger import entry, ledger, saved_opening


def remove(client, row):
    return client.post(f"/api/m13/invoices/{row['id']}/delete", json={'version': row['version']})


def test_manual_invoice_idempotent_create_undo_and_add_ticket_on_same_row(scene):
    client, (project, _) = scene
    account = setup_account(client, project)
    fields = {'date_text': '原始数据', 'cutoff_ym': '2025-12', 'amount': '3000',
        'allocations': [allocation(account, '3000')]}
    payload = {**fields, 'request_id': str(uuid4())}
    response = client.post('/api/m13/invoices/manual', json=payload)
    assert response.status_code == 200, response.text
    assert response.headers['X-Operation-History'] == 'recorded'
    saved = response.json()['item']
    assert saved['manual_request_id'] == payload['request_id'] and saved['invoice_no'] is None and saved['originals'] == []
    assert client.post('/api/m13/invoices/manual', json=payload).json() == response.json()
    assert client.post('/api/m13/invoices/manual', json={**payload, 'remark': '变化'}).status_code == 409
    assert remove(client, saved).status_code == 200
    removal = client.get('/api/history/status').json()['undo']
    replay(client, 'undo', removal)
    operation = client.get('/api/history/status').json()['undo']
    replay(client, 'undo', operation)
    assert invoices(client)['total_amount'] == '0.00'
    replay(client, 'redo', operation)
    replay(client, 'redo', removal)
    assert invoices(client)['total_amount'] == '0.00'
    replay(client, 'undo', removal)
    current = invoices(client)['invoices'][0]
    correction = {**fields, 'version': current['version'], 'invoice_no': '20261031000000000001',
        'date_text': '2026-10-31', 'cutoff_ym': None}
    response = client.put(f"/api/m13/invoices/{current['id']}/manual", json=correction)
    assert response.status_code == 200, response.text
    corrected = response.json()['item']
    assert corrected['id'] == saved['id'] and corrected['invoice_date'] == '2026-10-31'
    received = receive(client, invoice_pdf())['item']
    assert received['id'] == saved['id'] and len(received['originals']) == 1
    assert invoices(client)['total_amount'] == '3000.00'
    assert client.get('/api/m13/reconciliation').json()['invoiced_amount'] == '3000.00'
    assert remove(client, received).status_code == 200
    assert invoices(client)['total_amount'] == '0.00'
    assert client.post('/api/m13/invoices/manual', json=payload).status_code == 409


def test_archive_hierarchy_preserves_money_and_requires_children_first(scene):
    client, (project, _) = scene
    primary = create(client, 'cards', kind='primary')
    card = create(client, 'cards', card_no=CARD, parent_card_id=primary['id'])
    account = create(client, 'accounts', name='仍保留旧卡的账户', project_id=project, card_id=card['id'])
    other = create(client, 'accounts', name='另一个账户', project_id=project)
    saved_entry = entry(client, account, '100')
    received = receive(client, invoice_pdf())['item']
    for parent, child_name in ((primary, CARD), (card, account['name'])):
        fields = {key: value for key, value in parent.items() if key not in ('id', 'request_id')}
        blocked = client.put(f"/api/m13/cards/{parent['id']}", json={**fields, 'status': 'archived'})
        assert blocked.status_code == 400 and child_name in blocked.json()['message']
    account = edit(client, 'accounts', account, status='archived')
    archived = edit(client, 'cards', card, status='archived')
    operation = client.get('/api/history/status').json()['undo']
    replay(client, 'undo', operation)
    assert next(c for c in read(client)['cards'] if c['id'] == card['id']) == card
    replay(client, 'redo', operation)
    assert ledger(client)['entries'] == [saved_entry]
    assert invoices(client)['total_amount'] == '3000.00'
    assert edit(client, 'accounts', account, remark='旧关系仍可维护')['card_id'] == card['id']
    payload = {k: v for k, v in archived.items() if k not in ('id', 'request_id', 'status')}
    legacy = client.put(f"/api/m13/cards/{card['id']}", json={**payload, 'remark': '旧客户端省略状态'})
    assert legacy.status_code == 200 and legacy.json()['item']['status'] == 'archived'
    assert client.post('/api/m13/accounts', json={'request_id': str(uuid4()), 'name': '新关系',
        'project_id': project, 'card_id': card['id']}).status_code == 400
    fields = {key: value for key, value in other.items() if key not in ('id', 'request_id')}
    assert client.put(f"/api/m13/accounts/{other['id']}", json={**fields, 'card_id': card['id']}).status_code == 400
    pending = receive(client, invoice_pdf(number='20261031000000000002'))['item']
    assert pending['status'] == 'pending' and pending['allocations'] == []
    assert invoices(client)['total_amount'] == '3000.00'
    primary = edit(client, 'cards', primary, status='archived')
    current = next(c for c in read(client)['cards'] if c['id'] == card['id'])
    assert edit(client, 'cards', current, remark='保留已归档主卡关系')['parent_card_id'] == primary['id']
    assert client.post('/api/m13/cards', json={'request_id': str(uuid4()), 'parent_card_id': primary['id']}).status_code == 400
    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content))
    rows = list(workbook['实体油卡'].values)
    assert len(rows) == 3 and rows[0][-2:] == ('状态', '备注')
    assert [row[-2] for row in rows[1:]] == ['已归档', '已归档']
    assert next(c for c in read(client)['accounts'] if c['id'] == account['id'])['status'] == 'archived'
    current = next(c for c in read(client)['cards'] if c['id'] == card['id'])
    fields = {key: value for key, value in current.items() if key not in ('id', 'request_id')}
    assert client.put(f"/api/m13/cards/{card['id']}", json={**fields, 'status': 'active'}).status_code == 400
    edit(client, 'cards', primary, status='active')
    assert edit(client, 'cards', current, status='active')['status'] == 'active'
    assert received['allocations'][0]['card_id'] == card['id']


def test_delete_whole_invoice_excludes_totals_exports_keeps_original_aliases_and_undo(scene):
    client, (project, other) = scene
    first = setup_account(client, project)
    second = create(client, 'accounts', name='分配乙', project_id=other)
    content = invoice_pdf()
    original = receive(client, content)['item']
    corrected = correct(client, original, [allocation(first, '2000'), allocation(second, '1000')],
        invoice_no='20261031000000000009')
    assert corrected.status_code == 200, corrected.text
    row = corrected.json()['item']
    assert remove(client, original).status_code == 409
    response = remove(client, row)
    assert response.status_code == 200 and response.headers['X-Operation-History'] == 'recorded'
    deleted = response.json()['item']
    assert deleted['deleted'] is True and deleted['status'] == 'registered'
    assert deleted['allocations'] == row['allocations'] and deleted['originals'] == row['originals']
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 1
    assert invoices(client) == {'invoices': [], 'total_amount': '0.00'}
    assert client.get('/api/m13/reconciliation').json()['invoiced_amount'] == '0.00'
    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content))
    assert list(workbook['发票台账'].values)[1][0] == '合计'
    assert list(workbook['发票分配'].values)[1][0] == '合计'
    source_id = row['originals'][0]['id']
    assert client.get(f'/api/m13/invoices/originals/{source_id}').content == content
    receipt = client.get('/api/m13/invoices/receipts/' + sha256(content).hexdigest()).json()
    assert receipt['received'] is True and receipt['receipt_status'] == 'deleted'
    assert client.put(f"/api/m13/invoices/{row['id']}/remark", json={
        'version': deleted['version'], 'remark': '不允许改已删除票'}).status_code == 400
    assert allocate(client, deleted, [allocation(first, '3000')]).status_code == 400
    assert correct(client, deleted, [allocation(first, '3000')]).status_code == 400
    replay(client, 'undo', operation)
    restored = invoices(client)['invoices'][0]
    assert not restored['deleted'] and restored['allocations'] == row['allocations']
    assert invoices(client)['total_amount'] == '3000.00'
    replay(client, 'redo', operation)
    assert invoices(client)['total_amount'] == '0.00'


def test_normal_pdf_receipt_reregisters_deleted_ticket_using_current_accounts(scene):
    client, (project, _) = scene
    previous = setup_account(client, project)
    first_pdf = invoice_pdf()
    second_pdf = invoice_pdf(number='20261031000000000002', card='1000111400099999999')
    first = receive(client, first_pdf)['item']
    second = receive(client, second_pdf)['item']
    changed = client.put(f"/api/m13/invoices/{first['id']}/remark", json={'version': first['version'], 'remark': '旧备注'})
    assert changed.status_code == 200
    first = changed.json()['item']
    for row in (first, second):
        assert remove(client, row).status_code == 200
    edit(client, 'accounts', previous, status='archived')
    current = create(client, 'accounts', name='现用账户', project_id=project, card_id=previous['card_id'])
    assert invoices(client)['total_amount'] == '0.00'

    received = receive(client, first_pdf)
    registered = received['item']
    assert received['receipt_status'] == 'success'
    assert (registered['id'], registered['originals']) == (first['id'], first['originals'])
    assert registered['remark'] == '' and registered['allocations'][0]['account_id'] == current['id']
    pending = receive(client, second_pdf)['item']
    assert pending['id'] == second['id'] and pending['status'] == 'pending' and not pending['allocations']
    assert receive(client, first_pdf)['receipt_status'] == 'duplicate'
    assert invoices(client)['total_amount'] == '3000.00'


def test_retirement_purges_only_new_deletion_once_undo_expires(scene, monkeypatch):
    from app.mod13_oilcard import delivery
    from app.mod13_oilcard.invoice_retirement import purge_expired
    from app.mod13_oilcard.models import OilInvoiceRetirement
    from tests.oilcard_invoice_samples import NUMBER
    from tests.test_oilcard_delivery import LINK, batch, run

    client, (project, _) = scene
    account = setup_account(client, project)
    legacy = receive(client, invoice_pdf(number='20261031000000000003'))['item']
    monkeypatch.setattr(delivery, 'download_pdf', lambda token: (invoice_pdf(), NUMBER))
    submitted = batch(client, LINK + '\ninvalid')
    run(client, submitted, submitted['items'][0])
    current = next(row for row in invoices(client)['invoices'] if row['invoice_no'] == NUMBER)
    with session_scope() as session:
        session.get(OilInvoice, legacy['id']).deleted = True
    assert remove(client, current).status_code == 200
    deleted_operation = client.get('/api/history/status').json()['undo']['id']
    for step in range(19):
        account = edit(client, 'accounts', account, name=f'历史测试 {step}')
    purge_expired()
    with session_scope() as session:
        assert session.get(OilInvoiceRetirement, current['id']).operation_id == deleted_operation
        assert session.get(history.OperationHistory, deleted_operation) is not None
    assert edit(client, 'accounts', account, name='最后一步')
    purge_expired()
    with session_scope() as session:
        assert session.get(history.OperationHistory, deleted_operation) is None
        assert session.get(OilInvoice, current['id']) is None
        assert session.get(OilInvoice, legacy['id']).deleted
    assert not client.get('/api/m13/invoices/receipts/' + sha256(invoice_pdf()).hexdigest()).json()['received']
    remaining = client.get(f"/api/m13/invoice-batches/{submitted['id']}").json()['items']
    assert len(remaining) == 1 and remaining[0]['position'] == 1 and remaining[0]['status'] == 'failed'
    assert receive(client, invoice_pdf())['receipt_status'] == 'success'


def test_delete_credit_requires_order_restores_net_and_keeps_parent_conflict_guard(scene):
    client, (project, _) = scene
    account = setup_account(client, project)
    original = receive(client, invoice_pdf())['item']
    red = receive(client, invoice_pdf(number='20261031000000000002', amount='-1000.00',
        subtotal='-884.96', tax='-115.04'))['item']
    result = credit(client, red, original, account)
    assert result.status_code == 200, result.text
    red = result.json()['item']
    original = invoices(client)['invoices'][0]
    refused = remove(client, original)
    assert refused.status_code == 400 and '先逐张删除关联红票' in refused.json()['message']
    assert invoices(client)['total_amount'] == '2000.00'
    assert remove(client, red).status_code == 200
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 2 and invoices(client)['total_amount'] == '3000.00'
    replay(client, 'undo', operation)
    assert invoices(client)['total_amount'] == '2000.00'
    replay(client, 'redo', operation)
    original = invoices(client)['invoices'][0]
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_other_actor__'))
    changed = client.put(f"/api/m13/invoices/{original['id']}/remark", json={
        'version': original['version'], 'remark': '其他账号后续修改'})
    assert changed.status_code == 200
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_actor__'))
    assert client.post('/api/history/undo', json={'operation_id': operation['id']}).status_code == 409
    assert remove(client, changed.json()['item']).status_code == 200
    assert invoices(client)['total_amount'] == '0.00'


def legacy_history(operation_id):
    """Represent immutable snapshots recorded before the additive columns existed."""
    with session_scope() as session:
        operation = session.get(history.OperationHistory, operation_id)
        changes = deepcopy(operation.changes)
        for change in changes:
            for table, values in [(change['table'], change['before']), (change['table'], change['after']),
                    *((parent['table'], parent['data']) for parent in change.get('parents', []))]:
                if values is not None and table in ('oil_card', 'oil_invoice'):
                    values.pop('status' if table == 'oil_card' else 'deleted')
                    if table == 'oil_invoice':
                        for field in ('manual_request_id', 'manual_date_text', 'manual_cutoff_ym'):
                            assert values.pop(field) is None
        operation.changes = changes


def test_pre_column_history_and_parent_guards_replay_without_rewriting_snapshots(scene):
    client, (project, _) = scene
    account = setup_account(client, project)
    row = receive(client, invoice_pdf())['item']
    # The invoice's old snapshot and the allocation's old card guard both replay.
    second = create(client, 'accounts', name='旧历史另一账户', project_id=project, card_id=account['card_id'])
    noted = client.put(f"/api/m13/invoices/{row['id']}/remark", json={
        'version': row['version'], 'remark': '连续的旧历史'})
    assert noted.status_code == 200
    earlier = client.get('/api/history/status').json()['undo']
    result = allocate(client, noted.json()['item'], [allocation(second, '3000')])
    assert result.status_code == 200
    operation = client.get('/api/history/status').json()['undo']
    legacy_history(earlier['id'])
    legacy_history(operation['id'])
    replay(client, 'undo', operation)
    assert invoices(client)['invoices'][0]['allocations'] == row['allocations']
    replay(client, 'undo', earlier)
    assert invoices(client)['invoices'][0] == row
    replay(client, 'redo', earlier)
    replay(client, 'redo', operation)
    assert invoices(client)['invoices'][0]['allocations'][0]['account_id'] == second['id']
    with session_scope() as session:
        changes = session.get(history.OperationHistory, operation['id']).changes
        for change in changes:
            if change['table'] == 'oil_invoice':
                assert 'deleted' not in change['after']
                assert not {'manual_request_id', 'manual_date_text', 'manual_cutoff_ym'} & change['after'].keys()
            for parent in change['parents']:
                if parent['table'] == 'oil_card':
                    assert 'status' not in parent['data']


@pytest.mark.parametrize('table', ['oil_card', 'oil_invoice'])
def test_pre_column_history_rejects_actual_nondefault_archive_or_deletion(scene, table):
    client, (project, _) = scene
    account = setup_account(client, project)
    row = receive(client, invoice_pdf())['item']
    second = create(client, 'accounts', name='旧历史另一账户', project_id=project, card_id=account['card_id'])
    response = allocate(client, row, [allocation(second, '3000')])
    assert response.status_code == 200
    operation = client.get('/api/history/status').json()['undo']
    legacy_history(operation['id'])
    with session_scope() as session:
        if table == 'oil_card':
            session.get(OilCard, account['card_id']).status = 'archived'
        else:
            session.get(OilInvoice, row['id']).deleted = True
    assert client.post('/api/history/undo', json={'operation_id': operation['id']}).status_code == 409


def test_shared_archive_order_is_read_back_and_rejects_stale_groups(scene):
    client, (project, _) = scene
    first, second = [create(client, 'cards', kind='primary') for _ in range(2)]
    child_a, child_b = [create(client, 'cards', parent_card_id=first['id']) for _ in range(2)]
    separate = create(client, 'cards', parent_card_id=second['id'])
    account_a, account_b = [create(client, 'accounts', project_id=project, name=name, status=status)
        for name, status in [('在用', 'active'), ('已归档', 'archived')]]
    for kind, parent, rows in [('primary', None, (first, second)), ('secondary', first['id'], (child_a, child_b)),
            ('account', None, (account_a, account_b))]:
        previous = [row['id'] for row in rows]
        payload = {'kind': kind, 'parent_id': parent, 'previous': previous, 'order': previous[::-1]}
        response = client.put('/api/m13/archives/order', json=payload)
        assert response.json() == {'ok': True, 'order': previous[::-1]}
        assert response.headers['X-Operation-History'] == 'recorded'
        client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_other_actor__'))
        result = read(client)['accounts' if kind == 'account' else 'cards']
        assert [row['id'] for row in result if row['id'] in previous] == previous[::-1]
        client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_actor__'))
    ids = [child_a['id'], separate['id']]
    assert client.put('/api/m13/archives/order', json={'kind': 'secondary', 'parent_id': first['id'],
        'previous': ids, 'order': ids[::-1]}).status_code == 409


def archive_delete(client, table, row):
    return client.post(f"/api/m13/{table}/{row['id']}/delete", json={'version': row['version']})


def assert_archive_delete_status(client, table, row, reason=None):
    item = next(item for item in read(client, include_delete_status=True)[table] if item['id'] == row['id'])
    assert item == {**row, 'deletable': reason is None, 'delete_block_reason': reason}
    if reason is not None:
        response = archive_delete(client, table, row)
        assert response.status_code == 400 and response.json()['message'] == reason


def test_archive_delete_preserves_references_and_allows_undo_for_unused_account(scene):
    client, (project, _) = scene
    primary = create(client, 'cards', kind='primary')
    assert_archive_delete_status(client, 'cards', primary)
    card = create(client, 'cards', card_no=CARD, parent_card_id=primary['id'])
    assert_archive_delete_status(client, 'cards', card)
    assert_archive_delete_status(client, 'cards', primary, '请先逐张处理所属副卡。')
    account = create(client, 'accounts', project_id=project, name='仅建档', card_id=card['id'])
    assert_archive_delete_status(client, 'accounts', account)
    assert_archive_delete_status(client, 'cards', card, '该卡有账务或关联记录，请归档。')
    assert archive_delete(client, 'accounts', account).status_code == 200
    assert_archive_delete_status(client, 'cards', card)
    operation = client.get('/api/history/status').json()['undo']
    assert read(client)['accounts'] == []
    replay(client, 'undo', operation)
    assert read(client)['accounts'] == [account]
    assert client.get(f"/api/m13/accounts/{account['id']}/assignments").json()[0]['card_id'] == card['id']
    entry(client, account, '100')
    assert_archive_delete_status(client, 'accounts', account, '该账户有账务或用卡记录，请归档。')
    unused = create(client, 'cards', card_no='0000000000001234')
    assert_archive_delete_status(client, 'cards', unused)
    assert archive_delete(client, 'cards', unused).status_code == 200


def test_archive_delete_protects_association_history_without_current_reference(scene):
    client, (project, _) = scene
    old, new = [create(client, 'cards') for _ in range(2)]
    account = create(client, 'accounts', project_id=project, name='仅有历史换卡', card_id=new['id'])
    assignments = client.get(f"/api/m13/accounts/{account['id']}/assignments").json()
    with session_scope() as session:
        existing = session.get(OilAccountAssignment, assignments[0]['id'])
        existing.change_kind, existing.previous_card_id = 'replacement', old['id']
    assert_archive_delete_status(client, 'accounts', account, '该账户有账务或用卡记录，请归档。')
    assert_archive_delete_status(client, 'cards', old, '该卡有账务或关联记录，请归档。')

    linked = create(client, 'accounts', project_id=project, name='绑定后解绑')
    linked = edit(client, 'accounts', linked, card_id=new['id'])
    unbound = edit(client, 'accounts', linked, card_id=None)
    assert_archive_delete_status(client, 'accounts', unbound, '该账户有账务或用卡记录，请归档。')


@pytest.mark.parametrize('source', ['opening_balance', 'invoice_allocation'])
def test_archive_delete_protects_historical_bookkeeping_without_current_link(scene, source):
    client, (project, _) = scene
    card = create(client, 'cards')
    account = create(client, 'accounts', project_id=project, name='仅有历史账务')
    with session_scope() as session:
        if source == 'opening_balance':
            saved_opening(session, source_key='archive-delete-test', account_id=account['id'],
                project_id=project, card_id=card['id'], amount='100')
        else:
            invoice = OilInvoice(amount=3000, status='registered')
            session.add(invoice)
            session.flush()
            session.add(OilInvoiceAllocation(invoice_id=invoice.id, account_id=account['id'],
                project_id=project, card_id=card['id'], amount=3000))
    assert_archive_delete_status(client, 'accounts', account, '该账户有账务或用卡记录，请归档。')
    assert_archive_delete_status(client, 'cards', card, '该卡有账务或关联记录，请归档。')


def test_archive_delete_protects_card_numbers_in_invoices_and_originals(scene):
    client, _ = scene
    original_card = create(client, 'cards', card_no=CARD)
    corrected_card = create(client, 'cards', card_no='0000000000000000009')
    invoice = receive(client, invoice_pdf())['item']
    assert invoice['allocations'] == []
    with session_scope() as session:
        session.get(OilInvoice, invoice['id']).card_no = corrected_card['card_no']
    for card in (original_card, corrected_card):
        assert_archive_delete_status(client, 'cards', card, '该卡号已有开票记录，请归档。')


def test_redo_archive_rechecks_children_created_by_another_user(scene):
    client, _ = scene
    primary = create(client, 'cards', kind='primary')
    edit(client, 'cards', primary, status='archived')
    operation = client.get('/api/history/status').json()['undo']
    replay(client, 'undo', operation)
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_other_actor__'))
    child = create(client, 'cards', parent_card_id=primary['id'])
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_actor__'))
    before = read(client)
    response = client.post('/api/history/redo', json={'operation_id': operation['id']})
    assert response.status_code == 409 and f"#{child['id']}" in response.json()['message']
    assert read(client) == before
