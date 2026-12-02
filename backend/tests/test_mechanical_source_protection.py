"""Mechanical source protection on a private in-memory database."""
from copy import deepcopy
from decimal import Decimal

import pytest
from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import Session

from app.core.errors import MustReportError
from app.mod01_projects.models import Project
from app.mod06_proc import repository as R, workbench as W
from app.mod06_proc.models import (ProcMechManual, ProcMaterialManual, ProcCutoff, ProcHistoryBatch,
                                   ProcHistorySnapshot, ProcMechImportChange, ProcMechMatchRule)
from app.mod06_proc.workbench_models import MechanicalWorkbenchRecord, MechanicalWorkbenchPreview


@pytest.fixture
def session():
    engine = create_engine('sqlite:///:memory:')
    metadata = MetaData()
    for model in (Project, ProcMechManual, ProcMaterialManual, ProcCutoff, ProcHistoryBatch, ProcHistorySnapshot,
                  ProcMechImportChange, ProcMechMatchRule, MechanicalWorkbenchRecord, MechanicalWorkbenchPreview):
        table = model.__table__.to_metadata(metadata)
        for column in table.columns:
            column.server_default = None  # PostgreSQL casts are irrelevant to this private schema.
    metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as s:
        s.add(Project(warehouse_name='甲', name_full='甲项目'))
        s.flush()
        yield s
    engine.dispose()


def test_plain_save_cannot_overwrite_detail_confirmed_cell(session):
    item = ProcMechManual(warehouse_name='甲', ym='2026-09', mech_2=Decimal('103.00'),
                          source_batches={'__detail_sources': {'mech_2': {'mode': 'detail'}}})
    session.add(item)
    session.flush()
    before = deepcopy(item.source_batches)
    with pytest.raises(MustReportError, match='明细'):
        R.save_mech(session, ym='2026-09', warehouse='甲', values={'mech_2': '999.00'})
    assert item.mech_2 == Decimal('103.00')
    assert item.source_batches == before


def test_effective_keeps_unknown_cells_distinct_from_explicit_zero():
    row = ProcMechManual(warehouse_name='甲', ym='2026-09', mech_2=Decimal('0.00'), mech_3='')
    state = R.mech_effective(row, '甲', '2026-09')
    assert state['values']['mech_2'] == '0.00'
    assert state['values']['mech_4'] is None
    assert state['values']['mech_3'] is None


@pytest.mark.parametrize('columns', [[], ['other'], [{}], 'mech_2'])
def test_manual_switch_rejects_invalid_column_payload(session, columns):
    with pytest.raises(MustReportError, match='金额格'):
        W.action(session, 'source-manual', {'warehouse': '甲', 'ym': '2026-09', 'columns': columns,
                                          'confirmed': True}, '宿主操作者')


def save_detail(s, *, tax='3%专', amount='103.00', ym='2026-09', operator='审核人'):
    saved = W.save_details(s, {'warehouse': '甲', 'ym': ym, 'category': 'zero', 'revision': 0,
                              'rows': [{'id': 'row-1', 'device': '升降车', 'amount': amount,
                                        'tax': tax, 'plate': ''}]}, operator)
    return W.effective(s, '甲', ym), saved


def to_manual(s, state, columns, *, operator='宿主操作者', **extra):
    return W.action(s, 'source-manual', {'warehouse': '甲', 'ym': state['ym'], 'columns': columns,
                                       'effective_signature': state['signature'], 'confirmed': True, **extra}, operator)


def test_same_value_save_retains_signature_source_and_timestamp(session):
    state, _ = save_detail(session)
    row = R.mech_row(session, '甲', '2026-09')
    stamp, origins = row.updated_at, deepcopy(row.source_batches)
    R.save_mech(session, ym='2026-09', warehouse='甲', values={'mech_2': '103.00', 'mech_4': '100.00'})
    assert row.updated_at == stamp and row.source_batches == origins
    assert W.effective(session, '甲', '2026-09')['signature'] == state['signature']


def test_explicit_manual_switch_preserves_evidence_and_does_not_replay_confirmation(session):
    state, request = save_detail(session)
    adopted = W.read(session, W.key('adoption', '甲', '2026-09'))
    with pytest.raises(MustReportError, match='明确确认'):
        to_manual(session, state, ['mech_2'], confirmed=False)
    manual = W.action(session, 'source-manual', {'warehouse': '甲', 'ym': '2026-09', 'columns': ['mech_2'],
                       'effective_signature': state['signature'], 'confirmed': True, 'operator': '伪造操作者'}, '实际操作者')
    assert manual['sources']['mech_2']['mode'] == 'manual'
    assert manual['sources']['mech_4']['mode'] == 'detail'
    source = manual['sources']['mech_2']
    assert source['basis']['rows'][0]['amount'] == '103.00'
    assert source['history'][-1]['operator'] == '实际操作者'
    assert source['basis']['operator'] == '审核人'
    assert W.read(session, W.key('adoption', '甲', '2026-09')) == adopted
    with pytest.raises(MustReportError, match='已变化'):
        to_manual(session, state, ['mech_4'])
    R.save_mech(session, ym='2026-09', warehouse='甲', values={'mech_2': '104.00'})
    with pytest.raises(MustReportError, match='明细'):
        R.save_mech(session, ym='2026-09', warehouse='甲', values={'mech_4': '101.00'})


