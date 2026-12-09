"""通过真实 API/事务核油卡档案、当前关联及安全操作历史。"""
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import session as SESS
from app.core.db import session_scope
from app.main import create_app
from app.mod01_projects.models import Project
from app.mod13_oilcard.models import OilAccount, OilCard


@pytest.fixture
def scene(rollback_db, monkeypatch):
    from app import history_api
    monkeypatch.setattr(SESS, 'secret', lambda: b'oilcard-isolated-test-only')
    monkeypatch.setattr(history_api, 'active_account', lambda s, identity: object())
    with session_scope() as session:
        first = Project(project_type='normal', name_full='油卡测试甲', warehouse_name='__oilcard_a__', disp='甲')
        second = Project(project_type='normal', name_full='油卡测试乙', warehouse_name='__oilcard_b__', disp='乙', status='archived')
        session.add_all([first, second])
        session.flush()
        projects = [first.id, second.id]
    with TestClient(create_app()) as client:
        client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_actor__'))
        yield client, projects


def create(client, path, **fields):
    result = client.post(f'/api/m13/{path}', json={'request_id': str(uuid4()), **fields})
    assert result.status_code == 200, result.text
    assert result.headers.get('X-Operation-History') == 'recorded'
    return result.json()['item']


def edit(client, path, row, **fields):
    data = {key: value for key, value in row.items() if key not in ('id', 'request_id')}
    result = client.put(f"/api/m13/{path}/{row['id']}", json={**data, **fields})
    assert result.status_code == 200, result.text
    assert result.headers.get('X-Operation-History') == 'recorded'
    return result.json()['item']


def read(client, *, include_delete_status=False):
    response = client.get('/api/m13/archives')
    assert response.status_code == 200
    data = response.json()
    if not include_delete_status:
        for rows in data.values():
            for row in rows:
                del row['deletable'], row['delete_block_reason']
    return data


def test_archive_last_account_with_or_without_card_is_one_reversible_operation(scene):
    client, (project, _) = scene
    card = create(client, 'cards', card_no='0001234567890123456')
    account = create(client, 'accounts', name='最后一户', project_id=project, card_id=card['id'])
    other = create(client, 'accounts', name='另一户', project_id=project, card_id=card['id'])
    path = f"/api/m13/accounts/{account['id']}/archive"
    both = {'version': account['version'], 'card_version': card['version']}
    before = read(client)
    assert client.post(path, json=both).status_code == 400
    assert read(client) == before
    edit(client, 'accounts', other, status='archived')
    assert client.post(path, json={**both, 'card_version': str(uuid4())}).status_code == 409
    assert read(client)['accounts'][0]['status'] == 'active'
    result = client.post(path, json={'version': account['version']})
    assert result.status_code == 200 and result.json()['card'] is None
    assert read(client)['cards'][0]['status'] == 'active'
    account = edit(client, 'accounts', result.json()['item'], status='active')
    result = client.post(path, json={**both, 'version': account['version']})
    assert result.status_code == 200, result.text
    assert result.headers.get('X-Operation-History') == 'recorded'
    assert result.json()['item']['status'] == result.json()['card']['status'] == 'archived'
    operation = client.get('/api/history/status').json()['undo']
    undone = client.post('/api/history/undo', json={'operation_id': operation['id']})
    assert undone.status_code == 200, undone.text
    assert read(client)['accounts'][0]['status'] == read(client)['cards'][0]['status'] == 'active'


def test_roundtrip_multiple_accounts_unknown_cards_and_independent_archive(scene):
    client, (project_a, project_b) = scene
    primary = create(client, 'cards', card_no='0000123456789012', kind='primary', remark='主卡圈存资料')
    secondary = create(client, 'cards', card_no='0001234567890123456', parent_card_id=primary['id'], remark='副卡资料')
    unknown = create(client, 'cards', card_no=None)
    another_unknown = create(client, 'cards', card_no=None)
    assert unknown['id'] != another_unknown['id']
    a = create(client, 'accounts', name='车辆一', project_id=project_a, card_id=secondary['id'], remark='账户独立备注')
    b = create(client, 'accounts', name='车辆二', project_id=project_a, card_id=secondary['id'])
    c = create(client, 'accounts', name='乙用途', project_id=project_b, card_id=secondary['id'])
    no_card = create(client, 'accounts', name='卡号待核', project_id=project_a)
    assert len({a['id'], b['id'], c['id'], no_card['id']}) == 4
    a = edit(client, 'accounts', a, status='archived')
    with session_scope() as session:
        assert session.get(Project, project_a).status == 'active'
        assert session.get(Project, project_b).status == 'archived'
        assert session.get(OilAccount, c['id']).status == 'active'
    a = edit(client, 'accounts', a, status='active', project_id=project_b, card_id=unknown['id'])
    data = read(client)
    assert next(row for row in data['cards'] if row['id'] == primary['id'])['card_no'] == '0000123456789012'
    assert next(row for row in data['cards'] if row['id'] == secondary['id'])['card_no'] == '0001234567890123456'
    assert next(row for row in data['accounts'] if row['id'] == a['id']) == a
    assert a['remark'] == '账户独立备注'
    assert next(row for row in data['cards'] if row['id'] == primary['id'])['remark'] == '主卡圈存资料'
    trail = client.get(f"/api/m13/accounts/{a['id']}/assignments").json()
    assert [(row['project_id'], row['card_id']) for row in trail] == [(project_a, secondary['id']), (project_b, unknown['id'])]
    assert all(row['changed_by'] for row in trail)
    impact = client.get(f'/api/m01/projects/{project_a}/delete-impact').json()
    assert not impact['can_delete']
    assert any(group['label'] == '油卡关联历史' and group['count'] for group in impact['groups'])


