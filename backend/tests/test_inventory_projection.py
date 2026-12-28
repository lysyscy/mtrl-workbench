"""库存瘦读与完整ORM等价、原单入库金额及固定查询数；仅测试库事务回滚。"""

import pytest
pytestmark = pytest.mark.db
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal as D

from sqlalchemy import event

import app.models_registry  # noqa: F401
from app.core.db import session_scope
from app.mod07_setl import extract, inventory_extract
from app.mod08_inv import repository as R, router, service
from app.mod08_inv.models import InvDetail, InvAdjustment


@contextmanager
def selects(s):
    statements = []
    conn = s.connection()

    def record(conn, cursor, stmt, parameters, context, many):
        if stmt.lstrip().upper().startswith('SELECT'):
            statements.append(stmt)

    event.listen(conn, 'before_cursor_execute', record)
    try:
        yield statements
    finally:
        event.remove(conn, 'before_cursor_execute', record)


def seed(s):
    bind = s.get_bind()
    assert getattr(bind, 'engine', bind).url.database == 'mtrl_workbench_test'
    rows = [InvDetail(ym=ym, warehouse_name='__314__', direction=direction,
                      material_name=name, material_property='辅材', amount=D(amount),
                      qty=D('1.23'), price_excl=D('10.13'), tax_total=D('999.99'),
                      doc_no=f'__314_{i}__', seq='1', raw={'source': [None, 0, '原单']})
            for i, (ym, direction, name, amount) in enumerate([
                ('2025-11', '入库', '焊条', '10.13'),
                ('2026-01', '出库', '焊丝', '800.01'),
                ('2026-01', '入库', '氧气', '0.00'),
                ('2026-01', '入库', '氧气瓶', '900.99'),
                ('2026-01', '入库', '焊丝', '20.17'),
            ])]
    s.add_all(rows)
    s.flush()
    s.add(InvAdjustment(row_id=rows[0].id, before_amount=D('10.13'), amount=D('0.00'),
                        remark='调整到零', operator='测试人', changed_at=datetime(2026, 10, 12, 9, 8)))
    s.flush()
    return [r.id for r in rows]


def test_rows_api_and_orm_consumers_keep_values_and_query_count(monkeypatch):
    with session_scope() as s:
        ids = seed(s)
        adjs = R.adjustments(s)
        original = [R.to_row(d, adjs.get(d.id)) for d in R.list_details(s)]
        s.expunge_all()
        with selects(s) as queries:
            rows = service.load_rows(s)
        assert rows == original
        assert len(queries) == 2
        detail_sql = next(q for q in queries if 'FROM inv_detail' in q)
        assert 'inv_detail.raw' not in detail_sql and 'inv_detail.created_at' not in detail_sql
        assert not any(isinstance(obj, InvDetail) for obj in s.identity_map.values())
        adjusted = next(r for r in rows if r['id'] == ids[0])
        assert adjusted['amount'] == D('10.13') and adjusted['adj_amount'] == D('0.00')
        assert adjusted['adj_at'] == '2026-10-12 09:08'
        assert 'adj_amount' not in next(r for r in rows if r['id'] == ids[2])
        with selects(s) as queries:
            unadjusted = R.load_rows(s, ym='2026-01', adjs={})
        assert len(queries) == 1 and all(r['ym'] == '2026-01' for r in unadjusted)
        assert all('adj_amount' not in r for r in unadjusted)

        @contextmanager
        def same_session():
            yield s

        monkeypatch.setattr(router, 'session_scope', same_session)
        with selects(s) as queries:
            actual = router.api_inventory()
        assert len(queries) == 3
        monkeypatch.setattr(router, 'load_rows', lambda session, **kw: original)
        assert actual == router.api_inventory()  # 包含全量count/projects/分类/调整清单与行序。

        # 真正需要ORM/raw的出口仍可读；写调整与抓取刷新保持原单、调整单分离。
        detail = next(d for d in service.load_original_details(s) if d.id == ids[0])
        assert detail.raw == {'source': [None, 0, '原单']}
        R.save_adjustment(s, row_id=detail.id, new_amount='30.29', remark='复核', operator='测试人')
        R.upsert_details(s, ym='2025-11', warehouse='__314__', rows=[{
            'ym': '2025-11', 'warehouse_name': '__314__', 'doc_no': detail.doc_no,
            'seq': '1', 'amount': D('11.19')}])
        s.expire_all()
        changed = next(r for r in R.load_rows(s) if r['id'] == ids[0])
        assert changed['amount'] == D('11.19') and changed['adj_amount'] == D('30.29')
        saved_detail = s.get(InvDetail, ids[0])
        assert saved_detail is not None and saved_detail.raw == {'source': [None, 0, '原单']}
        R.clear_adjustment(s, row_id=ids[0])
        assert 'adj_amount' not in next(r for r in R.load_rows(s) if r['id'] == ids[0])
        s.rollback()


