"""Notice fetch jobs through the API, with a fake i8 and isolated PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from uuid import uuid4

import pytest

pytestmark = pytest.mark.db
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.db import session_scope
from app.core.errors import ExternalServiceError
from app.core.session import set_current_name
from app.main import _install_error_handlers
from app.mod01_projects.deletion import delete_project
from app.mod01_projects.models import Project
from app.mod02_i8.models import RunRecord
from app.mod03_notice import fetch_jobs, notice_executors
from app.mod03_notice.models import NoticeFetchJob, NoticeStatLog, PaymentNotice
from app.mod03_notice.router import router
from app.mod05_flow import service as flows
from app.mod11_jc import repository as jc, service as links
from app.mod11_jc.models import JcContract
from tests.test_acc_jc_pay_link import _project
from tests.test_jc_auto_link import contract, notice, source

JOB_PATH = "/api/m03/notices/fetch-jobs"
MONTH = "2026-10"
OWNER = "notice-test-account"


def app_for_jobs():
    app = FastAPI()
    _install_error_handlers(app)
    app.include_router(router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        set_current_name(request.headers.get("x-test-owner", OWNER))
        return await call_next(request)

    return app


def fetched_row(code, title="", project="项目全名", **changes):
    return {
        "ph_id": code, "bill_no": code, "project_name": project,
        "approve_status": "已批", "amount_approved": "100.01",
        "doc_date": "2026-10-04", "payee": "资产处集中采购",
        "fields": {"BillName": title}, **changes,
    }


class FakeI8:
    def __init__(self):
        self.closed = Event()

    def close(self):
        self.closed.set()


@pytest.fixture
def job_api(rollback_db, monkeypatch):
    queued = []
    client = FakeI8()
    monkeypatch.setattr(fetch_jobs, "unified_i8_session", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(fetch_jobs, "open_i8_client", lambda **kw: client)

    class QueueThread:
        def __init__(self, *, target, args, daemon, name):
            assert daemon
            self.run = lambda: target(*args)

        def start(self):
            queued.append(self.run)

    monkeypatch.setattr(fetch_jobs, "Thread", QueueThread)
    with TestClient(app_for_jobs()) as api:
        yield api, client, queued


def start(api, **fields):
    response = api.post(JOB_PATH, json={
        "year_month": MONTH, "session_mode": "browser", "expected_account": OWNER, **fields,
    })
    assert response.status_code == 202, response.text
    return response.json()


def install_payable_snapshot(monkeypatch, fake, rows):
    reads = []

    def read(client):
        assert client is fake
        reads.append(client)
        if isinstance(rows, Exception):
            raise rows
        return rows

    monkeypatch.setattr(notice_executors, "fetch_payables", read)
    return reads


@pytest.mark.parametrize("period", [MONTH, "2026", "全部"])
def test_fetched_batch_matches_new_and_existing_eligible_notices(job_api, monkeypatch, period):
    api, fake, queued = job_api
    with session_scope() as s:
        project = _project(s, "__新通知书集采__")
        project.name_full = "项目全名"
        local = contract(s, project, "CGHT100", supplier="乙")
        exact = contract(s, project, "CGHT1")
        existing = [
            notice(s, project, "NEWLY", supplier="甲", approve_status="未批"),
            notice(s, project, "OLD", supplier="甲"),
            notice(s, project, "UNBOUND", supplier="甲", approve_status="未批"),
            notice(s, project, "LINKED", supplier="甲", approve_status="未批"),
            notice(s, project, "REVOKED", supplier="甲", approve_status="未批", i8_revoked=True),
        ]
        links.act_link_notice(s, notice_id=existing[2].id, contract_id=exact.id)
        links.act_unlink_notice(s, notice_id=existing[2].id)
        links.act_link_notice(s, notice_id=existing[3].id, contract_id=exact.id)
        local_id, exact_id = local.id, exact.id
        s.add(Project(name_full="待指定小微", project_type="shell"))
    rows = [
        fetched_row("LOCAL", "CGHT100材料款", biz_type="付劳务公司款"),
        fetched_row("AMOUNT", "甲钢材款"),
        fetched_row("NEWLY", "甲钢材款"),
        fetched_row("OLD", "CGHT1材料款"),
        fetched_row("UNBOUND", "CGHT1材料款"),
        fetched_row("LINKED", "CGHT100材料款"),
        fetched_row("REVOKED", "CGHT1材料款"),
        fetched_row("UNAPPROVED", "CGHT1材料款", approve_status="未批"),
        fetched_row("EXCLUDED", "CGHT1材料款", project="集团公司第四分公司机关工程"),
        fetched_row("NO_AMOUNT", "CGHT1材料款", amount_approved="0"),
        fetched_row("MATERIAL", "CGHT1材料款", payee="普通材料"),
        fetched_row("REVIEW", "普通钢材款", amount_approved="99.01"),
        fetched_row("UNRESOLVED", "缺少关键词", project="待指定小微"),
    ]
    monkeypatch.setattr(notice_executors.NoticeFetcher, "fetch_month", lambda *args: rows)
    monkeypatch.setattr(notice_executors.NoticeFetcher, "fetch_period", lambda *args: rows)
    reads = install_payable_snapshot(monkeypatch, fake, [source()])
    accepted = start(api, year_month=period)
    assert accepted["stage"] == "fetching_notices" and accepted["result"] is None
    assert start(api, year_month=period)["id"] == accepted["id"]
    assert len(queued) == 1
    queued.pop()()
    assert fake.closed.is_set()
    complete = api.get(JOB_PATH + "/active").json()
    assert (complete["id"], complete["status"], complete["stage"]) == (accepted["id"], "completed", "completed")
    result = complete["result"]
    assert [result[k] for k in ("fetched", "saved", "upserted", "created", "updated",
                               "ignored_count", "excluded", "unresolved")] == [13, 12, 12, 7, 5, 1, 1, 1]
    assert result["ignored"][0]["bill_no"] == "UNRESOLVED"
    assert result["notices_saved"] and result["auto_linked"] == 4 and len(reads) == 1
    assert {r["code"]: r["target"]["contract_id"] for r in result["auto_linked_items"]} == {
        "LOCAL": local_id, "AMOUNT": exact_id, "NEWLY": exact_id, "OLD": exact_id,
    }
    assert result["manual_review"] == 1 and result["manual_review_items"][0]["code"] == "REVIEW"
    assert result["manual_review_items"][0]["candidates"] and not result["payable_source_failed"]
    with session_scope() as s:
        stored = {n.id: n for n in s.scalars(select(PaymentNotice))}
        assert next(n for n in stored.values() if n.ph_id == "EXCLUDED").excluded
        assert {stored[nid].ph_id: ids for nid, ids in jc.links_by_notice(s, list(stored)).items()} == {
            "LOCAL": [local_id], "AMOUNT": [exact_id], "NEWLY": [exact_id], "OLD": [exact_id], "LINKED": [exact_id],
        }
        assert next(n for n in stored.values() if n.ph_id == "UNBOUND").jc_auto_link_blocked

    second = start(api, year_month=period)
    assert second["id"] != accepted["id"]
    queued.pop()()
    result = api.get(f"{JOB_PATH}/{second['id']}").json()["result"]
    assert result["upserted"] == result["auto_linked"] == result["excluded"] == 0
    assert [r["code"] for r in result["manual_review_items"]] == ["REVIEW"]
    assert len(reads) == 2


def test_monthly_refetch_resolves_old_notice_by_payable_and_keeps_skips_out_of_receipt(job_api, monkeypatch):
    api, fake, queued = job_api
    supplier = "洛阳尚坤物资有限公司"
    title = "洛阳尚坤钢材款"
    with session_scope() as s:
        project = _project(s, "__旧通知书同额应付__")
        project.name_full = "项目全名"
        target = contract(s, project, "CGHT1", supplier=supplier)
        other = contract(s, project, "CGHT2", supplier="洛阳尚坤商贸有限公司")
        contract(s, project, "CGHT3", supplier=supplier)
        items = {
            code: notice(s, project, code, title=title, doc_date="2026-10-04", payee="资产处集中采购")
            for code in ("OLD", "LINKED", "UNBOUND", "EXCLUDED", "REVOKED")
        }
        ids = {code: item.id for code, item in items.items()}
        target_id, other_id = target.id, other.id
        links.act_link_notice(s, notice_id=ids["LINKED"], contract_id=other_id)
        links.act_link_notice(s, notice_id=ids["UNBOUND"], contract_id=target_id)
        links.act_unlink_notice(s, notice_id=ids["UNBOUND"])
        items["EXCLUDED"].excluded = True
        items["REVOKED"].i8_revoked = True

    rows = [fetched_row(code, title) for code in ids]
    monkeypatch.setattr(notice_executors.NoticeFetcher, "fetch_month", lambda *_: rows)
    reads = install_payable_snapshot(monkeypatch, fake, [
        source(supplier=supplier),
        source("CGHT2", supplier="洛阳尚坤商贸有限公司", project="另一个项目", code="CGYF2"),
    ])

    def refetch():
        job = start(api)
        queued.pop()()
        completed = api.get(f"{JOB_PATH}/{job['id']}").json()
        assert completed["status"] == "completed"
        result = completed["result"]
        assert (result["saved"], result["upserted"], result["manual_review"]) == (len(ids), 0, 0)
        assert result["manual_review_items"] == [] and not result["matching_error"]
        return result

    result = refetch()
    assert result["auto_linked"] == 1 and len(reads) == 1
    linked, = result["auto_linked_items"]
    assert (linked["code"], linked["rule_code"], linked["target"]["contract_id"]) == (
        "OLD", "payable_resolves_supplier", target_id,
    )

    result = refetch()
    assert result["auto_linked"] == 0 and result["auto_linked_items"] == []
    assert len(reads) == 1
    with session_scope() as s:
        assert jc.links_by_notice(s, list(ids.values())) == {ids["OLD"]: [target_id], ids["LINKED"]: [other_id]}
        old_row, unbound_row = s.get(PaymentNotice, ids["OLD"]), s.get(PaymentNotice, ids["UNBOUND"])
        assert old_row is not None and old_row.jc_supplier == supplier
        assert unbound_row is not None and unbound_row.jc_auto_link_blocked


def test_fetch_change_pages_match_receipt_and_keep_original_rule_evidence(job_api, monkeypatch):
    api, _, queued = job_api
    with session_scope() as s:
        project = _project(s, "__抓取变更明细__")
        project.name_full = "项目全名"
        rows = [
            notice(s, project, "UPDATED", title="原单据名", approve_status="未批", stat_settle="90.00"),
            notice(s, project, "RAW", title="原单据名", doc_date="2026-10-04", payee="普通材料"),
            notice(s, project, "REORDERED", title="原单据名", remark="甲", doc_date="2026-10-04", payee="普通材料"),
            notice(s, project, "OLD-EXCLUDED", title="房租", excluded=True, doc_date="2026-10-04", payee="普通材料"),
        ]
        rows[0].doc_date, rows[0].payee, rows[0].category = "2026-10-04", "普通材料", "material"
        s.flush()
        flows.create_flow(s, notice_id=rows[0].id, project_id=project.id, amount="100.01")
        s.add(NoticeStatLog(notice_id=rows[0].id, field="stat_settle", before_amount="100.01", after_amount="90.00"))
    input_rows = [
        fetched_row("UPDATED", "新单据名", amount_approved="80.00", payee="普通材料"),
        fetched_row("RAW", payee="普通材料", fields={"Remark": "原始备注变了", "BillName": "原单据名"}),
        fetched_row("REORDERED", payee="普通材料", fields={"Remark": "甲", "BillName": "原单据名"}),
        fetched_row("OLD-EXCLUDED", "房租", payee="普通材料"),
        fetched_row("NEW", "普通", payee="普通材料"),
        fetched_row("NEW-EXCLUDED", "水费和房租", payee="普通材料"),
    ]
    monkeypatch.setattr(notice_executors.NoticeFetcher, "fetch_period", lambda *_: input_rows)

    job = start(api, year_month="2026-01~2026-12")
    queued.pop()()
    path = f"{JOB_PATH}/{job['id']}"
    result = api.get(path).json()["result"]
    assert result["has_change_details"] and result["receipt"]["scope"] == "2026-01~2026-12"
    assert (result["created"], result["updated"], result["excluded"]) == (2, 1, 1)
    assert "changes_json" not in result and "updated_items" not in result

    changes_path = path + "/changes"
    created = api.get(changes_path, params={"group": "created", "limit": 1}).json()
    assert created == {"job_id": job["id"], "group": "created", "total": 2, "offset": 0,
                       "limit": 1, "has_more": True, "items": created["items"]}
    assert [row["bill_no"] for row in created["items"]] == ["NEW"]
    second = api.get(changes_path, params={"group": "created", "limit": 1, "offset": 1}).json()
    assert not second["has_more"] and [row["bill_no"] for row in second["items"]] == ["NEW-EXCLUDED"]
    assert api.get(changes_path, params={"group": "created", "offset": 2}).json()["items"] == []
    updated = api.get(changes_path, params={"group": "updated"}).json()["items"]
    assert [row["bill_no"] for row in updated] == ["UPDATED"]
    assert {row["field"]: (row["before"], row["after"]) for row in updated[0]["changes"]} == {
        "bill_name": ("原单据名", "新单据名"), "approve_status": ("未批", "已批"),
        "amount_approved": ("100.01", "80.00"),
    }
    settle_alert, paid_alert = updated[0]["alerts"]
    assert [(alert["code"], alert["field"], alert["retained_amount"], alert["approved_amount"])
            for alert in (settle_alert, paid_alert)] == [
        ("stat_above_approved", "stat_settle", "90.00", "80.00"),
        ("stat_above_approved", "stat_paid", "100.01", "80.00"),
    ]
    assert "已保留人工值" in settle_alert["message"]
    assert "已保留有效流水合计" in paid_alert["message"]
    excluded = api.get(changes_path, params={"group": "excluded"}).json()["items"]
    assert [(row["bill_no"], row["rule_kind"], row["matched_values"]) for row in excluded] == [
        ("NEW-EXCLUDED", "bill_name", ["水费", "房租"]),
    ]
    assert api.get(changes_path, params={"group": "updated"}, headers={"x-test-owner": "other-account"}).status_code == 404
    assert api.get(changes_path, params={"group": "updated", "offset": -1}).status_code == 422
    assert api.get(changes_path, params={"group": "updated", "limit": 201}).status_code == 422
    with session_scope() as s:
        raw = s.scalar(select(PaymentNotice).where(PaymentNotice.ph_id == "RAW"))
        assert raw is not None and raw.fields == {"Remark": "原始备注变了", "BillName": "原单据名"}
        reordered = s.scalar(select(PaymentNotice).where(PaymentNotice.ph_id == "REORDERED"))
        assert reordered is not None and list(reordered.fields) == ["Remark", "BillName"]
        saved = s.scalar(select(PaymentNotice).where(PaymentNotice.ph_id == "UPDATED"))
        assert saved is not None
        assert (str(saved.amount_approved), str(saved.stat_settle), str(saved.stat_paid)) == ("80.00", "90.00", "100.01")


@pytest.mark.parametrize("mode", ["all_local", "empty", "no_match", "payable_failure", "fetch_failure", "save_failure"])
def test_fetch_job_distinguishes_saved_notices_and_source_failures(job_api, monkeypatch, mode):
    api, fake, queued = job_api
    with session_scope() as s:
        project = _project(s, "__抓取回执__")
        project.name_full = "项目全名"
        contract(s, project, "CGHT1")
    rows = [] if mode == "empty" else [fetched_row("LOCAL", "CGHT1材料款")]
    if mode == "no_match":
        rows.append(fetched_row("AMOUNT", "甲材料款"))
    if mode == "payable_failure":
        rows.append(fetched_row("AMOUNT", "普通钢材款"))

    def read_notices(*args):
        if mode == "fetch_failure":
            raise ExternalServiceError("付款通知书来源异常")
        return rows

    monkeypatch.setattr(notice_executors.NoticeFetcher, "fetch_month", read_notices)
    payables = ExternalServiceError("应付来源异常") if mode == "payable_failure" else [source(amount="200.00")]
    reads = install_payable_snapshot(monkeypatch, fake, payables)
    if mode == "save_failure":
        def fail_save(*args, **kwargs):
            raise RuntimeError("isolated save error")
        monkeypatch.setattr(notice_executors, "_save_fetched_rows", fail_save)

    job = start(api)
    queued.pop()()
    final = api.get(f"{JOB_PATH}/{job['id']}").json()
    result = final["result"]
    if mode in ("fetch_failure", "save_failure"):
        assert final["status"] == "failed" and not result["notices_saved"]
        assert result["saved"] == 0 and result["fetch_error"] and not result["payable_source_failed"]
        assert not result["has_change_details"]
        with session_scope() as s:
            assert s.scalar(select(PaymentNotice)) is None
    else:
        assert final["status"] == "completed" and result["notices_saved"] and not result["fetch_error"]
        assert result["has_change_details"]
        assert result["saved"] == len(rows) and result["auto_linked"] == int(bool(rows))
        assert result["payable_source_failed"] == (mode == "payable_failure")
        if mode == "payable_failure":
            assert result["payable_source_error"] == "应付来源异常"
            assert result["manual_review_items"][0]["rule_code"] == "payable_source_failed"
        if mode == "no_match":
            assert result["manual_review_items"][0]["rule_code"] == "no_exact_payable"
    assert len(reads) == int(mode in ("no_match", "payable_failure"))


@pytest.mark.parametrize("checkpoint", [False, True])
def test_stale_job_recovery_and_account_scoped_ack(job_api, monkeypatch, checkpoint):
    api, _, _ = job_api
    job = start(api)
    job_path = f"{JOB_PATH}/{job['id']}"
    assert api.post(job_path + "/ack").status_code == 409
    with session_scope() as s:
        stored = s.get(NoticeFetchJob, job["id"])
        assert stored is not None
        if checkpoint:
            stored.stage = "matching_jc"
            stored.result_json = {"year_month": MONTH, "fetched": 2, "upserted": 1, "saved": 2, "notices_saved": True}
    monkeypatch.setattr(fetch_jobs, "BOOT_ID", "different-boot")
    foreign = {"x-test-owner": "other-account"}
    assert api.get(job_path, headers=foreign).status_code == 404
    assert api.post(job_path + "/ack", headers=foreign).status_code == 404
    assert api.get(JOB_PATH + "/active", headers=foreign).json() is None
    with TestClient(app_for_jobs()) as reopened:
        recovered = reopened.get(JOB_PATH + "/active").json()
        assert recovered["id"] == job["id"] and recovered["status"] == "failed"
        assert recovered["completed_at"] and "服务已重启" in recovered["error_message"]
        assert recovered["result"]["notices_saved"] == checkpoint
        assert recovered["result"]["has_change_details"] is False
        error = "matching_error" if checkpoint else "fetch_error"
        assert recovered["result"][error] == recovered["error_message"]
        acked = reopened.post(job_path + "/ack").json()
        assert acked["acknowledged_at"]
        assert reopened.post(job_path + "/ack").json()["acknowledged_at"] == acked["acknowledged_at"]
        assert reopened.get(JOB_PATH + "/active").json() is None
        assert reopened.get(job_path).json()["result"] == recovered["result"]
        assert start(reopened)["id"] != job["id"]


def test_daemon_job_reports_stages_and_concurrent_start_reuses_it(monkeypatch):
    prefix = "job-" + uuid4().hex
    ready_to_save, after_save, allow_save, allow_payable = (Event() for _ in range(4))
    fake = FakeI8()
    started = []
    with session_scope() as s:
        project = _project(s, prefix)
        project.name_full = prefix
        contract(s, project, "CGHT1")
        pid = project.id
    def open_client(**kwargs):
        started.append(fake)
        return fake

    monkeypatch.setattr(fetch_jobs, "unified_i8_session", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(fetch_jobs, "open_i8_client", open_client)
    monkeypatch.setattr(notice_executors.NoticeFetcher, "fetch_month", lambda *a: [fetched_row(prefix, "甲材料款", prefix)])
    save = notice_executors._save_fetched_rows

    def wait_before_save(*args, **kwargs):
        ready_to_save.set()
        assert allow_save.wait(10)
        return save(*args, **kwargs)

    def wait_for_payable(client):
        assert client is fake
        with session_scope() as s:
            assert s.scalar(select(PaymentNotice.id).where(PaymentNotice.ph_id == prefix)) is not None
        after_save.set()
        assert allow_payable.wait(10)
        return [source(project=prefix)]

    monkeypatch.setattr(notice_executors, "_save_fetched_rows", wait_before_save)
    monkeypatch.setattr(notice_executors, "fetch_payables", wait_for_payable)
    headers = {"x-test-owner": prefix}
    try:
        with TestClient(app_for_jobs()) as api, ThreadPoolExecutor(2) as pool:
            def post():
                return api.post(JOB_PATH, json={"session_mode": "browser", "year_month": MONTH}, headers=headers)

            replies = [pool.submit(post) for _ in range(2)]
            initial = [reply.result(timeout=10) for reply in replies]
            assert all(reply.status_code == 202 for reply in initial)
            job_id = initial[0].json()["id"]
            assert initial[1].json()["id"] == job_id and started == [fake]
            assert ready_to_save.wait(10)
            assert api.get(JOB_PATH + "/active", headers=headers).json()["stage"] == "saving_notices"
            conflict = api.post(JOB_PATH, json={"session_mode": "browser", "year_month": "2026"}, headers=headers)
            assert conflict.status_code == 409 and MONTH in conflict.text
            assert started == [fake]
            allow_save.set()
            assert after_save.wait(10)
            matching = api.get(f"{JOB_PATH}/{job_id}", headers=headers).json()
            assert matching["stage"] == "matching_jc" and matching["result"]["saved"] == 1
            detail = api.get(f"{JOB_PATH}/{job_id}/changes", params={"group": "created"}, headers=headers).json()
            assert matching["result"]["has_change_details"] and detail["total"] == 1
            allow_payable.set()
            assert fake.closed.wait(10)
            result = api.get(JOB_PATH + "/active", headers=headers).json()
            assert result["status"] == "completed" and result["result"]["auto_linked"] == 1
            run_id = result["result"]["receipt"]["id"]
            with session_scope() as s:
                nid = s.scalar(select(PaymentNotice.id).where(PaymentNotice.ph_id == prefix))
                assert nid is not None and jc.payment_of_notice(s, nid) is not None
            with session_scope() as s:
                s.execute(delete(RunRecord).where(RunRecord.id == run_id))
    finally:
        allow_save.set()
        allow_payable.set()
        if started:
            assert fake.closed.wait(10)
        with session_scope() as s:
            s.execute(delete(NoticeFetchJob).where(NoticeFetchJob.account == prefix))
            s.execute(delete(PaymentNotice).where(PaymentNotice.ph_id == prefix))
            s.execute(delete(JcContract).where(JcContract.project_id == pid))
            delete_project(s, pid)
