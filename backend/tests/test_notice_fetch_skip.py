"""通知书抓取逐行忽略，使用隔离 PostgreSQL 保存点和 i8 取数替身。"""
from contextlib import closing
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.db
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core import db
from app.mod01_projects.models import Project
from app.mod02_i8.models import RunRecord
from app.mod03_notice import notice_executors as ex, repository, router
from app.mod03_notice.models import PaymentNotice


@pytest.fixture
def case(monkeypatch, rollback_db):
    state = SimpleNamespace(rows=[], error=None, client_closed=False)

    class Client:
        def __init__(self, **kwargs): pass
        def close(self): state.client_closed = True

    class Fetcher:
        def __init__(self, client): pass
        def fetch_month(self, month):
            if state.error:
                raise state.error
            return state.rows

    state.open_client = Client
    monkeypatch.setattr(ex, 'NoticeFetcher', Fetcher)
    with db.session_scope() as s:
        last_notice = s.scalar(select(func.max(PaymentNotice.id))) or 0
        last_run = s.scalar(select(func.max(RunRecord.id))) or 0
        state.notices = select(PaymentNotice).where(PaymentNotice.id > last_notice).order_by(PaymentNotice.id)
        state.runs = select(RunRecord).where(RunRecord.id > last_run)
        normal = Project(name_full='正常项目', warehouse_name='正常仓库')
        shell = Project(project_type='shell', name_full='测试小微壳')
        s.add_all([normal, shell])
        s.flush()
        state.project_id, state.shell_id = normal.id, shell.id
        s.add(Project(project_type='small', name_full='测试小微壳', warehouse_name='甲仓库',
                      parent_shell_id=shell.id, match_keywords=['甲']))
    app = FastAPI()
    app.include_router(router.router)
    from app.mod03_notice.notice_api_router import api_router
    app.include_router(api_router)
    from app.mod02_i8.router import router as i8_router
    app.include_router(i8_router)
    with TestClient(app) as client:
        state.client = client
        yield state


def row(identity, *, bad=False, **changes):
    return dict(ph_id=identity, bill_no=identity, project_name='测试小微壳' if bad else '正常项目',
                fields={'BillName': '未知项目材料款' if bad else '正常材料款'},
                doc_date='2026-10-01', amount_approved=100, **changes)


def fetch(case, month='2026-10'):
    with closing(case.open_client()) as client:
        return ex.run_notice_fetch(month, client).model_dump(mode='json')



def test_valid_rows_commit_and_ignored_rows_report_reasons(case):
    case.rows = [row('GOOD'), row('BAD', bad=True), row('EXCLUDED', bad=True, biz_type='付劳务公司款')]
    result = fetch(case)
    assert (result['fetched'], result['upserted']) == (3, 2)
    assert len(result['ignored']) == 1
    item = result['ignored'][0]
    assert (item['bill_no'], item['project_name'], item['doc_name']) == ('BAD', '测试小微壳', '未知项目材料款')
    assert '未命中' in item['reason']
    with db.session_scope() as s:
        notices = list(s.scalars(case.notices))
        assert [(n.ph_id, n.excluded) for n in notices] == [('GOOD', False), ('EXCLUDED', True)]
        assert notices[0].ownership_id == case.project_id and notices[1].ownership_id is None
        run = s.scalars(case.runs).one()
        assert (run.status, run.success_count, run.fail_count, run.total_count) == ('partial', 2, 1, 3)
        assert run.detail['unresolved'][0]['bill_no'] == 'BAD'
        assert repository.latest_unresolved(s)[0]['bill_no'] == 'BAD'
    receipt = result['receipt']
    historical = case.client.get(f"/api/m02/fetch/records/{receipt['id']}/receipt")
    assert historical.json()['receipt'] == receipt
    assert receipt['summary'] == {
        'total': 3, 'created': 2, 'updated': 0, 'excluded': 1, 'written': 2, 'unsettled': 1, 'missing_in_i8': 0,
    }
    assert [row['bill_no'] for row in receipt['items']] == ['BAD']