def test_auth_idempotency_text_number_and_versions(scene):
    client, (project_a, _) = scene
    request_id = str(uuid4())
    fields = {'request_id': request_id, 'card_no': '0001234567890123456'}
    client.cookies.clear()
    before = read(client)
    assert client.post('/api/m13/cards', json=fields).status_code == 401
    assert read(client) == before
    client.cookies.set(SESS.COOKIE_NAME, SESS.make('__oilcard_actor__'))
    first = client.post('/api/m13/cards', json=fields).json()['item']
    duplicate = client.post('/api/m13/cards', json=fields).json()['item']
    assert first == duplicate
    assert len(read(client)['cards']) == 1
    assert client.post('/api/m13/cards', json={'request_id': str(uuid4()), 'card_no': 1234567890123456}).status_code == 422
    account_request = {'request_id': str(uuid4()), 'name': '往返测试', 'project_id': project_a, 'card_id': first['id']}
    account = client.post('/api/m13/accounts', json=account_request).json()['item']
    assert client.post('/api/m13/accounts', json=account_request).json()['item'] == account
    assert len(client.get(f"/api/m13/accounts/{account['id']}/assignments").json()) == 1
    updated = edit(client, 'accounts', account, remark='其他窗口已保存')
    stale = {key: value for key, value in account.items() if key not in ('id', 'request_id')}
    response = client.put(f"/api/m13/accounts/{account['id']}", json={**stale, 'name': '过期覆盖'})
    assert response.status_code == 409
    assert next(a for a in read(client)['accounts'] if a['id'] == account['id']) == updated


def test_invalid_management_relationship_does_not_change_archives(scene):
    client, (project_a, _) = scene
    primary = create(client, 'cards', kind='primary')
    secondary = create(client, 'cards', parent_card_id=primary['id'])
    create(client, 'accounts', name='关联副卡', project_id=project_a, card_id=secondary['id'])
    before = read(client)
    assert client.post('/api/m13/accounts', json={'request_id': str(uuid4()), 'name': '不能挂主卡', 'project_id': project_a, 'card_id': primary['id']}).status_code == 400
    for row, fields in [(primary, {'kind': 'secondary'}), (secondary, {'kind': 'primary', 'parent_card_id': None}), (secondary, {'parent_card_id': secondary['id']})]:
        payload = {key: value for key, value in row.items() if key not in ('id', 'request_id')}
        assert client.put(f"/api/m13/cards/{row['id']}", json={**payload, **fields}).status_code == 400
    assert read(client) == before


def test_account_creation_and_association_change_safe_undo_redo(scene):
    client, (project_a, project_b) = scene
    card = create(client, 'cards', card_no='0123456789012345')
    account = create(client, 'accounts', name='可撤销账户', project_id=project_a, card_id=card['id'])
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 2
    assert client.post('/api/history/undo', json={'operation_id': operation['id']}).json()['ok']
    assert not read(client)['accounts']
    assert client.post('/api/history/redo', json={'operation_id': operation['id']}).json()['ok']
    account = next(a for a in read(client)['accounts'] if a['id'] == account['id'])
    changed = edit(client, 'accounts', account, project_id=project_b, remark='新备注')
    operation = client.get('/api/history/status').json()['undo']
    assert operation['count'] == 2
    assert client.post('/api/history/undo', json={'operation_id': operation['id']}).json()['ok']
    assert next(a for a in read(client)['accounts'] if a['id'] == account['id']) == account
    assert len(client.get(f"/api/m13/accounts/{account['id']}/assignments").json()) == 1
    assert client.post('/api/history/redo', json={'operation_id': operation['id']}).json()['ok']
    assert next(a for a in read(client)['accounts'] if a['id'] == account['id']) == changed
    with session_scope() as session:
        assert session.scalar(select(OilCard).where(OilCard.id == card['id'])).card_no == '0123456789012345'


