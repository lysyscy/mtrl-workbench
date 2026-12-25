"""Mechanical routes on guarded PostgreSQL savepoints; no production/i8 reads."""
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
from io import BytesIO
import json
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

pytestmark = pytest.mark.db
from openpyxl import load_workbook
from sqlalchemy import select

from app.core import app_settings, db
from app.core.session import set_current_name
from app.core.errors import AppError, MustReportError
from app.mod01_projects.models import Project
from app.mod03_notice import notice_api_router as notice_api
from app.mod03_notice.models import PaymentNotice
from app.mod06_proc.models import ProcMechManual
from app.mod06_proc.workbench_models import MechanicalNoticeMatch, MechanicalWorkbenchRecord, MechanicalWorkbenchPreview
from app.mod06_proc import workbench, workbench_api as API, workbench_i8
from app.mod02_i8 import browser_broker
from app.mod02_i8.models import RunRecord
from tests.test_mechanical_workbench import session as session


@pytest.fixture
def api(session, monkeypatch, tmp_path):
    factory = db.get_session_factory()
    with factory.begin() as session:
        for wh, phid in [('甲', 'i8-a'), ('乙', 'i8-b')]:
            project = session.scalar(select(Project).where(Project.warehouse_name == wh))
            assert project is not None
            project.phid = phid

    tracker = {'active': 0, 'commits': 0, 'rollbacks': 0}

    @contextmanager
    def session_scope():
        with factory() as session:
            tracker['active'] += 1
            try:
                yield session
                session.commit()
                tracker['commits'] += 1
            except Exception:
                session.rollback()
                tracker['rollbacks'] += 1
                raise
            finally:
                tracker['active'] -= 1

    monkeypatch.setattr(API, 'session_scope', session_scope)
    monkeypatch.setattr(API, 'current_operator', lambda: 'isolated-test')
    from app.report_export import mechanical_export, service as exports
    monkeypatch.setattr(exports, 'EXPORT_ROOT', tmp_path)

    captured = []

    def export(snapshot, output):
        assert tracker['active'] == 0
        captured.append(deepcopy(snapshot))
        return mechanical_export.export(snapshot, output)

    monkeypatch.setitem(API.export_registry._REG, 'mechanical', SimpleNamespace(export=export))
    app = FastAPI()
    broker = browser_broker.BrowserBroker()
    origin = 'https://i8.example.test'
    broker.connect('isolated-test', 'test', origin)
    monkeypatch.setattr(browser_broker, '_BROKER', broker)
    monkeypatch.setattr(app_settings, 'effective', lambda key, default: origin if key == 'i8_base_url' else default)

    @app.middleware('http')
    async def bind_identity(request: Request, call_next):
        set_current_name('isolated-test')
        return await call_next(request)

    @app.exception_handler(AppError)
    async def app_error(request: Request, error: AppError):
        return JSONResponse(status_code=error.http_status, content={'ok': False, **error.to_payload()})

    monkeypatch.setattr(notice_api, 'session_scope', session_scope)
    app.include_router(notice_api.api_router)
    app.include_router(API.router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, factory=factory, tracker=tracker, captured=captured)


def full_state(api, ym=''):
    with api.factory() as session:
        return workbench.state(session, ym)


def draft(**changes):
    return {'warehouse': '甲', 'ym': '2026-09', 'category': 'zero', 'revision': 0,
            'rows': [{'id': 'row-a', 'device': '升降车', 'amount': '103.00', 'tax': '3%专',
                      'rate': '103.00', 'qty': '1', 'date': '1日至3日', 'plate': ''}], **changes}


def test_get_post_public_contract_and_persisted_detail_totals(api):
    response = api.client.get('/api/m06/workbench/page', params={'ym': '2026-09'})
    assert response.status_code == 200
    initial = response.json()
    assert {p['warehouse'] for p in initial['projects']} == {'甲', '乙'}
    assert initial['details'] == []
    effective = next(r for r in initial['effective'] if r['warehouse'] == '甲')
    assert effective['values']['mech_2'] is None
    saved = api.client.post('/api/m06/workbench/details-save', json=draft())
    assert saved.status_code == 200
    assert saved.json()['totals'] == {'gross': '103.00', 'net': '100.00'}
    state = full_state(api, '2026-09')
    assert state['details'][0]['rows'][0]['date'] == '1日至3日'
    assert next(r for r in state['effective'] if r['warehouse'] == '甲')['values']['mech_2'] == '103.00'
    with api.factory() as session:
        assert str(session.scalar(select(ProcMechManual)).mech_4) == '100.00'


def test_page_route_is_current_month_while_full_state_keeps_saved_contract(api):
    assert api.client.post('/api/m06/workbench/details-save', json=draft()).status_code == 200
    assert api.client.post('/api/m06/workbench/details-save', json=draft(ym='2026-08')).status_code == 200
    page = api.client.get('/api/m06/workbench/page', params={'ym': '2026-09'})
    assert page.status_code == 200
    page = page.json()
    full = full_state(api, '2026-09')
    assert page['months'] == full['months'] == ['2026-08', '2026-09']
    assert len(page['details']) == 1
    assert len(full['details']) == 2
    assert page['details'][0]['rows'] == next(row for row in full['details'] if row['ym'] == '2026-09')['rows']
    assert 'source' not in page['effective'][0]
    assert 'source' in full['effective'][0]
    assert page['history_bases'] == full['history_bases']
    assert len(page['company_rows']) == 2
    assert all(len(row['values']) == 15 for row in page['company_rows'])
    response = api.client.get('/api/m06/workbench/page', params={'ym': 'invalid'})
    assert response.status_code == 400


