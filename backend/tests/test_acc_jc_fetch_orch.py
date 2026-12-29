"""`MOD-11` 抓取**编排**（`M5-6`）的实现层自检 —— 离线 · 不连 i8（取数件全部注入）。

守的是三条**顺序/边界**事实（它们错了都不会报错，只会**静默出错**）：
1. ⭐ **先同步常用项目 ⇒ 再匹配** —— 用户 2026-09-19 明确「集采抓取也要纳入全自动建档的一环」；
   反过来的后果 = 把**该纳管的项目误判成"不需要"**（静默漏掉，最坏的一类错）；
2. **匹配不上 ⇒ 不落库**（= i8 常用列表里也没有 = 不需要 · 用户口径）；
3. **同步失败不拖垮抓取**（照 `mod08` / `recovery` 的安全绳：降级并进回执，合同照常落）。

⚠️ 库级断言**一律非破坏**：末尾 `s.rollback()`（⛔ 一行不留）。
⚠️ 本文件用 `@acc()` 显式声明**不绑判据点**：`M5-6` 剩下的判据点（`001-01` 触发方式 · `001-02` 按月弹窗）
   都还在**待修订**（用户已定"只人工点击"、接口无月份参数）⇒ 现在绑会把口径钉错。
"""

from __future__ import annotations

import pytest
pytestmark = pytest.mark.db

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

from app.core.db import session_scope
from app.mod01_projects import repository as pj_repo
from app.mod01_projects.models import TYPE_NORMAL
from app.mod01_projects.sync_service import sync_and_archive
from app.mod11_jc import fetch_service as FS
from app.mod11_jc import repository as R


def _run_fetch(session, **kwargs):
    kwargs.setdefault('client_factory', lambda: SimpleNamespace(close=lambda: None))
    kwargs.setdefault('loaders', (list, list))
    with patch.object(FS, 'session_scope', lambda: nullcontext(session)):
        return FS.run_fetch(**kwargs)


def test_rule_receipt_preserves_matched_conditions_and_existing_contract():
    from app.mod02_i8 import service as records
    from app.mod02_i8.repository import save_run_record
    from app.mod11_jc import api as jc_api

    with session_scope() as s:
        try:
            project = pj_repo.create_project(s, project_type=TYPE_NORMAL, name_full="回执测试项目",
                                             warehouse_name="__receipt_test__", phid="")
            old = R.insert_contract(s, project_id=project.id, material_name="原材料", tag="不纳入")
            old.contract_no = "RECEIPT-1"
            s.flush()
            rule = R.add_ignored(s, kind="keyword", name_full="回执测试项目",
                                 bill_name_keyword="测试合同", reason="原业务理由")
            data = [
                {"contract_no": "RECEIPT-1", "project_name": "回执测试项目", "bill_name": "测试合同A",
                 "material_name": "新材料", "party_name": "被剔除的甲方"},
                {"contract_no": "RECEIPT-2", "project_name": "未建档回执项目", "bill_name": "待归属合同"},
            ]
            result = _run_fetch(s, confirmed=True, fetch=lambda client: data, sync=lambda *a, **kw: {})
            assert result["ignored"] == result["unmatched"] == 1
            current = R.contract_of(s, old.id)
            assert current is not None
            assert current.material_name == "原材料" and current.tag == "不纳入"
            assert "被剔除的甲方" not in R.party_kind_map(s)
            R.delete_ignored(s, ignore_id=rule["id"])

            for index in range(51):
                save_run_record(s, run_type="fetch", target=f"其他来源 {index}", status="success",
                                success_count=0, fail_count=0, total_count=0, error_message="", detail={},
                                started_at=None)
            run = records.marked_fetch(s, R.JC_FETCH_MARK, run_id=result["run_record_id"])
            assert run.id == result["run_record_id"]
            assert R.fetch_receipt(run) == result["receipt"]
            assert result["receipt"]["summary"]["source_count"] == 2
            assert result["receipt"]["summary"]["inserted"] == result["receipt"]["summary"]["changed"] == 0
            assert run.detail["jc_ignored"][0]["matches"][0]["reason"] == "原业务理由"
            assert run.detail["jc_unsettled"][0]["doc_name"] == "待归属合同"
            assert run.detail["jc_ignored_count"] == run.detail["jc_unsettled_count"] == 1
            assert records.marked_fetch(s, R.JC_FETCH_MARK, run_id=run.id).id == run.id
            assert records.marked_fetch(s, R.JC_FETCH_MARK, run_id=run.id + 1) is None
            with patch.object(jc_api, "session_scope", lambda: nullcontext(s)):
                assert jc_api.api_unsettled()["total"] == 0
                assert [item["contract_no"] for item in jc_api.api_unsettled(run_id=run.id)["items"]] == ["RECEIPT-2"]
                R.add_ignored(s, kind="keyword", name_full="未建档回执项目", bill_name_keyword="待归属")
                assert jc_api.api_unsettled(run_id=run.id) == {"items": [], "total": 0}
                assert R.fetch_receipt(run) == result["receipt"]
        finally:
            s.rollback()


