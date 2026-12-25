"""过程资料组装、历史读取与机械手录的工程回归。"""
from __future__ import annotations

import copy
from decimal import Decimal

import pytest

pytestmark = pytest.mark.db

from app.core import preview_store
from app.core.errors import MustReportError
from app.mod06_proc import domain as D, mech_ui, repository as repo
from app.mod06_proc.models import ProcCutoff, ProcHistoryBatch, ProcHistorySnapshot
from app.mod06_proc.service import build_page_data, parse_state
from app.mod08_inv.models import InvDetail
from tests.m06_helpers import CUTOFF_YM, WAREHOUSE, FakeSession, dataset_sections
from tests.test_proc_split_cutoffs import session as session


def _sess() -> FakeSession:
    return FakeSession(copy.deepcopy(dataset_sections()))


def _by_month(s: FakeSession) -> dict[str, dict]:
    return {r["ym"]: r for r in build_page_data(s, parse_state({"pj": WAREHOUSE}))["rows"]}


def test_机械手录入参解析_空与零区分_无效值报错():
    assert mech_ui.parse_mech_values({}) == {key: None for key in D.MECH_KEYS}
    assert mech_ui.parse_mech_values({"mech_1": ""})["mech_1"] is None
    assert mech_ui.parse_mech_values({"mech_1": "0"})["mech_1"] == Decimal("0.00")
    assert mech_ui.parse_mech_values({"mech_1": "12.5"})["mech_1"] == Decimal("12.50")
    with pytest.raises(ValueError):
        mech_ui.parse_mech_values({"mech_1": "-1"})
    with pytest.raises(ValueError):
        mech_ui.parse_mech_values({"mech_1": "abc"})
    # 月份归一（唯一出口 = domain）
    assert D.normalize_ym("2026/8") == D.normalize_ym("202608") == "2026-08"
    assert D.normalize_ym("2026-13") == "" and D.normalize_ym("八月") == ""


def test_机械手录落库后表内取到_且重抓不覆盖():
    s = _sess()
    repo.save_mech(s, ym='2026-09', warehouse=WAREHOUSE, values={'mech_1': Decimal('55.00')})
    assert _by_month(s)['2026-09']['mech_1'] == Decimal('55.00')
    for row in s.by_model[InvDetail]:
        row.amount = Decimal('77777.00')
    assert _by_month(s)['2026-09']['mech_1'] == Decimal('55.00')
    repo.save_mech(s, ym='2026-06', warehouse=WAREHOUSE, values={'mech_1': Decimal('33.00')})
    assert _by_month(s)['2026-06']['mech_1'] == Decimal('33.00')
    assert all(D.column_editable(key, ym='2026-06', cutoff_ym=CUTOFF_YM) for key in D.MECH_KEYS[1:])


def test_预览暂存不落库且过程资料使用通用载具(tmp_path, monkeypatch):
    monkeypatch.setattr(preview_store, 'PREVIEW_DIR', tmp_path)
    token = preview_store.save({'rows': [{'ym': '2026-03'}]})
    assert preview_store.load(token)['rows'] == [{'ym': '2026-03'}]
    with pytest.raises(MustReportError):
        preview_store.load('deadbeefdeadbeef')
    with pytest.raises(MustReportError):
        preview_store.load('../etc/passwd')


def test_接口按分界月展示来源分段(session, monkeypatch):
    from contextlib import contextmanager
    from app.mod06_proc import router
    @contextmanager
    def scope():
        yield session
    monkeypatch.setattr(router, 'session_scope', scope)
    session.add(ProcCutoff(warehouse_name='历史仓', cutoff_ym='2026-06'))
    session.add(ProcHistoryBatch(batch_no='old', warehouse_name='历史仓', status='active'))
    snapshot = ProcHistorySnapshot(batch_no='old', warehouse_name='历史仓', ym='2026-05', mech_1=11)
    session.add(snapshot)
    repo.save_mech(session, ym='2026-05', warehouse='历史仓', values={'mech_1': '99'})
    repo.save_mech(session, ym='2026-09', warehouse='正式仓', values={'mech_1': '22'})
    got = router.api_mech_screen()
    assert got['mech']['历史仓']['2026-05'][1] == 99.0
    assert got['mech']['正式仓']['2026-09'][1] == 22.0
    assert got['sections']['历史仓']['2026-05'] == D.SECTION_HISTORY
    assert got['sections']['正式仓']['2026-09'] == D.SECTION_FORMAL
    assert snapshot.mech_1 == Decimal('11')


def test_屏幕读模型与机械服务逐值同签名_仅投影来源模式(session, monkeypatch):
    from contextlib import contextmanager
    from app.mod06_proc import router, workbench

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(router, 'session_scope', scope)
    session.add(ProcCutoff(warehouse_name='历史仓', cutoff_ym='2026-06'))
    session.add(ProcHistoryBatch(batch_no='old', warehouse_name='历史仓', status='active'))
    session.add(ProcHistorySnapshot(batch_no='old', warehouse_name='历史仓', ym='2026-05', mech_1=11))
    repo.save_mech(session, ym='2026-05', warehouse='历史仓', values={'mech_1': '99'})
    repo.save_mech(session, ym='2026-09', warehouse='正式仓', values={'mech_1': '22'},
                   detail_sources={'mech_1': {'batch': '已确认明细'}})
    screen = router.api_mech_screen()
    expected = {'历史仓': ('2026-05', '99.00', D.SECTION_HISTORY), '正式仓': ('2026-09', '22.00', D.SECTION_FORMAL)}
    assert screen['count'] == 2 and screen['columns'] == list(D.MECH_COLUMNS)
    assert set(screen['sources']) == set(expected)
    assert screen['detail_signatures'] == workbench.detail_signatures(session)
    for warehouse, (ym, amount, section) in expected.items():
        full = workbench.effective(session, warehouse, ym)
        assert screen['mech'][warehouse][ym] == [None, float(amount), 0, 0, 0, 0]
        assert screen['effective_values'][warehouse][ym] == full['values']
        assert screen['effective_signatures'][warehouse][ym] == full['signature']
        assert screen['sections'][warehouse][ym] == section
        assert screen['sources'][warehouse][ym] == {column: {'mode': source['mode']}
            for column, source in full['sources'].items()}
    full = workbench.effective(session, '正式仓', '2026-09')
    assert full['sources']['mech_1']['basis'] == {'batch': '已确认明细'}
    assert screen['sources']['正式仓']['2026-09']['mech_1'] == {'mode': 'detail'}