@pytest.mark.parametrize(('name', 'payload'), [('unsupported-action', {}), ('details-save', draft(warehouse='未知项目'))])
def test_illegal_action_and_unmapped_warehouse_do_not_write(api, name, payload):
    response = api.client.post('/api/m06/workbench/' + name, json=payload)
    assert response.status_code == 400
    assert response.json()['ok'] is False
    with api.factory() as session:
        assert list(session.scalars(select(MechanicalWorkbenchRecord))) == []
        assert list(session.scalars(select(ProcMechManual))) == []
    assert api.tracker['rollbacks'] == 1


def test_route_failure_rolls_back_already_flushed_changes(api, monkeypatch):
    original_action = workbench.action

    def fail_after_write(session, name, payload, operator=''):
        original_action(session, name, payload, operator)
        raise MustReportError('模拟确认失败，整次写入回滚')

    monkeypatch.setattr(workbench, 'action', fail_after_write)
    response = api.client.post('/api/m06/workbench/details-save', json=draft())
    assert response.status_code == 400
    assert api.tracker['rollbacks'] == 1
    with api.factory() as session:
        assert list(session.scalars(select(MechanicalWorkbenchRecord))) == []
        assert list(session.scalars(select(ProcMechManual))) == []
    assert full_state(api)['details'] == []


def test_export_reads_saved_state_and_freezes_each_workbook(api):
    assert api.client.post('/api/m06/workbench/details-save', json=draft()).status_code == 200
    # An incoming GET query cannot insert a browser's unsaved draft into output.
    params = {'ym': '2026-09', 'projects': json.dumps(['甲']),
              'rows': json.dumps([{'id': 'unsaved', 'amount': '9999.00'}])}
    first = api.client.get('/api/m06/workbench/export', params=params)
    assert first.status_code == 200
    assert workbook_amounts(first) == (103, 103, 100)
    changed = draft(revision=1)
    changed['rows'][0]['amount'] = '206.00'
    assert api.client.post('/api/m06/workbench/details-save', json=changed).status_code == 200
    second = api.client.get('/api/m06/workbench/export', params=params)
    assert workbook_amounts(second) == (206, 206, 200)
    assert workbook_amounts(first) == (103, 103, 100)
    assert api.captured[0]['details'][0]['rows'][0]['amount'] == '103.00'
    assert api.captured[0]['effective'][0]['values']['mech_2'] == '103.00'


def workbook_amounts(response):
    assert response.status_code == 200, response.text
    with BytesIO(response.content) as source:
        workbook = load_workbook(source, data_only=True)
        try:
            assert workbook.sheetnames == ['工程公司汇总表', '零租设备月报表', '包月外租设备月报']
            company, zero, _ = workbook.worksheets
            return company['J6'].value, zero['G6'].value, zero['I6'].value
        finally:
            workbook.close()


def test_export_unknown_project_is_rejected_before_exporter(api):
    response = api.client.get('/api/m06/workbench/export',
                              params={'ym': '2026-09', 'projects': json.dumps(['甲', '不存在'])})
    assert response.status_code == 400
    assert '映射' in response.json()['message']
    assert not api.captured


def test_i8_network_fetch_happens_outside_database_session(api, monkeypatch):
    from datetime import datetime
    calls = []
    fetched_at = []

    class Client:
        def __init__(self):
            assert api.tracker['active'] == 0
            calls.append('create')

        def close(self):
            assert api.tracker['active'] == 0
            calls.append('close')

    def fetch_lists(client):
        assert isinstance(client, Client)
        assert api.tracker['active'] == 0
        calls.append('fetch')
        fetched_at.append(datetime.now())
        return {'usage': {'total': 1, 'rows': [{'id': 'u1', 'projectId': 'i8-a', 'projectName': '甲原项目',
                                               'amount': '100.00', 'approval': None}]},
                'project': {'total': 0, 'rows': []}, 'team': {'total': 0, 'rows': []}}

    monkeypatch.setattr(workbench_i8, 'open_i8_client', lambda *, owner: Client())
    monkeypatch.setattr(workbench_i8, 'fetch_lists', fetch_lists)
    response = api.client.post('/api/m06/workbench/i8-fetch', json={'session_mode': 'browser', 'device_id': 'test', 'request_id': 'network-boundary', 'allow_kick': True})
    assert response.status_code == 200
    body = response.json()
    assert body['counts'] == {'usage': 1, 'project': 0, 'team': 0}
    assert body['projects'][0]['warehouse'] == '甲'
    assert body['projects'][0]['totals']['usage'] == '100.00'
    with api.factory() as session:
        record = session.get(RunRecord, body['run_record_id'])
        assert record.status == 'success'
        assert record.triggered_by == 'isolated-test'
        assert record.total_count == record.success_count == 1
        assert record.started_at <= fetched_at[0] <= record.finished_at
        assert record.detail['counts'] == body['counts']
    assert calls == ['create', 'fetch', 'close']
    assert api.tracker['active'] == 0
    state = full_state(api)
    assert 'discoveries' not in state
    assert body['projects'][0]['diff']['unmapped_count'] == 1
    assert body['projects'][0]['diff']['added'][0]['id'] == 'u1'
    assert body['missing_projects'] == []
    assert state['i8'] == []  # Fetch is a preview until an explicit confirmation.