def test_sync_database_failure_keeps_prior_facts_and_discards_partial_sync(rollback_db):
    from types import SimpleNamespace
    from sqlalchemy import text, select
    from app.mod01_projects.models import Project

    with session_scope() as s:
        pj_repo.create_project(s, project_type=TYPE_NORMAL, name_full=FULL_NEW,
                               warehouse_name=WH_NEW, phid='9')
        s.flush()

        def partial_then_failed(session, **kwargs):
            pj_repo.create_project(session, project_type=TYPE_NORMAL, name_full='局部同步临时项目',
                                   warehouse_name='__450_partial__', phid='10')
            session.flush()
            session.execute(text('SELECT 1/0'))

        out = _run_fetch(s, confirmed=True, fetch=lambda _c: _fetch_rows(), sync=partial_then_failed,
                           client_factory=lambda: SimpleNamespace(close=lambda: None), loaders=(list, list))
        assert out['sync']['degraded'] is True
        assert out['matched'] == 1, '局部同步失败不能回滚此前已存在的项目事实'
        assert s.scalar(select(Project).where(Project.warehouse_name == WH_NEW)) is not None
        assert s.scalar(select(Project).where(Project.warehouse_name == '__450_partial__')) is None
        assert R.one_by_no(s, '__自检_F_1__') is not None

WH_NEW = "__自检仓_抓取新项目__"
FULL_NEW = f"{WH_NEW}项目(TBLX9999000001)"


def _fetch_rows() -> list[dict]:
    """两条取数结果：一条的项目名**归一化后**与"档案里的新项目"相等，一条谁都不认。"""
    return [
        {"contract_no": "__自检_F_1__", "project_name": FULL_NEW, "sign_date": "2026-09-15",
         "material_name": "主材钢材", "supplier_name": "业祥", "contract_amt": "100",
         "remark": ""},
        {"contract_no": "__自检_F_2__", "project_name": "档案里没有的项目", "sign_date": "2026-09-15",
         "material_name": "管件", "supplier_name": "尚坤", "contract_amt": "200", "remark": ""},
    ]


def _sync_new_project(s, *, load_common=None, load_warehouses=None) -> dict:
    """注入的"同步"：把**新项目**推进档案（模拟"用户在 i8 里把它加进常用列表"）。"""
    return sync_and_archive(
        s,
        load_common=lambda: [{"name_full": FULL_NEW, "phid": "9", "code": "TBLX9999000001", "ab": ""}],
        load_warehouses=lambda: [{"warehouse_name": WH_NEW, "owner_full_name": FULL_NEW}],
    )


def _sync_fail(s, *, load_common=None, load_warehouses=None) -> dict:
    raise RuntimeError("模拟：i8 名单取不到")


