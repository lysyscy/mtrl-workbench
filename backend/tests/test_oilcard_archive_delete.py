"""Card retirement and local invoice removal retain identity, money and safe undo."""

import pytest

pytestmark = pytest.mark.db

from app.core import session as SESS
from app.core.db import session_scope
from app.mod13_oilcard.models import OilAccountAssignment, OilInvoice, OilInvoiceAllocation
from tests.oilcard_invoice_samples import CARD, invoice_pdf
from tests.test_oilcard_archives import create, edit, read, scene as scene
from tests.test_oilcard_invoices import invoices, receive, setup_account
from tests.test_oilcard_ledger import saved_opening


def remove(client, row):
    return client.post(f"/api/m13/invoices/{row['id']}/delete", json={'version': row['version']})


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
    assert registered['remark'] == ''
    assert registered['allocations'][0]['account_id'] == current['id']
    pending = receive(client, second_pdf)['item']
    assert pending['id'] == second['id']
    assert pending['status'] == 'pending'
    assert not pending['allocations']
    assert receive(client, first_pdf)['receipt_status'] == 'duplicate'
    assert invoices(client)['total_amount'] == '3000.00'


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
        assert response.status_code == 400
        assert response.json()['message'] == reason


def test_archive_delete_protects_association_history_without_current_reference(scene):
    client, (project, _) = scene
    old, new = [create(client, 'cards') for _ in range(2)]
    account = create(client, 'accounts', project_id=project, name='仅有历史换卡', card_id=new['id'])
    assignments = client.get(f"/api/m13/accounts/{account['id']}/assignments").json()
    with session_scope() as session:
        existing = session.get(OilAccountAssignment, assignments[0]['id'])
        assert existing is not None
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
        inv = session.get(OilInvoice, invoice['id'])
        assert inv is not None
        inv.card_no = corrected_card['card_no']
    for card in (original_card, corrected_card):
        assert_archive_delete_status(client, 'cards', card, '该卡号已有开票记录，请归档。')