def test_old_report_receipt_keeps_missing_write_stats_unknown(case):
    from app.mod02_i8.repository import save_run_record
    with db.session_scope() as s:
        run = save_run_record(s, run_type='fetch', target='setl 2026-09（1 个项目）',
                              status='success', success_count=9, detail={'promote_pending': []})
        run_id = run.id
    response = case.client.get(f'/api/m02/fetch/records/{run_id}/receipt')
    assert response.status_code == 200
    receipt = response.json()['receipt']
    assert receipt['source'] == 'settlement'
    assert receipt['summary'] == {'total': 9, 'inserted': None, 'updated': None, 'deleted': None, 'kept_manual': None}


@pytest.mark.parametrize('kind', ['not_archived', 'needs_choice'])
def test_other_ownership_failures_only_skip_the_affected_row(case, monkeypatch, kind):
    bad = row('BAD', bad=True)
    if kind == 'not_archived':
        from app.mod01_projects import sync_service
        monkeypatch.setattr(sync_service, 'sync_and_archive', lambda *a, **kw: {'degraded': True})
        bad['project_name'] = '填错的未建档项目'
    else:
        with db.session_scope() as s:
            s.add(Project(project_type='small', name_full='测试小微壳', warehouse_name='另一甲仓',
                          parent_shell_id=case.shell_id, match_keywords=['甲']))
        bad['fields'] = {'BillName': '甲项目材料款'}
    case.rows = [row('GOOD'), bad]
    result = fetch(case)
    assert result['upserted'] == 1
    assert len(result['ignored']) == 1 and result['ignored'][0]['kind'] == kind
    assert result['ignored'][0]['reason']


@pytest.mark.parametrize('replacement', [False, True])
def test_next_fetch_rechecks_corrected_or_replaced_source_without_duplicates(case, replacement):
    case.rows = [row('GOOD'), row('BAD', bad=True)]
    fetch(case)
    assert len(fetch(case)['ignored']) == 1
    corrected = row('NEW' if replacement else 'BAD')
    corrected.update(doc_date='2026-10-15', amount_approved=250,
                     fields={'BillName': '更正后的材料款'}, payee='更正收款单位')
    case.rows = [row('GOOD'), corrected]
    assert fetch(case)['ignored'] == []
    assert fetch(case)['upserted'] == 0
    with db.session_scope() as s:
        notices = list(s.scalars(case.notices))
        assert [n.ph_id for n in notices] == ['GOOD', 'NEW' if replacement else 'BAD']
        assert (notices[1].ownership_id, notices[1].amount_approved, notices[1].payee) == (case.project_id, 250, '更正收款单位')
        assert repository.latest_unresolved(s) == []


@pytest.mark.parametrize('bad_rows', [True, False])
def test_all_ignored_then_source_deleted_or_empty_month(case, bad_rows):
    case.rows = [row('BAD', bad=True)] if bad_rows else []
    result = fetch(case)
    assert result['upserted'] == 0 and len(result['ignored']) == int(bad_rows)
    case.rows = []
    assert fetch(case)['ignored'] == []
    with db.session_scope() as s:
        assert list(s.scalars(case.notices)) == []
        latest = s.scalar(case.runs.order_by(RunRecord.id.desc()).limit(1))
        assert latest.status == "success" and latest.detail["notice_fetch"] is True
        assert repository.latest_unresolved(s) == []


def test_write_error_rolls_back_valid_rows_instead_of_ignoring(case, monkeypatch):
    case.rows = [row('GOOD'), row('BAD', bad=True), row('WRITE-ERROR')]
    apply = ex.apply_fetched_row

    def fail_on_second(session, source, **kwargs):
        if source['ph_id'] == 'WRITE-ERROR':
            raise RuntimeError('isolated write failure')
        return apply(session, source, **kwargs)

    monkeypatch.setattr(ex, 'apply_fetched_row', fail_on_second)
    with pytest.raises(RuntimeError, match='isolated write failure'):
        fetch(case)
    with db.session_scope() as s:
        assert list(s.scalars(case.notices)) == []
        assert list(s.scalars(case.runs)) == []