def test_先同步常用项目再匹配_否则会把该纳管的判成不需要():
    """⭐ 顺序断言：**同步之后**那条原本"档案里没有"的项目才能匹配上。

    ⚠️ 这条要能红：把 `run_fetch` 里"先同步"那一步删掉 / 挪到匹配之后 ⇒ `matched` 会变成 0。
    """
    with session_scope() as s:
        # 先造一条**已被别的流程用过**的普通项目（⛔ 与本用例要匹配的那个无关）
        pj_repo.create_project(s, project_type=TYPE_NORMAL, name_full="__自检_别的项目__",
                               warehouse_name="__自检仓_别的__", phid="")
        s.flush()
        assert R.one_by_no(s, "__自检_F_1__") is None, "前置：库里本没有这张合同"

        out = _run_fetch(s, confirmed=True, fetch=lambda c: _fetch_rows(), sync=_sync_new_project)

        assert out["ok"] is True and out["degraded"] is False
        assert out["fetched"] == 2
        assert out["matched"] == 1, "⭐ 同步把新项目建了档 ⇒ 它那条必须匹配上（顺序对了才有这个数）"
        assert out["unmatched"] == 1, "档案里没有的那条 ⇒ 匹配不上"
        assert [p["name"] for p in out["unmatched_projects"]] == ["档案里没有的项目"], \
            "回执要**报出**匹配不上的项目名（禁静默）"

        # ② 匹配上的落了库、匹配的**没落**
        matched = R.one_by_no(s, "__自检_F_1__")
        assert matched is not None, "匹配上 ⇒ 必须落库"
        assert R.one_by_no(s, "__自检_F_2__") is None, "匹配不上 ⇒ **不落库**（= 不需要）"
        assert matched.tag == "纳入台账", "抓取落的默认「纳入台账」（`TAIL-97`）"
        s.rollback()


def test_同步失败不拖垮抓取_降级进回执且仍按现有档案匹配():
    """⭐ 安全绳断言：同步那一步炸了 ⇒ **抓取照常完成**（数据与档案是两件事）+ 回执里说清。

    ⚠️ 这条要能红：把 `run_fetch` 里那个 `try/except` 去掉 ⇒ 整个抓取会抛出去。
    """
    with session_scope() as s:
        out = _run_fetch(s, confirmed=True, fetch=lambda c: _fetch_rows(), sync=_sync_fail)
        assert out["ok"] is True, "同步失败 ⛔ 不许把抓取一起打掉"
        assert isinstance(out.get("sync"), dict) and out["sync"].get("degraded") is True, \
            "降级必须**显式**进回执（禁静默）"
        assert "同步失败" in str(out["sync"].get("message")), "回执里要有那句说明"
        assert out["matched"] == 0 and out["unmatched"] == 2, "按**现有**档案匹配 ⇒ 两条都不认"
        assert "⚠️" in out["message"], "降级那句要出现在给人看的那行 message 里"
        s.rollback()


def test_未二次确认不写执行记录也不动数据():
    """用法错误（没二次确认）⇒ 抛 `MustReportError`，⛔ 不写执行记录、不碰档案。"""
    from app.core.errors import MustReportError

    with session_scope() as s:
        before = R.count_contracts(s)
        try:
            _run_fetch(s, confirmed=False, fetch=lambda c: _fetch_rows())
        except MustReportError as exc:
            assert FS.KICK_WARNING in str(exc), "报错里要带上「会顶号」的提醒"
        else:
            raise AssertionError("没二次确认必须抛 MustReportError")
        assert R.count_contracts(s) == before, "一行都不许动"
        s.rollback()