def test_i8_network_failure_does_not_open_write_session(api, monkeypatch):
    def fail_read(projects, previous, **kw):
        assert api.tracker['active'] == 0
        raise MustReportError('读取失败，旧值保持')

    monkeypatch.setattr(workbench_i8, 'read_preview', fail_read)
    response = api.client.post('/api/m06/workbench/i8-fetch', json={'session_mode': 'browser', 'device_id': 'test'})
    assert response.status_code == 400
    assert api.tracker['commits'] == 2  # Project lookup and independent failure record.
    assert api.tracker['rollbacks'] == 0
    with api.factory() as session:
        assert list(session.scalars(select(MechanicalWorkbenchRecord))) == []
        assert list(session.scalars(select(MechanicalWorkbenchPreview))) == []
        record = session.scalar(select(RunRecord).where(RunRecord.target == '机械费三类来源（当前累计）')
                                .order_by(RunRecord.id.desc()))
        assert record.status == 'failed'
        assert record.triggered_by == 'isolated-test'
        assert record.error_message == '读取失败，旧值保持'


def test_fetch_passes_shell_archive_and_keywords_without_holding_session(api, monkeypatch):
    from app.mod01_projects import service as projects_service
    from app.mod06_proc.workbench_i8 import normalize
    with api.factory.begin() as s:
        shell = Project(project_type='shell', name_full='小微壳', phid='shared-key')
        s.add(shell)
        s.flush()
        shell_id = shell.id
        for wh, keyword in [('甲', '大唐'), ('乙', '百利')]:
            row = s.scalar(select(Project).where(Project.warehouse_name == wh))
            row.phid, row.project_type, row.parent_shell_id, row.match_keywords = 'shared-key', 'small', shell_id, [keyword]
    original_all = projects_service.all_projects
    monkeypatch.setattr(projects_service, 'all_projects', lambda s: [*original_all(s), s.get(Project, shell_id)])

    class Client:
        def __init__(self, **kw):
            assert api.tracker['active'] == 0
            assert kw == {}
        def close(self):
            pass

    monkeypatch.setattr(workbench_i8, 'open_i8_client', lambda *, owner: Client())
    lists = {kind: {'total': 2, 'rows': [normalize({'phid': keyword + kind, 'phid_pc': 'shared-key',
              'bill_name': keyword, 'u_fyze': '10', 'u_bqjse': '10', 'u_bqspe': '10'}, kind)
              for keyword in ('大唐', '百利')]} for kind in ('usage', 'project', 'team')}
    monkeypatch.setattr(workbench_i8, 'fetch_lists', lambda client: deepcopy(lists))
    response = api.client.post('/api/m06/workbench/i8-fetch', json={'session_mode': 'browser', 'device_id': 'test', 'request_id': 'keywords'})
    assert response.status_code == 200
    preview = response.json()
    assert preview['unmapped_projects'] == []
    assert {p['warehouse'] for p in preview['projects']} == {'甲', '乙'}
    assert all(len(rows) == 1 for p in preview['projects'] for rows in p['sources'].values())
    assert api.client.post('/api/m06/workbench/i8-confirm', json={
        'preview_id': preview['preview_id'], 'warehouses': ['甲', '乙']}).status_code == 200


def test_i8_preview_failure_rolls_back_business_but_keeps_execution_record(api, monkeypatch):
    incoming = {'projects': [{'warehouse': '甲', 'projectId': 'i8-a',
        'sources': {'usage': [{'id': 'u', 'projectId': 'i8-a', 'amount': '1.00'}], 'project': [], 'team': []},
        'complete': {'usage': True, 'project': True, 'team': True}}], 'counts': {'usage': 1, 'project': 0, 'team': 0}}
    monkeypatch.setattr(workbench_i8, 'read_preview', lambda projects, previous, **kw: deepcopy(incoming))
    action = workbench.action

    def fail_after_preview(session, name, payload, operator=''):
        action(session, name, payload, operator)
        raise MustReportError('预览未保存')

    monkeypatch.setattr(workbench, 'action', fail_after_preview)
    response = api.client.post('/api/m06/workbench/i8-fetch', json={'session_mode': 'browser', 'device_id': 'test'})
    assert response.status_code == 400
    with api.factory() as session:
        assert list(session.scalars(select(MechanicalWorkbenchRecord))) == []
        assert list(session.scalars(select(MechanicalWorkbenchPreview))) == []
        record = session.scalar(select(RunRecord).where(RunRecord.target == '机械费三类来源（当前累计）')
                                .order_by(RunRecord.id.desc()))
        assert record.status == 'failed'
        assert record.error_message == '预览未保存'