def test_inventory_period_keeps_global_projects_and_scopes_adjustments(rollback_db):
    with session_scope() as s:
        seed(s)
        s.add(InvDetail(ym='2026-02', warehouse_name='仅二月'))
    full = router.api_inventory()
    for period, first, last in [('2025', '2025-01', '2025-12'), ('2025-11..2026-01', '2025-11', '2026-01'),
                                ('2026-01~2026-02', '2026-01', '2026-02'), ('2000-01', '2000-01', '2000-01')]:
        data = router.api_inventory(period)
        expected = [r for r in full['rows'] if first <= r['ym'] <= last]
        ids = {r['id'] for r in expected}
        assert data == {**full, 'rows': expected, 'count': len(ids),
                        'adjustments': [a for a in full['adjustments'] if a['row_id'] in ids]}
    assert router.api_inventory('all') == full == router.api_inventory('')


def test_original_inbound_four_fields_excludes_outbound_adjustment_and_tax():
    with session_scope() as s:
        seed(s)
        original = [dict(resource_name=d.material_name, warehouse=d.warehouse_name,
                         ym=d.ym, **{'in': d.amount})
                    for d in R.list_details(s) if d.direction == '入库']
        with selects(s) as queries:
            amounts = inventory_extract.load_amounts(s)
        assert amounts == extract.extract_amounts(original)
        assert amounts['焊材']['__314__'] == {'2025-11': D('10.13'), '2026-01': D('20.17')}
        assert amounts['气体']['__314__'] == {'2026-01': D('0.00')}
        assert len(queries) == 2
        sql = next(q for q in queries if 'FROM inv_detail' in q)
        assert sql.split('FROM')[0].count('inv_detail.') == 4
        assert 'inv_detail.raw' not in sql and 'inv_adjustment' not in sql
        assert 'WHERE inv_detail.direction =' in sql
        annual = inventory_extract.annual_grid(amounts, '焊材', warehouses=['__314__'], year='2025')
        assert annual['rows'][0]['cells'] == [None] * 11 + [D('0.00')]
        s.rollback()


def test_process_projection_preserves_inventory_order_amounts_and_adjustment_trace(rollback_db):
    with session_scope() as s:
        ids = seed(s)
        original = R.load_rows(s)
        keys = {"id", "ym", "warehouse", "doc_no", "seq", "direction", "material", "material_property", "amount",
                "adj_amount", "adj_remark", "adj_operator", "adj_at"}
        expected = [{key: value for key, value in row.items() if key in keys} for row in original]
        s.expunge_all()
        with selects(s) as queries:
            rows = service.load_process_rows(s)
        assert rows == expected
        assert [row["id"] for row in rows] == sorted(row["id"] for row in rows)
        assert len(queries) == 3
        detail_sql = next(query for query in queries if "FROM inv_detail" in query)
        assert detail_sql.split("FROM")[0].count("inv_detail.") == 9
        assert not any(isinstance(obj, InvDetail) for obj in s.identity_map.values())
        adjusted = next(row for row in rows if row["id"] == ids[0])
        assert adjusted == {"id": ids[0], "ym": "2025-11", "warehouse": "__314__", "doc_no": "__314_0__",
                            "seq": "1", "direction": "入库", "material": "焊条", "material_property": "辅材",
                            "amount": D("10.13"), "adj_amount": D("0.00"), "adj_remark": "调整到零",
                            "adj_operator": "测试人", "adj_at": "2026-10-12 09:08"}
        zero = next(row for row in rows if row["id"] == ids[2])
        assert zero["amount"] == D("0.00") and "adj_amount" not in zero


def test_grouped_process_rows_bind_75000_ids_and_keep_adjusted_detail(rollback_db, monkeypatch):
    with session_scope() as s:
        ids = seed(s)
        adjusted = R.adjustments(s)
        expected = next(row for row in R.load_process_rows(s) if row["id"] == ids[0])
        adjusted.update(dict.fromkeys(range(-74_999, 0), adjusted[ids[0]]))
        monkeypatch.setattr(R, "adjustments", lambda _: adjusted)
        bind_counts = []

        @event.listens_for(s, "do_orm_execute")
        def count_parameters(execution):
            compiled = execution.statement.compile(dialect=s.get_bind().dialect,
                                                   compile_kwargs={"render_postcompile": True})
            bind_counts.append(len(compiled.params))
            assert bind_counts[-1] <= 4

        rows = R.load_process_rows(s, group_unadjusted=True)
        assert len(bind_counts) == 3
        assert [row for row in rows if row.get("id") == ids[0]] == [expected]
        totals = [(row["ym"], row["direction"], row["material_property"], row["amount"])
                  for row in rows if "id" not in row and row["warehouse"] == "__314__"]
        assert sorted(totals) == [("2026-01", "入库", "辅材", D("921.16")),
                                  ("2026-01", "出库", "辅材", D("800.01"))]