def test_未审批合同实际写入且审批后重抓只刷新(monkeypatch, rollback_db):
    """走真实取数映射、编排和数据库写入，防止只在映射层放行。"""
    from decimal import Decimal
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.mod02_i8 import contract_source
    from app.mod02_i8 import service as history
    from app.mod11_jc import api as jc_api
    from app.mod11_jc.models import TAG_OUT
    from app.mod14_config import jc_ignore_api

    monkeypatch.setattr(contract_source, 'configured_url', lambda: 'http://i8.test/contracts')
    monkeypatch.setattr(contract_source, 'configured_detail_url', lambda: 'http://i8.test/detail')
    records = [
        {'PhId': f'approval-{status}', 'BillNo': f'__approval_{status}__',
         'BillDt': '2026-11-06', 'BillName': '审批范围测试合同',
         'PhidPc_EXName': FULL_NEW, 'PhidSupplyEnt_EXName': '测试供应商',
         'AppStatus': status, 'CntSumVat': '100.00'}
        for status in (0, 1)
    ]

    def post_json(url, **kwargs):
        if url.endswith('/contracts'):
            return {'Record': [*records, {'BillName': '缺少合同编号'}]}
        return {'Data': {'Grid': {'results': [{'ItemName': '测试材料'}]}}}

    client = SimpleNamespace(post_json=post_json, close=lambda: None)
    monkeypatch.setattr(jc_api, 'unified_i8_session', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(FS, 'open_i8_client', lambda **kwargs: client)
    monkeypatch.setattr(FS, 'default_loaders', lambda client: (list, list))
    monkeypatch.setattr(FS, 'sync_and_archive', lambda *args, **kwargs: {})
    app = FastAPI()
    app.include_router(jc_api.router)
    app.include_router(jc_ignore_api.router)
    http = TestClient(app)

    def post_fetch():
        reply = http.post('/api/m11/fetch', json={'confirm': True})
        assert reply.status_code == 200, reply.text
        return reply.json()

    def history_receipt(run_id):
        reply = http.get('/api/m14/jc-ignore/receipt', params={'run_id': run_id})
        assert reply.status_code == 200, reply.text
        return reply.json()['receipt']

    with session_scope() as s:
        project = pj_repo.create_project(s, project_type=TYPE_NORMAL, name_full=FULL_NEW,
                                         warehouse_name=WH_NEW, phid='approval')
        project_id = project.id
    out = post_fetch()
    assert out['ok'] is True
    assert (out['fetched'], out['matched'], out['stats']['inserted']) == (2, 2, 2)
    assert out['receipt']['summary']['source_count'] == 3
    assert out['receipt']['summary']['identified_count'] == 2
    assert out['receipt']['matched_items_total'] == 2
    assert out['receipt']['matched_items'][0] == {
        'contract_no': '__approval_0__', 'project_name': FULL_NEW, 'bill_name': '审批范围测试合同',
        'material_name': '测试材料', 'supplier_name': '测试供应商', 'contract_date': '2026-11-06',
        'i8_amount': '100.00', 'approval_status': '未审批', 'status': 'inserted',
    }
    assert history_receipt(out['run_record_id']) == out['receipt']

    with session_scope() as s:
        pending = R.one_by_no(s, '__approval_0__')
        approved = R.one_by_no(s, '__approval_1__')
        assert pending is not None and approved is not None
        assert (pending.approve_status, approved.approve_status) == ('未审批', '已审批')
        assert pending.project_id == approved.project_id == project_id
        assert pending.contract_amt == approved.contract_amt == Decimal('100.00')
        assert pending.material_name == '测试材料'
        pending_id = pending.id
        pending.tag, pending.remark = TAG_OUT, '保留人工备注'
        old_run = history.save_run_record(
            s, run_type='fetch', target='jc_contract 全量', status='success',
            success_count=7, detail=R.fetch_detail(), started_at=None,
        )
        old_run_id = old_run.id

    assert http.get('/api/m14/jc-ignore/receipt').status_code == 422
    old_receipt = history_receipt(old_run_id)
    assert old_receipt['matched'] == 7
    assert old_receipt['matched_items'] is old_receipt['matched_items_total'] is None

    records[0].update(AppStatus=1, CntSumVat='125.00')
    records.append({**records[1], 'BillNo': '__approval_new__', 'BillDt': '2026-11-09',
                    'CntSumVat': '9999999999999999.99'})
    again = post_fetch()
    assert (again['stats']['inserted'], again['stats']['refreshed']) == (1, 2)
    assert again['since'] == '2026-11-03'
    assert again['receipt']['summary']['changed'] == 1
    assert again['receipt']['summary']['unchanged'] == 1
    assert again['receipt']['matched_items_total'] == 3
    assert [(item['contract_no'], item['status'], item['i8_amount']) for item in again['receipt']['matched_items']] == [
        ('__approval_new__', 'inserted', '9999999999999999.99'),
        ('__approval_0__', 'updated', '125.00'),
        ('__approval_1__', 'unchanged', '100.00'),
    ]
    assert history_receipt(again['run_record_id']) == again['receipt']
    ledger = http.get('/api/m11/list')
    assert ledger.status_code == 200
    assert ledger.json()['fetch_default_since'] == '2026-11-06'
    with session_scope() as s:
        same = R.one_by_no(s, '__approval_0__')
        assert same is not None
        assert same.id == pending_id
        assert same.approve_status == '已审批'
        assert same.contract_amt == Decimal('125.00')
        assert (same.tag, same.remark) == (TAG_OUT, '保留人工备注')

    monkeypatch.setattr(FS, 'RECEIPT_ITEM_LIMIT', 2)
    records[0].update(CntSumVat='130.00')
    records.append({**records[1], 'BillNo': '__approval_latest__', 'CntSumVat': ''})
    capped = post_fetch()['receipt']
    assert capped['matched_items_total'] == 4
    assert [(item['contract_no'], item['status'], item['i8_amount']) for item in capped['matched_items']] == [
        ('__approval_latest__', 'inserted', None),
        ('__approval_0__', 'updated', '130.00'),
    ]
    assert history_receipt(capped['id']) == capped


def test_missing_contract_scope_history_and_preserved_subtables(rollback_db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.mod02_i8 import contract_source
    from app.mod11_jc import api
    from app.mod14_config import jc_ignore_api

    app = FastAPI()
    app.include_router(api.router)
    app.include_router(jc_ignore_api.router)
    http = TestClient(app)
    since = '2026-09-15'
    with session_scope() as s:
        project = pj_repo.create_project(s, project_type=TYPE_NORMAL, name_full=FULL_NEW,
                                         warehouse_name=WH_NEW, phid='9')
        for no in ('MOVE', 'LOCK', 'OLD', '', 'IGNORED', 'UNMATCHED', 'CURRENT'):
            contract = R.insert_contract(s, project_id=project.id, contract_date='2026-09-14' if no == 'OLD' else since)
            contract.contract_no = no
            contract.contract_date_locked = no == 'LOCK'
        R.add_ignored(s, kind='keyword', name_full=FULL_NEW, bill_name_keyword='剔除合同')
        s.flush()
        moved = R.one_by_no(s, 'MOVE')
        assert moved is not None
        moved_id = moved.id
        R.insert_invoice(s, contract_id=moved_id, kind='supplier', invoice_date=since, amount=80)
        R.insert_payment(s, contract_id=moved_id, pay_date=since, amount=60)
        invoices, payments = R.invoices_of(s, moved_id), R.payments_of(s, moved_id)

    def ledger():
        rows = http.get('/api/m11/list').json()['rows']
        return {r['contract_no']: r['missing_in_i8'] for r in rows}

    def run(rows, start=since):
        with session_scope() as s:
            return _run_fetch(s, confirmed=True, since=start, fetch=lambda client: rows, sync=lambda *a, **kw: {})

    assert run([])['missing_in_i8'] == 0
    assert not any(ledger().values())
    monkeypatch.setattr(contract_source, 'configured_url', lambda: 'http://i8.test/contracts')
    response = {'totalRows': 2, 'Record': [{'BillNo': 'CURRENT', 'BillDt': since, 'PhidPc_EXName': FULL_NEW}]}
    client = SimpleNamespace(post_json=lambda *a, **kw: response, close=lambda: None)
    with session_scope() as s:
        partial = _run_fetch(s, confirmed=True, since=since, client_factory=lambda: client, sync=lambda *a, **kw: {})
    assert partial['fetched'] == 1 and partial['missing_in_i8'] == 0
    assert not any(ledger().values())

    source = {**_fetch_rows()[0], 'contract_no': 'CURRENT'}
    rows = [source, {**source, 'contract_no': 'IGNORED', 'bill_name': '剔除合同'},
            {**source, 'contract_no': 'UNMATCHED', 'project_name': '未建档'}]
    result = run(rows)
    assert result['ignored'] == result['unmatched'] == result['missing_in_i8'] == 1
    assert [item['id'] for item in result['missing_items']] == [moved_id]
    assert result['receipt']['missing_count'] == 1
    assert result['receipt']['missing_items'] == result['missing_items']
    assert ledger() == {no: no == 'MOVE' for no in ('MOVE', 'LOCK', 'OLD', '', 'IGNORED', 'UNMATCHED', 'CURRENT')}
    with session_scope() as s:
        assert R.invoices_of(s, moved_id) == invoices and R.payments_of(s, moved_id) == payments

    run([*rows, {**source, 'contract_no': 'MOVE', 'sign_date': '2026-08-01'}], '')
    assert ledger()['MOVE'] is False
    with session_scope() as s:
        restored = R.one_by_no(s, 'MOVE')
        assert restored is not None and restored.id == moved_id
        assert R.invoices_of(s, moved_id) == invoices and R.payments_of(s, moved_id) == payments
    history = http.get('/api/m14/jc-ignore/receipt', params={'run_id': result['run_record_id']})
    assert history.json()['receipt'] == result['receipt']