def test_complete_empty_fetch_keeps_omitted_old_project_out_of_adoption(api, monkeypatch):
    first = {'projects': [{'warehouse': '甲', 'projectId': 'i8-a',
        'sources': {'usage': [{'id': 'u', 'projectId': 'i8-a', 'amount': '100.00'}], 'project': [], 'team': []},
        'complete': {'usage': True, 'project': True, 'team': True}}]}
    preview = api.client.post('/api/m06/workbench/i8-preview', json=first).json()
    assert api.client.post('/api/m06/workbench/i8-confirm', json={
        'preview_id': preview['preview_id'], 'warehouses': ['甲']}).status_code == 200

    class Client:
        def __init__(self, **kw):
            pass
        def close(self):
            pass

    monkeypatch.setattr(workbench_i8, 'open_i8_client', lambda *, owner: Client())
    monkeypatch.setattr(workbench_i8, 'fetch_lists', lambda client: {
        kind: {'total': 0, 'rows': []} for kind in ('usage', 'project', 'team')})
    fetched = api.client.post('/api/m06/workbench/i8-fetch', json={
        'session_mode': 'browser', 'device_id': 'test', 'request_id': 'all-empty'}).json()
    assert all(project['warehouse'] != '甲' for project in fetched['projects'])
    assert fetched['missing_projects'] == [{
        'warehouse': '甲', 'totals': {'usage': '100.00', 'project': '0.00', 'team': '0.00'}, 'fetched_at': None}]
    assert api.client.post('/api/m06/workbench/i8-confirm', json={
        'preview_id': fetched['preview_id'], 'warehouses': ['甲'],
        'allow_reduction': True, 'reduction_reason': '已核实查询权限与范围'}).status_code == 400
    assert full_state(api)['i8'][0]['totals']['usage'] == '100.00'


def test_reconciliation_endpoint_and_actions_share_operator_revision_and_amounts(api):
    url = '/api/m06/workbench/'
    assert api.client.post(url + 'settings', json={'shown_projects': ['甲', '乙'], 'revision': 0}).status_code == 200
    read = api.client.get(url + 'reconciliation', params={'as_of': '2026-01', 'ym': '2024-01'})
    assert read.status_code == 200
    state = read.json()
    assert set(state) == {'ok', 'as_of_month', 'settings', 'projects', 'shown', 'warehouses', 'relations',
                          'reconciling_items', 'billDifferences', 'history_bases',
                          'monthly', 'i8_diffs', 'cycle_map'}
    assert state['as_of_month'] == '2026-01'
    assert state['warehouses'] == ['甲', '乙']
    notice = next(row for row in state['relations'] if row['warehouse'] == '甲' and row['relation'] == 'notice')
    assert (notice['due_cutoff'], notice['notice_tier'], notice['clue_count']) == ('2025-11', 4, 0)
    assert state['monthly']['甲']['notice'] == {
        'matched_groups': [], 'unmatched_reports': [], 'unmatched_notices': [],
        'stale_manual_matches': [], 'excluded_notices': [], 'suggested_matches': [],
    }
    assert api.client.get(url + 'reconciliation', params={'as_of': '2026-13'}).status_code == 400
    assert api.client.post(url + 'i8-period-map', json={'revision': 0, 'periodKey': 'x', 'ym': '2026-11'}).json()['revision'] == 1
    payload = {'warehouse': '甲', 'note': '使用费跨月', 'origin_month': '2025-12',
               'original_amount': '-8.91', 'revision': 0, 'kind': 'timing'}
    for relation in ('report', 'internal', 'notice'):
        assert api.client.post(url + 'reconciling-item-save', json={**payload, 'relation': relation}).status_code == 400
    assert api.client.post(url + 'reconciling-item-clear', json={'id': 'legacy', 'revision': 1}).status_code == 400
    item = api.client.post(url + 'reconciling-item-save', json={**payload, 'relation': 'internal', 'kind': 'permanent'}).json()
    assert (item['original_amount'], item['revision']) == ('-8.91', 1)
    token = {'id': item['id'], 'revision': item['revision']}
    assert api.client.post(url + 'reconciling-item-delete', json={**token, 'revision': 0}).status_code == 400
    assert api.client.post(url + 'reconciling-item-delete', json=token).json()['deleted']
    assert api.client.get(url + 'reconciliation').json()['reconciling_items'] == []


