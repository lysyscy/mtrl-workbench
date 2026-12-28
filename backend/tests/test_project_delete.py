"""空档案可删，任何关联和查询失败均拒删；只使用回滚测试库。"""
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select, text

import app.models_registry  # noqa: F401
from app import project_lifecycle_bindings, project_lifecycle_registry
from app.core import references as core_references
from app.core.db import Base, session_scope
from app.core.errors import MustReportError
from app.mod01_projects import deletion as D
from app.mod01_projects.models import Project, ProjectFieldLog, ProjectWarehouseAlias
from app.mod06_proc.workbench_models import MechanicalMonthOffset, MechanicalNoticeMatch


def test_all_project_referencing_orm_tables_covered_offline(monkeypatch):
    """无库校验：凡带 warehouse_name/project_key 或指向 project 外键的 ORM 表，均须纳入项目删除保护。"""
    project_lifecycle_bindings.register_all()
    expected = {
        name
        for name, table in Base.metadata.tables.items()
        if ({c.name for c in table.columns} & {"warehouse_name", "project_key"})
        or any(fk.target_fullname.partition(".")[0] == "project" for fk in table.foreign_keys)
    }
    assert len(expected) >= 20, "扫到的项目关联表数量异常，元数据加载可能失效"

    covered: set[str] = {ProjectFieldLog.__tablename__, ProjectWarehouseAlias.__tablename__, "project"}

    def _record(_session, models, _project_id, _warehouse, *, lock=False, filters=None):
        _ = (lock, filters)
        for model, _label in models:
            covered.add(model.__tablename__)
        return []

    monkeypatch.setattr(core_references, "project_references", _record)
    project_lifecycle_registry.collect_project_references(None, 1, "__offline__", lock=False)

    missing = sorted(expected - covered)
    assert not missing, (
        f"新增或遗漏了未受项目安全删除保护的关联表：{missing}\n"
        "  ⇒ 请在表所属业务包的 service.py::project_references() 中登记该模型，"
        "并在 project_lifecycle_bindings.py 确认已挂载。"
    )
    stale = sorted(covered - set(Base.metadata.tables))
    assert not stale, f"project_references() 中残留已退役表：{stale}"


def project(s, **kw):
    name = '__delete_' + uuid4().hex
    p = Project(name_full=name, warehouse_name=name, disp=name, **kw)
    s.add(p)
    s.flush()
    return p


@pytest.mark.db
def test_empty_delete_only_selected_and_tables_match_actual_schema(rollback_db):
    with session_scope() as s:
        p, other = project(s), project(s)
        preview = D.impact(s, p.id)
        assert preview['can_delete'] and all(g['count'] == 0 for g in preview['groups'])
        assert '不可撤销' in preview['message']
        covered = {g['table'] for g in preview['groups']}
        actual = inspect(s.connection())
        expected = set()
        for name in actual.get_table_names():
            keys = {c['name'] for c in actual.get_columns(name)}
            fks = actual.get_foreign_keys(name)
            if keys & {'warehouse_name', 'project_key'} or any(fk['referred_table'] == 'project' for fk in fks):
                expected.add(name)
        assert expected <= covered, expected - covered
        assert D.delete_project(s, p.id)['ok']
        assert s.get(Project, p.id) is None and s.get(Project, other.id) is other
        locked = set(s.execute(text("SELECT relation::regclass::text FROM pg_locks WHERE pid=pg_backend_pid() AND mode='ShareRowExclusiveLock'" )).scalars())
        assert covered <= locked


REFERENCES = [
    ('project_field_log', 'project_id'), ('project_warehouse_alias', 'project_id'),
    ('payment_notice', 'ownership_id'),
    ('plan_row', 'project_id'), ('payment_flow', 'project_id'),
    ('opening_balance', 'project_id'), ('ledger_remark', 'project_id'),
    ('proc_mech_match_rule', 'warehouse_name'), ('proc_mech_manual', 'warehouse_name'),
    ('proc_history_batch', 'warehouse_name'), ('proc_history_snapshot', 'warehouse_name'),
    ('proc_cutoff', 'warehouse_name'), ('proc_mech_import_change', 'warehouse_name'),
    ('setl_detail', 'warehouse_name'), ('weldgas_balance', 'warehouse_name'),
    ('analysis_big_month_project', 'warehouse_name'), ('analysis_big_manual', 'warehouse_name'),
    ('inv_detail', 'warehouse_name'), ('fee_manual_item', 'project_id'),
    ('fee_item', 'project_id'), ('fee_monthly_amount', 'project_id'),
    ('jc_contract', 'project_id'), ('jc_import_batch', 'project_key'),
]


