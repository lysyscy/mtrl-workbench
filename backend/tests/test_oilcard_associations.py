"""行内换卡、历史事件读取及账务归属更正的真实事务保护。"""
from io import BytesIO

from openpyxl import load_workbook
import pytest
from sqlalchemy import event

from app.core import session as SESS
from app.mod13_oilcard.models import OilAccountAssignment
from tests.oilcard_invoice_samples import CARD, invoice_pdf
from tests.test_oilcard_archives import create, edit, read, scene as scene
from tests.test_oilcard_invoices import invoices, receive
from tests.test_oilcard_ledger import entry, entry_fields, ledger, saved_refund, summary, update
from tests.test_oilcard_transfers import payload, transfer, pair


def replay(client, direction, operation):
    response = client.post(f'/api/history/{direction}', json={'operation_id': operation['id']})
    assert response.status_code == 200, response.text
    assert response.json()['ok']


def test_inline_card_change_keeps_old_money_and_historical_replacement_reads(scene):
    client, (project, other) = scene
    primary = create(client, 'cards', kind='primary', remark='主卡独立备注')
    old = create(client, 'cards', card_no='0000000000000000456', parent_card_id=primary['id'], remark='旧卡备注')
    account = create(client, 'accounts', name='换卡账户', project_id=project, card_id=old['id'], remark='账户独立备注')
    shared = create(client, 'accounts', name='同卡另一账户', project_id=project, card_id=old['id'])
    before = entry(client, account, '1000', date_text='原始数据', remark='旧账备注')
    new = create(client, 'cards', card_no='0000000000000000457', remark='新卡独立备注')
    new_id = new['id']
    replaced = edit(client, 'accounts', account, card_id=new_id)
    assert replaced == {**account, 'card_id': new_id, 'version': replaced['version']}
    assignments = f"/api/m13/accounts/{account['id']}/assignments"
    assignment = client.get(assignments).json()[-1]
    assert assignment['change_kind'] == 'replacement' and assignment['previous_card_id'] == old['id']
    assert assignment['card_id'] == new_id and assignment['changed_by']
    assert next(row for row in read(client)['accounts'] if row['id'] == shared['id']) == shared
    assert next(row for row in read(client)['cards'] if row['id'] == old['id']) == old
    assert next(row for row in read(client)['cards'] if row['id'] == primary['id']) == primary
    after = entry(client, replaced, '200', remark='新卡充值')
    assert before['card_id'] == old['id'] and after['card_id'] == new_id
    refund = saved_refund(client, before, '-10', remark='原卡退款')
    assert refund['card_id'] == old['id'] and refund['project_id'] == project
    moved = edit(client, 'accounts', replaced, project_id=other, status='archived')
    assert {row['id']: row['project_id'] for row in ledger(client)['entries']} == {
        row['id']: project for row in (before, after, refund)}
    assert update(client, before, remark='仅更正旧账备注')['card_id'] == old['id']
    assert update(client, refund, date_text='2026-10-31')['card_id'] == old['id']
    assert summary(client)['total_amount'] == '1190.00'
    assert any(row['card_id'] == old['id'] and not row['current'] for row in summary(client)['rows'] if row['account_id'] == account['id'])
    trail = client.get(assignments).json()
    assert [row['change_kind'] for row in trail] == ['assignment', 'replacement', 'assignment']
    assert trail[1]['previous_card_id'] == old['id'] and trail[1]['card_id'] == new_id
    assert (trail[2]['previous_card_id'], trail[2]['card_id'], trail[2]['project_id']) == (None, new_id, other)
    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content), data_only=True)
    history_row = next(row for row in workbook['账户关联历史'].values if row[0] == assignment['id'])
    assert history_row[6:10] == (new['card_no'], old['id'], old['card_no'], '换卡')
    edit(client, 'accounts', moved, status='active')
    assert len(client.get(assignments).json()) == 3
    assert next(row for row in read(client)['accounts'] if row['id'] == account['id'])['remark'] == '账户独立备注'