def test_month_offset_and_quick_permanent_routes(api):
    url = '/api/m06/workbench/'
    assert api.client.post(url + 'settings', json={'shown_projects': ['甲'], 'revision': 0}).status_code == 200
    with api.factory.begin() as session:
        workbench.write(session, workbench.key('history', '甲'), {
            'warehouse': '甲', 'base_month': '2025-11', 'report_total': '0.00', 'i6': '0.00',
        }, 0)
        workbench.write(session, workbench.key('i8', '甲'), {
            'warehouse': '甲', 'totals': {'usage': '10.00', 'project': '9.68', 'team': '0.00'},
            'sources': {'usage': [{'id': 'u', 'amount': '10.00', 'periodName': '2026-01'}],
                        'project': [{'id': 'p', 'amount': '9.68', 'periodName': '2026-02'}], 'team': []},
        }, 0)
    payload = {'warehouse': '甲', 'relation': 'internal', 'negative_ym': '2026-01', 'positive_ym': '2026-02'}
    created = api.client.post(url + 'month-offsets', json=payload)
    assert created.status_code == 200
    assert created.json()['amount'] == '9.68'
    offset_id = created.json()['offset_id']
    assert api.client.post(url + 'month-offsets', json=payload).status_code == 400
    state = api.client.get(url + 'reconciliation').json()
    assert [(r['ym'], r['internal_remaining']) for r in state['monthly']['甲']['months']] == [
        ('2026-02', '0.00'), ('2026-01', '-0.32')]
    assert api.client.delete(url + f'month-offsets/{offset_id}', params={'warehouse': '乙'}).status_code == 400
    assert api.client.delete(url + f'month-offsets/{offset_id}').json()['offset_id'] == offset_id
    assert api.client.get(url + 'reconciliation').json()['monthly']['甲']['month_offsets'] == []
    quick = {'warehouse': '甲', 'relation': 'internal', 'kind': 'permanent', 'origin_month': '',
             'original_amount': '-0.32', 'note': '小数尾差', 'revision': 0, 'quick': True}
    saved = api.client.post(url + 'reconciling-item-save', json=quick)
    assert saved.status_code == 200
    assert saved.json()['original_amount'] == '-0.32'
    assert api.client.post(url + 'reconciling-item-save', json=quick).status_code == 400
    state = api.client.get(url + 'reconciliation').json()
    relation = next(r for r in state['relations'] if r['relation'] == 'internal')
    assert (relation['raw'], relation['unexplained']) == ('-0.32', '0.00')


def test_conversion_failure_rolls_back_legacy_withdrawal(api, monkeypatch):
    from app.mod06_proc import reconciling_items

    url = '/api/m06/workbench/'
    assert api.client.post(url + 'settings', json={'shown_projects': ['甲'], 'revision': 0}).status_code == 200
    clue = api.client.post(url + 'matter-save', json={'warehouse': '甲', 'text': '跨月', 'id': 'old',
                           'metadata': {'source': '原单'}}).json()
    saved = reconciling_items.write

    def fail_native_insert(s, record_key, payload, revision):
        if record_key.startswith('reconciling-item:'):
            raise MustReportError('模拟新项写入失败')
        return saved(s, record_key, payload, revision)

    monkeypatch.setattr(reconciling_items, 'write', fail_native_insert)
    failed = api.client.post(url + 'reconciling-item-save', json={'kind': 'permanent', 'original_amount': '0.01',
                             'id': 'legacy-matter:old', 'revision': clue['revision']})
    assert failed.status_code == 400
    assert '模拟新项写入失败' in failed.json()['message']
    rows = api.client.get(url + 'reconciliation').json()['reconciling_items']
    assert [(r['id'], r['revision'], r['metadata']) for r in rows] == [('legacy-matter:old', 1, {'source': '原单'})]


def test_manual_notice_match_validates_scope_undo_and_stale_sources(api):
    url = '/api/m06/workbench'
    assert api.client.post(url + '/settings', json={'shown_projects': ['甲'], 'revision': 0}).status_code == 200
    with api.factory.begin() as session:
        owner = session.scalar(select(Project.id).where(Project.warehouse_name == '甲'))
        other = session.scalar(select(Project.id).where(Project.warehouse_name == '乙'))
        session.add_all([
            ProcMechManual(warehouse_name='甲', ym='2026-09', mech_2=20),
            ProcMechManual(warehouse_name='甲', ym='2026-10', mech_2=31),
        ])
        manual = PaymentNotice(ph_id='manual', bill_no='人工核对', doc_date='2026-11-05', stat_settle=20,
                               ownership_id=owner, category='mechanical', excluded=False)
        auto = PaymentNotice(ph_id='auto', bill_no='同月对平', doc_date='2026-10-05', stat_settle=31,
                             ownership_id=owner, category='mechanical', excluded=False)
        foreign = PaymentNotice(ph_id='foreign', bill_no='外项目', doc_date='2026-11-05', stat_settle=20,
                                ownership_id=other, category='mechanical', excluded=False)
        session.add_all([manual, auto, foreign])
        session.flush()
        manual_id, auto_id, foreign_id = manual.id, auto.id, foreign.id
    payload = {'warehouse': '甲', 'report_keys': ['month:2026-09'], 'notice_ids': [manual_id], 'note': ' 核对依据 '}
    for patch in (
        {'report_keys': []}, {'notice_ids': []}, {'notice_ids': [True]}, {'notice_ids': [manual_id, manual_id]},
        {'notice_ids': [foreign_id]}, {'notice_ids': [auto_id]}, {'report_keys': ['month:2026-10']},
        {'report_keys': ['month:2026-08']}, {'report_keys': ['month:2026-09', 'month:2026-09']}, {'note': '超' * 201},
    ):
        assert api.client.post(url + '/notice-matches', json={**payload, **patch}).status_code == 400

    def comparison():
        return api.client.get(url + '/reconciliation').json()['monthly']['甲']['notice']

    initial = comparison()
    reply = api.client.post(url + '/notice-matches', json=payload)
    assert reply.status_code == 200
    group_id = reply.json()['group_id']
    matched = comparison()
    group = next(g for g in matched['matched_groups'] if g['group_id'] == group_id)
    assert (group['match_type'], group['can_undo'], group['amount'], group['note']) == ('manual', True, '20.00', '核对依据')
    assert matched['unmatched_reports'] == matched['unmatched_notices'] == []
    assert api.client.post(url + '/notice-matches', json=payload).status_code == 400

    deletion = url + '/notice-matches/' + group_id
    assert api.client.delete(deletion, params={'warehouse': '乙'}).status_code == 400
    assert api.client.delete(deletion, params={'warehouse': '甲'}).json()['group_id'] == group_id
    assert comparison() == initial

    group_id = api.client.post(url + '/notice-matches', json=payload).json()['group_id']
    with api.factory.begin() as session:
        session.get(PaymentNotice, manual_id).stat_settle = 19
    stale = comparison()
    assert stale['stale_manual_matches'][0]['group_id'] == group_id
    assert stale['unmatched_reports'][0]['amount'] == '20.00'
    assert stale['unmatched_notices'][0]['stat_settle'] == '19.00'
    with api.factory.begin() as session:
        session.get(PaymentNotice, manual_id).excluded = True
    stale = comparison()
    assert stale['stale_manual_matches'][0]['group_id'] == group_id
    assert stale['unmatched_reports'][0]['amount'] == '20.00'
    assert stale['unmatched_notices'] == []
    assert api.client.delete(url + '/notice-matches/' + group_id, params={'warehouse': '甲'}).status_code == 200
    assert comparison()['stale_manual_matches'] == []