def test_fetch_error_is_not_turned_into_ignored_rows(case):
    case.error = RuntimeError('isolated fetch failure')
    with pytest.raises(RuntimeError, match='isolated fetch failure'):
        fetch(case)
    assert case.client_closed
    with db.session_scope() as s:
        run = s.scalars(case.runs).one()
        assert run.status == 'failed' and run.detail['notice_fetch'] is True
        assert repository.latest_unresolved(s) == []


def test_archive_loaders_reuse_the_notice_client_and_new_project_is_adopted(case, monkeypatch):
    from app.mod01_projects import sync_service
    from app.mod02_i8 import router as i8

    client_ids = []
    open_client = case.open_client

    def open_notice_client(**kwargs):
        client = open_client(**kwargs)
        client_ids.append(client)
        return client

    used = []

    def read(_allow_kick, client):
        used.append(client)

    def archive(session, *, load_common, load_warehouses):
        load_common()
        load_warehouses()
        session.add(Project(name_full='新项目', warehouse_name='新仓库'))
        return {'degraded': False}

    monkeypatch.setattr(case, 'open_client', open_notice_client)
    monkeypatch.setattr(i8, 'get_common_project_rows', lambda: read)
    monkeypatch.setattr(i8, 'get_warehouse_rows', lambda: read)
    monkeypatch.setattr(sync_service, 'sync_and_archive', archive)
    case.rows = [{**row('NEW-PROJECT'), 'project_name': '新项目'}]
    result = fetch(case)
    assert len(client_ids) == 1 and used == client_ids * 2
    assert result['upserted'] == 1 and result['ignored'] == []
    with db.session_scope() as s:
        stored = s.scalar(select(PaymentNotice).where(PaymentNotice.ph_id == 'NEW-PROJECT'))
        assert stored is not None and stored.ownership_id is not None
        project = s.get(Project, stored.ownership_id)
        assert project is not None and project.warehouse_name == '新仓库'


def test_missing_notice_scope_receipts_and_cross_month_reappearance(case):
    case.rows = [row('MOVE'), row('UNSETTLED'), row('EXCLUDED', biz_type='付劳务公司款'),
                 row('MANUAL'), row('OUTSIDE')]
    fetch(case)
    with db.session_scope() as s:
        notices = {n.ph_id: n for n in s.scalars(case.notices)}
        notices['MANUAL'].is_manual = True
        notices['OUTSIDE'].doc_date = '2026-09-30'
        assert notices['EXCLUDED'].excluded
        moved_id = notices['MOVE'].id

    case.rows = []
    assert fetch(case)['missing_in_i8'] == 0
    case.error = RuntimeError('fetch failed')
    with pytest.raises(RuntimeError, match='fetch failed'):
        fetch(case)
    with db.session_scope() as s:
        assert not any(n.missing_in_i8 for n in s.scalars(case.notices))

    case.error = None
    case.rows = [row('UNSETTLED', bad=True), row('CURRENT')]
    result = fetch(case)
    assert [item['bill_no'] for item in result['ignored']] == ['UNSETTLED']
    assert result['missing_in_i8'] == 1
    assert [item['notice_id'] for item in result['missing_in_i8_items']] == [moved_id]
    receipt = result['receipt']
    assert receipt['summary']['missing_in_i8'] == 1
    assert receipt['missing_in_i8_items'] == result['missing_in_i8_items']

    def flags():
        items = case.client.get('/api/m03/notice-list', params={'period': ''}).json()['items']
        return {item['notice_id']: item['missing_in_i8'] for item in items}

    assert flags()[moved_id] is True
    with db.session_scope() as s:
        assert {n.ph_id for n in s.scalars(case.notices) if n.missing_in_i8} == {'MOVE'}
    case.rows = [{**row('MOVE'), 'doc_date': '2026-11-01', 'bill_no': 'RENUMBERED'}]
    assert fetch(case, '2026-11')['missing_in_i8'] == 0
    assert flags()[moved_id] is False
    with db.session_scope() as s:
        restored = s.get(PaymentNotice, moved_id)
        assert restored is not None and restored.doc_date == '2026-11-01'
    historical = case.client.get(f"/api/m02/fetch/records/{receipt['id']}/receipt")
    assert historical.json()['receipt'] == receipt