def test_inline_card_change_versions_undo_redo_and_failure_atomicity(scene):
    client, (project, _) = scene
    old = create(client, 'cards', card_no=CARD)
    new = create(client, 'cards', card_no='0000000000000000457')
    account = create(client, 'accounts', name='安全换卡', project_id=project, card_id=old['id'])
    path = f"/api/m13/accounts/{account['id']}"
    assignments = path + '/assignments'
    original_trail = client.get(assignments).json()
    recharge = entry(client, account, '100')
    invoice = receive(client, invoice_pdf())['item']
    assert invoice['status'] == 'registered', invoice['reason']
    assert invoice['allocations'][0]['card_id'] == recharge['card_id'] == old['id']
    fields = {key: account[key] for key in ('version', 'name', 'project_id', 'card_id', 'status', 'remark')}
    replaced = edit(client, 'accounts', account, card_id=new['id'])
    replacement_trail = client.get(assignments).json()
    replacement = replacement_trail[-1]
    assert (replacement['change_kind'], replacement['previous_card_id'], replacement['card_id']) == (
        'replacement', old['id'], new['id'])
    assert ledger(client)['entries'] == [recharge]
    assert invoices(client)['invoices'][0]['allocations'] == invoice['allocations']
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 2
    assert client.put(path, json={**fields, 'card_id': new['id']}).status_code == 409
    replay(client, 'undo', operation)
    assert read(client)['cards'] == [old, new] and read(client)['accounts'] == [account]
    assert client.get(assignments).json() == original_trail
    replay(client, 'redo', operation)
    assert read(client)['accounts'] == [replaced]
    assert client.get(assignments).json() == replacement_trail
    assert ledger(client)['entries'] == [recharge]
    assert invoices(client)['invoices'][0]['allocations'] == invoice['allocations']
    current = read(client)
    trail = client.get(assignments).json()

    def fail(*args):
        raise RuntimeError('synthetic assignment failure')

    event.listen(OilAccountAssignment, 'after_insert', fail)
    try:
        with pytest.raises(RuntimeError, match='synthetic assignment failure'):
            edit(client, 'accounts', replaced, card_id=old['id'])
    finally:
        event.remove(OilAccountAssignment, 'after_insert', fail)
    assert read(client) == current and client.get(assignments).json() == trail
    restored = edit(client, 'accounts', replaced, card_id=old['id'])
    assert restored['card_id'] == old['id']
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 2
    replay(client, 'undo', operation)
    assert read(client)['accounts'] == [replaced]


def test_number_correction_keeps_entity_and_explicit_history_correction_undo_export(scene):
    client, (project, other) = scene
    old = create(client, 'cards', card_no='0000000000000000001', remark='卡片备注')
    account = create(client, 'accounts', name='旧账账户', project_id=project, card_id=old['id'], remark='账户备注')
    original = entry(client, account, '100', remark='账务备注')
    assignments = f"/api/m13/accounts/{account['id']}/assignments"
    trail = client.get(assignments).json()
    corrected_card = edit(client, 'cards', old, card_no='0000000000000000002')
    assert corrected_card['id'] == old['id'] and len(read(client)['cards']) == 1
    assert client.get(assignments).json() == trail
    assert ledger(client)['entries'] == [original]
    next_card = create(client, 'cards', card_no='0000000000000000457')
    moved = edit(client, 'accounts', account, project_id=other, card_id=next_card['id'], status='archived')
    target = create(client, 'accounts', name='历史项目正确账户', project_id=project, card_id=next_card['id'])
    assert update(client, original) == original
    changed = update(client, original, account_id=target['id'])
    assert changed == {**original, 'account_id': target['id'], 'card_id': next_card['id'], 'version': changed['version']}
    assert read(client)['accounts'] == [moved, target]
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 1
    replay(client, 'undo', operation)
    assert ledger(client)['entries'] == [original]
    replay(client, 'redo', operation)
    assert ledger(client)['entries'] == [changed]
    sheet = load_workbook(BytesIO(client.get('/api/m13/export').content), data_only=True)['充值台账']
    assert sheet.cell(2, 4).value == '甲'
    assert sheet.cell(2, 5).value == '历史项目正确账户'
    assert sheet.cell(2, 6).value == next_card['card_no']
    assert sheet.cell(2, 8).value == '账务备注'
    path = f"/api/m13/ledger/entries/{original['id']}"
    assert client.put(path, json=entry_fields(original)).status_code == 409
    assert ledger(client)['entries'] == [changed]
    assert client.put(path, json={**entry_fields(changed), 'project_id': other}).status_code == 400
    client.cookies.clear()
    assert client.put(path, json=entry_fields(original)).status_code == 401