def seed_notice_offset(api, reports, notices):
    base = '/api/m06/workbench'
    assert api.client.post(base + '/settings', json={'shown_projects': ['甲'], 'revision': 0}).is_success
    with api.factory.begin() as session:
        owner = session.scalar(select(Project.id).where(Project.warehouse_name == '甲'))
        session.add_all(ProcMechManual(warehouse_name='甲', ym=month, mech_2=amount) for month, amount in reports)
        documents = [PaymentNotice(ph_id=f'offset-{index}', bill_no=f'offset-{index}', doc_date='2026-12-12',
                                   stat_settle=amount, ownership_id=owner, category='mechanical', excluded=False)
                     for index, amount in enumerate(notices)]
        session.add_all(documents)
        session.flush()
        return base, [f'month:{month}' for month, _ in reports], [doc.id for doc in documents]


def notice_offset(api, base, report_keys, notice_ids):
    return api.client.post(base + '/notice-matches', json={
        'warehouse': '甲', 'report_keys': report_keys, 'notice_ids': notice_ids,
    })


def notice_readback(api, base):
    state = api.client.get(base + '/reconciliation?as_of=2026-12').json()
    relation = next(r for r in state['relations'] if r['relation'] == 'notice' and r['warehouse'] == '甲')
    return relation, state['monthly']['甲']['notice'], state['reconciling_items']


@pytest.mark.parametrize(('reports', 'notices', 'left', 'right'), [
    ([20, 30], [10, 40], [], []),
    ([20, 30], [-10, 60], [], []),
    ([20, 30], [60], [], [('60.00', '10.00')]),
    ([60], [20, 30], [('60.00', '10.00')], []),
])
def test_notice_offsets_allocate_every_selected_cent_and_undo(api, reports, notices, left, right):
    base, keys, ids = seed_notice_offset(api, [(f'2026-0{i}', value) for i, value in enumerate(reports, 8)], notices)
    before = notice_readback(api, base)
    reply = notice_offset(api, base, keys, ids)
    assert reply.is_success
    relation, current, _ = notice_readback(api, base)
    group, = current['matched_groups']
    assert group['amount'] == '50.00'
    assert group['partial'] == bool(left or right)
    assert sum(Decimal(row['amount']) for row in group['report_items']) == 50
    assert sum(Decimal(row['stat_settle']) for row in group['notices']) == 50
    assert [(r['amount'], r['remaining_amount']) for r in current['unmatched_reports']] == left
    assert [(r['stat_settle'], r['remaining_amount']) for r in current['unmatched_notices']] == right
    assert relation == {**before[0], 'notice_tier': before[0]['notice_tier'] if left or right else 4}
    assert api.client.delete(base + '/notice-matches/' + group['group_id'], params={'warehouse': '甲'}).is_success
    assert notice_readback(api, base) == before


def test_notice_offsets_replay_in_order_keep_amounts_and_reject_ambiguous_partials(api):
    base, keys, ids = seed_notice_offset(api, [('2026-08', 100), ('2026-09', 20)], [40, 30, 20])
    for ambiguous in (notice_offset(api, base, keys, ids[:2]), notice_offset(api, base, keys[1:], ids[:2])):
        assert ambiguous.status_code == 400
        assert '较大的一边只能选一项' in ambiguous.json()['message']
    first = notice_offset(api, base, keys[:1], ids[:1]).json()['group_id']
    second = notice_offset(api, base, keys[:1], ids[1:]).json()['group_id']
    assert [(r['item_key'], r['remaining_amount']) for r in notice_readback(api, base)[1]['unmatched_reports']] == [
        (keys[1], '20.00'), (keys[0], '10.00')]
    assert api.client.delete(base + '/notice-matches/' + first, params={'warehouse': '甲'}).is_success
    current = notice_readback(api, base)[1]
    assert [(g['group_id'], g['amount']) for g in current['matched_groups']] == [(second, '50.00')]
    assert current['unmatched_reports'][-1]['remaining_amount'] == '50.00'
    with api.factory.begin() as session:
        session.get(PaymentNotice, ids[1]).stat_settle = 29
    current = notice_readback(api, base)[1]
    assert [(g['group_id'], g['partial']) for g in current['stale_manual_matches']] == [(second, True)]
    assert current['matched_groups'] == []
    assert current['unmatched_reports'][-1]['remaining_amount'] == '100.00'
    assert api.client.delete(base + '/notice-matches/' + second, params={'warehouse': '甲'}).is_success


