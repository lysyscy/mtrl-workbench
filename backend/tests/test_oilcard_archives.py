"""通过真实 API/事务核油卡档案、当前关联及安全操作历史。"""
from io import BytesIO
from pathlib import Path
import runpy
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from openpyxl import load_workbook
import pytest

pytestmark = pytest.mark.db
from fastapi.testclient import TestClient

from app.core import session as SESS
from app.core.db import session_scope
from app.main import create_app
from app.mod01_projects.models import Project
from app.mod13_oilcard.models import OilAccount


@pytest.fixture
def scene(rollback_db, monkeypatch):
    monkeypatch.setattr(SESS, 'secret', lambda: b'oilcard-isolated-test-only')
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
    return result.json()['item']


def edit(client, path, row, **fields):
    data = {key: value for key, value in row.items() if key not in ('id', 'request_id')}
    result = client.put(f"/api/m13/{path}/{row['id']}", json={**data, **fields})
    assert result.status_code == 200, result.text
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


def test_primary_holder_edits(scene):
    client, _ = scene
    primary = create(client, 'cards', kind='primary', holder=' 史 ', remark='保留')
    assert primary['holder'] == '史'
    changed = edit(client, 'cards', primary, holder=' 张三 ')
    assert (changed['holder'], changed['remark']) == ('张三', '保留')
    updated = edit(client, 'cards', changed, remark='新备注')
    assert updated['holder'] == '张三'
    stale = client.put(f"/api/m13/cards/{primary['id']}", json={
        'kind': 'primary', 'version': primary['version'], 'holder': '旧值'})
    assert stale.status_code == 409
    assert updated in read(client)['cards']
    rejected = client.post('/api/m13/cards', json={
        'request_id': str(uuid4()), 'parent_card_id': primary['id'], 'holder': '张三'})
    assert rejected.status_code == 400
    assert client.post('/api/m13/cards', json={
        'request_id': str(uuid4()), 'kind': 'primary', 'holder': '字' * 65}).status_code == 422


def test_primary_holder_migration(scene, rollback_db):
    client, _ = scene
    cases = [
        ('primary', ' 持卡人： 史 ', '史'),
        ('primary', '持卡人:\t张三 ', '张三'),
        ('primary', '　持卡人：　张三　', '张三'),
        ('primary', '持卡人：　', ''),
        ('primary', '持卡人：' + '字' * 64, '字' * 64),
        ('primary', '持卡人：' + '字' * 65, ''),
        ('primary', '持卡人： \t', ''),
        ('primary', '持卡人：张三\n其他事项', ''),
        ('primary', '备注 持卡人：史', ''),
        ('secondary', '持卡人：史', ''),
    ]
    ids = [create(client, 'cards', kind=kind, remark=remark)['id'] for kind, remark, _ in cases]
    migration = runpy.run_path(str(Path(__file__).parents[1] / 'alembic/versions/oilholder261224_oilcard_holder.py'))
    with Operations.context(MigrationContext.configure(rollback_db)):
        migration['downgrade']()
        migration['upgrade']()
        for card_id, (_, remark, holder) in zip(ids, cases, strict=True):
            row = rollback_db.execute(text('SELECT holder, remark FROM oil_card WHERE id = :id'), {'id': card_id}).one()
            assert row == (holder, remark)
        migration['downgrade']()
        assert rollback_db.scalar(text('SELECT remark FROM oil_card WHERE id = :id'), {'id': ids[1]}) == '持卡人:\t张三 '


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
        proj_a = session.get(Project, project_a)
        proj_b = session.get(Project, project_b)
        acct_c = session.get(OilAccount, c['id'])
        assert proj_a is not None
        assert proj_b is not None
        assert acct_c is not None
        assert proj_a.status == 'active'
        assert proj_b.status == 'archived'
        assert acct_c.status == 'active'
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


def test_secondary_card_reclaim_guards_custody_and_export(scene):
    client, (project_a, _) = scene
    primary = create(client, 'cards', card_no='0000123456789001', kind='primary')
    secondary = create(client, 'cards', card_no='0001234567890002', parent_card_id=primary['id'])
    account = create(client, 'accounts', name='项目甲用卡', project_id=project_a, card_id=secondary['id'])

    primary_payload = {key: value for key, value in primary.items() if key not in ('id', 'request_id')}
    assert client.put(f"/api/m13/cards/{primary['id']}", json={**primary_payload, 'status': 'reclaimed'}).status_code == 400

    secondary_payload = {key: value for key, value in secondary.items() if key not in ('id', 'request_id')}
    blocked_reclaim = client.put(f"/api/m13/cards/{secondary['id']}", json={**secondary_payload, 'status': 'reclaimed'})
    assert blocked_reclaim.status_code == 400
    assert account['name'] in blocked_reclaim.json()['message']

    edit(client, 'accounts', account, status='archived')
    reclaimed = edit(client, 'cards', secondary, status='reclaimed')
    assert reclaimed['status'] == 'reclaimed'

    blocked_primary = client.put(f"/api/m13/cards/{primary['id']}", json={**primary_payload, 'status': 'archived'})
    assert blocked_primary.status_code == 400
    assert secondary['card_no'] in blocked_primary.json()['message']

    custody = client.get(f"/api/m13/cards/{secondary['id']}/custody").json()
    assert len(custody) == 1
    assert custody[0]['event_kind'] == 'reclaimed'
    assert custody[0]['account_id'] is None
    assert custody[0]['project_id'] is None

    with_delete = read(client, include_delete_status=True)
    card_row = next(row for row in with_delete['cards'] if row['id'] == secondary['id'])
    assert card_row['deletable'] is False
    assert client.post(f"/api/m13/cards/{secondary['id']}/delete", json={'version': reclaimed['version']}).status_code == 400

    workbook = load_workbook(BytesIO(client.get('/api/m13/export').content))
    rows = list(workbook['实体油卡'].values)
    statuses = {row[1]: row[-2] for row in rows[1:]}
    assert statuses[primary['card_no']] == '在用'
    assert statuses[secondary['card_no']] == '机关回收'