@pytest.mark.parametrize('conflict', ['external_reference', 'later_account_edit'])
def test_card_and_account_history_reject_conflicts_without_partial_changes(scene, conflict):
    client, (project, _) = scene
    old = create(client, 'cards')
    account = create(client, 'accounts', name='换卡保护', project_id=project, card_id=old['id'])
    new = create(client, 'cards', card_no='0000000000000000457')
    if conflict == 'later_account_edit':
        account = edit(client, 'accounts', account, card_id=new['id'])
    operation = client.get('/api/history/status').json()['undo']
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__replacement_other_actor__'))
    if conflict == 'external_reference':
        create(client, 'accounts', name='新卡另有使用者', project_id=project, card_id=new['id'])
    else:
        edit(client, 'accounts', account, remark='后续改动必须保留')
    before = read(client)
    path = f"/api/m13/accounts/{account['id']}/assignments"
    trail = client.get(path).json()
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_actor__'))
    result = client.post('/api/history/undo', json={'operation_id': operation['id']})
    assert result.status_code == 409
    assert read(client) == before and client.get(path).json() == trail
    assert client.get('/api/history/status').json()['undo'] == operation


def test_transfer_history_correction_only_one_side_and_pair_versions_replay_together(scene):
    client, (project, other) = scene
    card = create(client, 'cards')
    source = create(client, 'accounts', name='转出', project_id=project, card_id=card['id'])
    target = create(client, 'accounts', name='转入', project_id=other, card_id=card['id'])
    extra = create(client, 'accounts', name='归档的正确账户', project_id=other, status='archived')
    out, incoming = transfer(client, payload(source, target))
    corrected = update(client, out, project_id=other, account_id=extra['id'])
    changed_out, changed_in = pair(client, out['transfer_id'])
    assert corrected == changed_out
    assert corrected['kind'] == 'transfer_out' and corrected['amount'] == '-1000.00'
    assert (corrected['project_id'], corrected['account_id'], corrected['card_id']) == (other, extra['id'], None)
    assert changed_out['version'] == changed_in['version'] != out['version']
    assert {key: changed_in[key] for key in changed_in if key != 'version'} == {key: incoming[key] for key in incoming if key != 'version'}
    assert ledger(client)['total_amount'] == '0.00'
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 2
    replay(client, 'undo', operation)
    assert pair(client, out['transfer_id']) == [out, incoming]
    replay(client, 'redo', operation)
    assert pair(client, out['transfer_id']) == [changed_out, changed_in]
    same = {**entry_fields(changed_out), 'account_id': target['id']}
    assert client.put(f"/api/m13/ledger/entries/{out['id']}", json=same).status_code == 400
    assert pair(client, out['transfer_id']) == [changed_out, changed_in]


def test_binding_and_unbinding_are_assignments(scene):
    client, (project, _) = scene
    card = create(client, 'cards')
    account = create(client, 'accounts', name='绑定与解绑', project_id=project)
    bound = edit(client, 'accounts', account, card_id=card['id'])
    edit(client, 'accounts', bound, card_id=None)
    response = client.get(f"/api/m13/accounts/{account['id']}/assignments")
    assert response.status_code == 200
    assert [(row['change_kind'], row['previous_card_id'], row['card_id']) for row in response.json()] == [
        ('assignment', None, None), ('assignment', None, card['id']), ('assignment', None, None)]