@pytest.mark.parametrize(('side', 'partial'), [('report', False), ('report', True), ('notice', False), ('notice', True)])
def test_bound_notice_permanent_readback_edit_withdrawal_and_totals(api, side, partial):
    left = side == 'report'
    base, keys, ids = seed_notice_offset(api, [('2026-08', 100 if left else 40)] if left or partial else [],
                                       [40 if left else 100] if not left or partial else [])
    if partial:
        assert notice_offset(api, base, keys, ids).is_success
    target = {'kind': 'report', 'item_key': keys[0]} if left else {'kind': 'notice', 'id': ids[0]}
    origin, sign = ('2026-08', -1) if left else ('2026-12', 1)
    amount = 60 if partial else 100
    field = 'unmatched_reports' if left else 'unmatched_notices'
    save = base + '/reconciling-item-save'
    before = notice_readback(api, base)
    payload = {'revision': 0, 'warehouse': '甲', 'relation': 'notice', 'kind': 'permanent',
               'notice_target': target, 'note': '个人报销', 'quick': True}
    assert api.client.post(save, json={**payload, 'original_amount': str(-sign * amount)}).status_code == 400
    saved = api.client.post(save, json={**payload, 'original_amount': str(sign * amount)}).json()
    assert (saved['origin_month'], saved['notice_target']) == (origin, target)
    relation, comparison, ledger = notice_readback(api, base)
    assert comparison[field] == []
    assert ledger[0]['applied_amount'] == f'{sign * amount:.2f}'
    assert (relation['permanent_total'], relation['unexplained'], relation['overdue_amount'], relation['notice_tier']) == (
        f'{sign * amount:.2f}', '0.00', '0.00', 4)
    updated = api.client.post(save, json={'id': saved['id'], 'revision': saved['revision'],
                              'original_amount': str(sign * (amount - 5)), 'note': '核对后调整'}).json()
    relation, comparison, ledger = notice_readback(api, base)
    assert (updated['notice_target'], comparison[field][0]['remaining_amount'], ledger[0]['note']) == (
        target, '5.00', '核对后调整')
    assert relation['unexplained'] == f'{sign * 5:.2f}'
    assert (relation['overdue_amount'], relation['notice_tier']) == (('5.00', 1) if left else ('0.00', 2))
    assert api.client.post(save, json={'id': saved['id'], 'revision': updated['revision'],
                                      'original_amount': str(sign * (amount + 1))}).status_code == 400
    assert api.client.post(base + '/reconciling-item-delete', json={
        'id': saved['id'], 'revision': updated['revision']}).is_success
    assert notice_readback(api, base) == before


def test_bound_notice_permanent_caps_to_source_and_preserves_legacy_and_grace(api):
    base, keys, _ = seed_notice_offset(api, [('2026-10', 100), ('2026-11', 30)], [])
    save = base + '/reconciling-item-save'
    payload = {'revision': 0, 'warehouse': '甲', 'relation': 'notice', 'kind': 'permanent', 'note': '历史处理'}
    assert api.client.post(save, json={**payload, 'original_amount': '-5'}).is_success
    bound = api.client.post(save, json={**payload, 'original_amount': '-30',
                                      'notice_target': {'kind': 'report', 'item_key': keys[1]}}).json()
    relation, _, _ = notice_readback(api, base)
    assert (relation['unexplained'], relation['overdue_amount']) == ('-95.00', '95.00')
    for source, expected in [(10, '-10.00'), (None, '0.00')]:
        with api.factory.begin() as session:
            session.scalar(select(ProcMechManual).where(ProcMechManual.warehouse_name == '甲',
                           ProcMechManual.ym == '2026-11')).mech_2 = source
        relation, comparison, ledger = notice_readback(api, base)
        item = next(i for i in ledger if i['id'] == bound['id'])
        assert (item['original_amount'], item['applied_amount']) == ('-30.00', expected)
        assert relation['unexplained'] == '-95.00'
        assert [row['item_key'] for row in comparison['unmatched_reports']] == keys[:1]


def test_excluding_one_notice_undoes_the_entire_group_only_after_confirmation(api, monkeypatch):
    base, keys, ids = seed_notice_offset(api, [('2026-08', 100)], [60, 40])
    assert notice_offset(api, base, keys, ids).is_success
    before = notice_readback(api, base)
    path = '/api/m03/actions/exclude'
    payload = {'ids': ids[:1]}
    assert api.client.post(path, json=payload).json()['detail'] == {'matches': 1, 'permanent': 0}
    assert notice_readback(api, base) == before
    payload['confirm_mechanical_cleanup'] = True

    def fail_write(*args, **kwargs):
        raise RuntimeError('模拟通知书保存失败')

    with monkeypatch.context() as patch:
        patch.setattr(notice_api.repo, 'set_excluded', fail_write)
        with pytest.raises(RuntimeError, match='模拟通知书保存失败'):
            api.client.post(path, json=payload)
    assert notice_readback(api, base) == before
    assert api.client.post(path, json=payload).json()['ok']
    _, current, _ = notice_readback(api, base)
    assert current['matched_groups'] == current['stale_manual_matches'] == []
    assert [row['id'] for row in current['unmatched_notices']] == ids[1:]
    assert current['unmatched_reports'][0]['remaining_amount'] == '100.00'


