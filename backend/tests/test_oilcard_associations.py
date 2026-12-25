"""行内换卡、历史事件读取及账务归属更正的真实事务保护。"""

import pytest
pytestmark = pytest.mark.db
from io import BytesIO

from openpyxl import load_workbook

from tests.test_oilcard_archives import create, edit, read, scene as scene
from tests.test_oilcard_ledger import entry, ledger, saved_refund, summary, update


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
    assert assignment['change_kind'] == 'replacement'
    assert assignment['previous_card_id'] == old['id']
    assert assignment['card_id'] == new_id
    assert assignment['changed_by']
    assert next(row for row in read(client)['accounts'] if row['id'] == shared['id']) == shared
    assert next(row for row in read(client)['cards'] if row['id'] == old['id']) == old
    assert next(row for row in read(client)['cards'] if row['id'] == primary['id']) == primary
    after = entry(client, replaced, '200', remark='新卡充值')
    assert before['card_id'] == old['id']
    assert after['card_id'] == new_id
    refund = saved_refund(client, before, '-10', remark='原卡退款')
    assert refund['card_id'] == old['id']
    assert refund['project_id'] == project
    moved = edit(client, 'accounts', replaced, project_id=other, status='archived')
    assert {row['id']: row['project_id'] for row in ledger(client)['entries']} == {
        row['id']: project for row in (before, after, refund)}
    assert update(client, before, remark='仅更正旧账备注')['card_id'] == old['id']
    assert update(client, refund, date_text='2026-10-31')['card_id'] == old['id']
    assert summary(client)['total_amount'] == '1190.00'
    assert any(row['card_id'] == old['id'] and not row['current'] for row in summary(client)['rows'] if row['account_id'] == account['id'])
    trail = client.get(assignments).json()
    assert [row['change_kind'] for row in trail] == ['assignment', 'replacement', 'assignment']
    assert trail[1]['previous_card_id'] == old['id']
    assert trail[1]['card_id'] == new_id
    assert (trail[2]['previous_card_id'], trail[2]['card_id'], trail[2]['project_id']) == (None, new_id, other)
    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content), data_only=True)
    history_row = next(row for row in workbook['账户关联历史'].values if row[0] == assignment['id'])
    assert history_row[6:10] == (new['card_no'], old['id'], old['card_no'], '换卡')
    edit(client, 'accounts', moved, status='active')
    assert len(client.get(assignments).json()) == 3
    assert next(row for row in read(client)['accounts'] if row['id'] == account['id'])['remark'] == '账户独立备注'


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