def test_secondary_card_reclaim_guards_custody_and_export(scene):
    client, (project_a, _) = scene
    primary = create(client, 'cards', card_no='0000123456789001', kind='primary')
    secondary = create(client, 'cards', card_no='0001234567890002', parent_card_id=primary['id'])
    account = create(client, 'accounts', name='项目甲用卡', project_id=project_a, card_id=secondary['id'])

    primary_payload = {key: value for key, value in primary.items() if key not in ('id', 'request_id')}
    assert client.put(f"/api/m13/cards/{primary['id']}", json={**primary_payload, 'status': 'reclaimed'}).status_code == 400

    secondary_payload = {key: value for key, value in secondary.items() if key not in ('id', 'request_id')}
    blocked_reclaim = client.put(f"/api/m13/cards/{secondary['id']}", json={**secondary_payload, 'status': 'reclaimed'})
    assert blocked_reclaim.status_code == 400 and account['name'] in blocked_reclaim.json()['message']

    edit(client, 'accounts', account, status='archived')
    reclaimed = edit(client, 'cards', secondary, status='reclaimed')
    assert reclaimed['status'] == 'reclaimed'

    blocked_primary = client.put(f"/api/m13/cards/{primary['id']}", json={**primary_payload, 'status': 'archived'})
    assert blocked_primary.status_code == 400 and secondary['card_no'] in blocked_primary.json()['message']

    custody = client.get(f"/api/m13/cards/{secondary['id']}/custody").json()
    assert len(custody) == 1
    assert custody[0]['event_kind'] == 'reclaimed'
    assert custody[0]['account_id'] is None and custody[0]['project_id'] is None

    with_delete = read(client, include_delete_status=True)
    card_row = next(row for row in with_delete['cards'] if row['id'] == secondary['id'])
    assert card_row['deletable'] is False
    assert client.post(f"/api/m13/cards/{secondary['id']}/delete", json={'version': reclaimed['version']}).status_code == 400

    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content))
    rows = list(workbook['实体油卡'].values)
    statuses = {row[1]: row[-2] for row in rows[1:]}
    assert statuses[primary['card_no']] == '在用'
    assert statuses[secondary['card_no']] == '机关回收'


def test_archive_account_with_reclaim_and_auto_dispatch_are_atomically_reversible(scene):
    client, (project_a, project_b) = scene
    card = create(client, 'cards', card_no='0001234567890010')
    first = create(client, 'accounts', name='老项目账户', project_id=project_a, card_id=card['id'])

    archive_resp = client.post(
        f"/api/m13/accounts/{first['id']}/archive",
        json={'version': first['version'], 'card_version': card['version'], 'card_action': 'reclaim'},
    )
    assert archive_resp.status_code == 200, archive_resp.text
    assert archive_resp.headers.get('X-Operation-History') == 'recorded'
    assert archive_resp.json()['item']['status'] == 'archived'
    assert archive_resp.json()['card']['status'] == 'reclaimed'

    custody = client.get(f"/api/m13/cards/{card['id']}/custody").json()
    assert [(row['event_kind'], row['account_id'], row['project_id']) for row in custody] == [
        ('reclaimed', first['id'], project_a),
    ]

    op = client.get('/api/history/status').json()['undo']
    assert client.post('/api/history/undo', json={'operation_id': op['id']}).status_code == 200
    after_undo = read(client)
    assert next(a for a in after_undo['accounts'] if a['id'] == first['id'])['status'] == 'active'
    assert next(c for c in after_undo['cards'] if c['id'] == card['id'])['status'] == 'active'
    assert client.get(f"/api/m13/cards/{card['id']}/custody").json() == []

    assert client.post('/api/history/redo', json={'operation_id': op['id']}).status_code == 200
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'reclaimed'

    second = create(client, 'accounts', name='新项目账户', project_id=project_b, card_id=card['id'])
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'active'
    custody = client.get(f"/api/m13/cards/{card['id']}/custody").json()
    assert [(row['event_kind'], row['account_id'], row['project_id']) for row in custody] == [
        ('reclaimed', first['id'], project_a),
        ('dispatched', second['id'], project_b),
    ]
    create_op = client.get('/api/history/status').json()['undo']
    assert client.post('/api/history/undo', json={'operation_id': create_op['id']}).status_code == 200
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'reclaimed'
    assert len(client.get(f"/api/m13/cards/{card['id']}/custody").json()) == 1

    unbound = create(client, 'accounts', name='待绑卡账户', project_id=project_b)
    edit(client, 'accounts', unbound, card_id=card['id'])
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'active'
    custody = client.get(f"/api/m13/cards/{card['id']}/custody").json()
    assert custody[-1]['event_kind'] == 'dispatched' and custody[-1]['account_id'] == unbound['id']
    bind_op = client.get('/api/history/status').json()['undo']
    assert client.post('/api/history/undo', json={'operation_id': bind_op['id']}).status_code == 200
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'reclaimed'
    assert len(client.get(f"/api/m13/cards/{card['id']}/custody").json()) == 1

    archived_first = next(a for a in read(client)['accounts'] if a['id'] == first['id'])
    edit(client, 'accounts', archived_first, status='active')
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'active'
    custody = client.get(f"/api/m13/cards/{card['id']}/custody").json()
    assert custody[-1]['event_kind'] == 'dispatched' and custody[-1]['account_id'] == first['id']
    enable_op = client.get('/api/history/status').json()['undo']
    assert client.post('/api/history/undo', json={'operation_id': enable_op['id']}).status_code == 200
    assert next(c for c in read(client)['cards'] if c['id'] == card['id'])['status'] == 'reclaimed'
    assert len(client.get(f"/api/m13/cards/{card['id']}/custody").json()) == 1