@pytest.mark.parametrize('action', ['exclude', 'category', 'manual-save', 'backdate', 'manual-delete'])
def test_detaching_notice_confirms_and_withdraws_only_its_links(api, action):
    base, keys, ids = seed_notice_offset(api, [('2026-08', 40)], [100, 25])
    with api.factory.begin() as session:
        doc = session.get(PaymentNotice, ids[0])
        doc.is_manual = True
        other = session.scalar(select(Project.id).where(Project.warehouse_name == '乙'))
        owner = doc.ownership_id
    assert notice_offset(api, base, keys, ids[:1]).is_success
    for notice_id, amount in zip(ids, ['60', '25'], strict=True):
        assert api.client.post(base + '/reconciling-item-save', json={
            'revision': 0, 'warehouse': '甲', 'relation': 'notice', 'kind': 'permanent',
            'notice_target': {'kind': 'notice', 'id': notice_id}, 'note': '个人报销',
            'original_amount': amount, 'quick': True,
        }).is_success
    before = notice_readback(api, base)
    path = '/api/m03/actions/' + action
    payload = {'ids': ids[:1], 'category': 'material'}
    if action == 'manual-save':
        payload = {'row_id': str(ids[0]), 'doc_date': '2026-12-12', 'category': 'mechanical',
                   'ownership_id': str(other), 'stat_settle': '100', 'amount_approved': '100', 'stat_paid': '0'}
    elif action == 'backdate':
        path = '/api/m03/actions/manual-save'
        payload = {'row_id': str(ids[0]), 'doc_date': '2025-11-30', 'category': 'mechanical',
                   'ownership_id': str(owner), 'stat_settle': '100', 'amount_approved': '100', 'stat_paid': '0'}
    elif action == 'manual-delete':
        payload = {'notice_id': ids[0]}
        impact = api.client.post(path + '-impact', json=payload).json()
        assert any('机械费' in effect and '1 组' in effect and '1 项' in effect for effect in impact['effects'])
    prompt = api.client.post(path, json=payload).json()
    assert not prompt['ok']
    assert prompt['code'] == 'confirm_mechanical_cleanup'
    assert prompt['detail'] == {'matches': 1, 'permanent': 1}
    assert notice_readback(api, base) == before
    result = api.client.post(path, json={**payload, 'confirm_mechanical_cleanup': True}).json()
    assert result['ok']
    assert '已同步撤销' in result['message']
    with api.factory.begin() as session:
        doc = session.get(PaymentNotice, ids[0])
        if action == 'manual-delete':
            assert doc is None
        else:
            assert doc.excluded == (action == 'exclude')
            assert doc.category == ('material' if action == 'category' else 'mechanical')
            assert doc.ownership_id == (other if action == 'manual-save' else owner)
            if action == 'backdate':
                assert doc.doc_date == '2025-11-30'
    _, current, ledger = notice_readback(api, base)
    assert current['stale_manual_matches'] == current['matched_groups'] == []
    assert current['unmatched_reports'][0]['remaining_amount'] == '40.00'
    assert [item['notice_target'] for item in ledger] == [{'kind': 'notice', 'id': ids[1]}]


def test_legacy_manual_notice_group_is_read_and_undoable(api):
    base, keys, ids = seed_notice_offset(api, [('2026-08', 40)], [40])
    with api.factory.begin() as session:
        owner = session.scalar(select(Project.id).where(Project.warehouse_name == '甲'))
        group = MechanicalNoticeMatch(project_id=owner, selection=keys, notice_ids=ids, note='旧对平')
        session.add(group)
        session.flush()
        group_id = str(group.id)
    persisted, = notice_readback(api, base)[1]['matched_groups']
    assert (persisted['group_id'], persisted['amount'], persisted['partial']) == (group_id, '40.00', False)
    assert api.client.delete(base + '/notice-matches/' + group_id, params={'warehouse': '甲'}).is_success
    assert notice_readback(api, base)[1]['unmatched_reports'][0]['remaining_amount'] == '40.00'


def test_bound_notice_overdue_uses_only_notices_available_to_offset(api):
    base, _, ids = seed_notice_offset(api, [('2026-08', 100)], [80])
    assert notice_readback(api, base)[0]['overdue_amount'] == '20.00'
    saved = api.client.post(base + '/reconciling-item-save', json={
        'revision': 0, 'warehouse': '甲', 'relation': 'notice', 'kind': 'permanent', 'note': '该笔另行核实',
        'notice_target': {'kind': 'notice', 'id': ids[0]}, 'original_amount': '80.00',
    })
    assert saved.is_success
    relation, _, _ = notice_readback(api, base)
    assert (relation['permanent_total'], relation['unexplained'], relation['overdue_amount'], relation['notice_tier']) == (
        '80.00', '-100.00', '100.00', 1)