@pytest.mark.db
@pytest.mark.parametrize('table,key', REFERENCES)
def test_each_reference_refuses_without_loss(rollback_db, table, key):
    with session_scope() as s:
        p = project(s, status='archived')
        model = next(m.class_ for m in Base.registry.mappers if getattr(m.local_table, 'name', None) == table)
        values = {key: p.id if key.endswith('_id') else p.warehouse_name}
        # Fill only mandatory non-default fields; the real model keeps its own defaults.
        for c in model.__table__.columns:
            if c.name in values or c.nullable or c.default is not None or c.server_default is not None or c.autoincrement is True:
                continue
            if c.primary_key:
                continue
            t = c.type.python_type
            values[c.name] = ({str: '__del', int: 0, list: [], dict: {}}.get(t, 0))
        if table == 'fee_monthly_amount':
            from app.mod09_fee.models import FeeItem
            item = FeeItem(project_id=p.id, name='new reference')
            s.add(item); s.flush(); values['fee_item_id'] = item.id
        row = model(**values)
        s.add(row)
        s.flush()
        result = D.impact(s, p.id)
        group = next(g for g in result['groups'] if g['table'] == table)
        assert not result['can_delete'] and group['count'] == 1 and len(group['rows']) == 1
        with pytest.raises(MustReportError, match='不能删除'):
            D.delete_project(s, p.id)
        assert s.get(Project, p.id) is p
        assert s.execute(select(model)).scalars().all().count(row) == 1


@pytest.mark.db
@pytest.mark.parametrize('model,fields', [
    (MechanicalNoticeMatch, dict(selection=['2026-01'], notice_ids=[123], note='历史对平')),
    (MechanicalMonthOffset, dict(relation='report', negative_ym='2026-01',
                                 positive_ym='2026-02', amount=Decimal('8.00'))),
])
def test_mechanical_reconciliation_alone_prevents_cascade_delete(rollback_db, model, fields):
    with session_scope() as s:
        p = project(s)
        row = model(project_id=p.id, **fields)
        s.add(row)
        s.flush()
        preview = D.impact(s, p.id)
        assert not preview['can_delete']
        group = next(g for g in preview['groups'] if g['table'] == model.__tablename__)
        assert group['count'] == 1 and group['rows'] == [{'id': row.id, 'project_id': p.id}]
        with pytest.raises(MustReportError, match='不能删除'):
            D.delete_project(s, p.id)
        assert s.scalar(select(model).where(model.project_id == p.id)) is row


@pytest.mark.db
def test_hierarchy_recheck_and_read_failure(rollback_db, monkeypatch):
    from app.mod07_setl import service
    from app.mod09_fee.models import FeeItem, FeeManualItem

    with session_scope() as s:
        p = project(s, project_type='shell')
        child = project(s, project_type='small', parent_shell_id=p.id)
        assert not D.impact(s, p.id)['can_delete']
        assert not D.impact(s, child.id)['can_delete']
        empty = project(s)
        assert D.impact(s, empty.id)['can_delete']
        item = FeeItem(project_id=empty.id, name='new reference')
        s.add(item); s.flush()
        row = FeeManualItem(fee_item_id=item.id, project_id=empty.id, ym='2026-10', item_name='new reference', amount=1)
        s.add(row)
        s.flush()
        with pytest.raises(MustReportError, match='特殊费用'):
            D.delete_project(s, empty.id)
        def fail(*args, **kw):
            raise RuntimeError('isolated read failure')
        monkeypatch.setattr(service, 'project_references', fail)
        with pytest.raises(RuntimeError, match='isolated read failure'):
            D.delete_project(s, empty.id)
        assert s.get(Project, empty.id) is empty


@pytest.mark.db
def test_text_key_insert_cannot_race_delete_check(rollback_db):
    from sqlalchemy import insert
    from sqlalchemy.exc import OperationalError
    from app.core.db import get_engine
    from app.mod07_setl.models import WeldGasBalance

    with session_scope() as s:
        p = project(s)
        assert D.impact(s, p.id, lock=True)['can_delete']
        with get_engine().connect() as other:
            other.execute(text("SET LOCAL lock_timeout = '100ms'"))
            with pytest.raises(OperationalError, match='lock timeout'):
                other.execute(insert(WeldGasBalance).values(kind='weld', warehouse_name=p.warehouse_name, amount=1))
            other.rollback()
        assert D.delete_project(s, p.id)['ok']


@pytest.mark.db
def test_empty_shell_without_warehouse_can_delete(rollback_db):
    with session_scope() as s:
        p = Project(name_full='__empty_shell_' + uuid4().hex, project_type='shell', warehouse_name=None)
        s.add(p)
        s.flush()
        assert D.impact(s, p.id)['can_delete']
        assert D.delete_project(s, p.id)['ok']
        assert s.get(Project, p.id) is None


@pytest.mark.db
def test_delete_api_requires_confirmation(rollback_db):
    from app.mod01_projects.router import delete_project

    with pytest.raises(MustReportError, match='确认删除'):
        delete_project(1, confirmed=False)