def test_detail_confirmation_preserves_original_historical_provenance_even_when_zero(session):
    batch = ProcHistoryBatch(batch_no='old', warehouse_name='甲', status='active')
    snapshot = ProcHistorySnapshot(batch_no='old', warehouse_name='甲', ym='2026-09', mech_2=10)
    change = ProcMechImportChange(batch_no='old', warehouse_name='甲', ym='2026-09',
                                 column_key='mech_2', before_amount=0, before_batch='')
    session.add_all([batch, snapshot, change])
    row = R.save_mech(session, warehouse='甲', ym='2026-09', values={'mech_2': '10'})
    row.source_batches = {'mech_2': 'old'}
    session.flush()
    save_detail(session, amount='0.00')
    assert row.mech_2 == 0 and R.mech_sources(row)['mech_2']['mode'] == 'detail'
    assert snapshot.mech_2 == Decimal('10') and batch.status == 'active'
    assert session.get(ProcMechImportChange, change.id).before_amount == 0


def test_process_get_exposes_same_source_and_signature_as_workbench(session, monkeypatch):
    from contextlib import contextmanager
    from app.mod06_proc import router
    @contextmanager
    def scope():
        yield session
    monkeypatch.setattr(router, 'session_scope', scope)
    state, _ = save_detail(session)
    data = router.api_mech_screen()
    assert data['sources']['甲']['2026-09'] == {key: {'mode': source['mode']}
        for key, source in state['sources'].items()}
    assert data['effective_signatures']['甲']['2026-09'] == state['signature']
    manual = R.load_mech(session)[0]
    assert manual['sources'] == state['sources'] and manual['effective_signature'] == state['signature']
    with pytest.raises(MustReportError, match='明细'):
        router.api_mech_cell_save(router.MechSaveRequest(warehouse='甲', ym='2026-09', values={'mech_2': '999'}))


def test_postgresql_action_api_sources_switch_and_independent_net(rollback_db):
    """Exercise PostgreSQL JSON persistence and the real session-scope API boundary."""
    from uuid import uuid4
    from app.core import db
    from app.mod06_proc import router
    assert rollback_db.dialect.name == 'postgresql'
    warehouse = '来源保护PG-' + uuid4().hex
    factory = db.get_session_factory()
    with factory() as s:
        s.add(Project(warehouse_name=warehouse))
        s.commit()
        W.action(s, 'details-save', {'warehouse': warehouse, 'ym': '2026-09', 'category': 'zero',
                          'revision': 0, 'rows': [{'id': 'pg-row', 'device': '升降车', 'amount': '103.00', 'tax': '3%专'}]})
        state = W.effective(s, warehouse, '2026-09')
        s.commit()
        fetched = router.api_mech_screen()
        assert fetched['sources'][warehouse]['2026-09']['mech_2']['mode'] == 'detail'
        assert fetched['sources'][warehouse]['2026-09']['mech_4']['mode'] == 'detail'
        assert fetched['effective_signatures'][warehouse]['2026-09'] == state['signature']
        router.api_mech_cell_save(router.MechSaveRequest(warehouse=warehouse, ym='2026-09', values={'mech_2': '103'}))
        with pytest.raises(MustReportError, match='明细'):
            router.api_mech_cell_save(router.MechSaveRequest(warehouse=warehouse, ym='2026-09', values={'mech_2': '999'}))
        with pytest.raises(MustReportError, match='已变化'):
            W.action(s, 'source-manual', {'warehouse': warehouse, 'ym': '2026-09', 'columns': ['mech_2'],
                      'effective_signature': 'stale', 'confirmed': True}, 'PG操作者')
        manual = W.action(s, 'source-manual', {'warehouse': warehouse, 'ym': '2026-09', 'columns': ['mech_2'],
                          'effective_signature': state['signature'], 'confirmed': True, 'operator': '伪造'}, 'PG操作者')
        assert manual['sources']['mech_2']['history'][-1]['operator'] == 'PG操作者'
        s.commit()
        router.api_mech_cell_save(router.MechSaveRequest(warehouse=warehouse, ym='2026-09', values={'mech_2': '104'},
            confirmed=True, effective_signature=manual['signature'],
            detail_signature=fetched['detail_signatures'][warehouse]['2026-09']))
        with pytest.raises(MustReportError, match='明细'):
            router.api_mech_cell_save(router.MechSaveRequest(warehouse=warehouse, ym='2026-09', values={'mech_4': '101'}))
        s.expire_all()
        final = W.effective(s, warehouse, '2026-09')
        assert final['values']['mech_2'] == '104.00' and final['values']['mech_4'] == '100.00'
        assert final['sources']['mech_2']['mode'] == 'manual' and final['sources']['mech_4']['mode'] == 'detail'
        assert final['sources']['mech_2']['basis']['rows'][0]['amount'] == '103.00'
