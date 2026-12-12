"""Complete comparison facts, in a PostgreSQL read-only snapshot."""
from datetime import datetime
from hashlib import sha256
import json
from zoneinfo import ZoneInfo
from app import payment_enrichment_registry as JC

def database_fingerprint(engine):
    url = engine.url
    identity = [url.drivername, url.host, url.port, url.database]
    return sha256(json.dumps(identity).encode()).hexdigest()


def capture():
    from app.core.db import get_engine
    from app.core.money import sum_money
    from sqlalchemy import inspect, text

    engine = get_engine()
    if engine.dialect.name != 'postgresql':
        raise ValueError('实时快照仅使用工作台PostgreSQL只读事务；测试请提供离线快照')
    with engine.connect().execution_options(isolation_level='REPEATABLE READ') as conn:
        with conn.begin():
            conn.exec_driver_sql('SET TRANSACTION READ ONLY')
            assert conn.exec_driver_sql('SHOW transaction_read_only').scalar_one() == 'on'
            columns = {c['name'] for c in inspect(conn).get_columns('payment_notice')}
            method = 'planned_pay_method' if 'planned_pay_method' in columns else "'' AS planned_pay_method"
            exclude_src = 'exclude_source' if 'exclude_source' in columns else "'' AS exclude_source"
            jc_sup = 'jc_supplier' if 'jc_supplier' in columns else "'' AS jc_supplier"
            bill_name_expr = (
                "CASE WHEN strpos(fields::text, '\\u0000') > 0 OR strpos(fields::text, '\\ud') > 0 "
                "OR strpos(fields::text, '\\uD') > 0 THEN fields "
                "ELSE json_build_object('BillName', fields->'BillName') END AS fields_bill_name"
                if 'fields' in columns else "NULL AS fields_bill_name"
            )
            notices = [dict(r) for r in conn.execute(text(
                'SELECT id, bill_no, ownership_id, project_name, payee, amount_approved, '
                f'approve_status, excluded, {exclude_src}, i8_revoked, fetched_at, {method}, {jc_sup}, {bill_name_expr} '
                'FROM payment_notice ORDER BY id')).mappings()]
            flows = {}
            for r in conn.execute(text('SELECT notice_id,amount,pay_date FROM payment_flow '
                                       "WHERE status='effective' ORDER BY pay_date,id")).mappings():
                flows.setdefault(r['notice_id'], []).append({'amount': str(r['amount']), 'pay_date': r['pay_date']})
            projects = [dict(r) for r in conn.execute(text(
                'SELECT id, disp, warehouse_name, name_full, match_keywords, status, project_type FROM project ORDER BY id'
            )).mappings()]
            contracts = JC.plan_audit_contexts(conn)
            for n in notices:
                raw_fields = n.pop('fields_bill_name', None)
                n['bill_name'] = str((raw_fields or {}).get('BillName') or '').strip() if isinstance(raw_fields, dict) else ''
                n['jc_contract'] = contracts.get(n['id'])
                n['approved'] = str(n.pop('amount_approved'))
                n['payments'] = flows.get(n['id'], [])
                n['paid'] = str(sum_money(f['amount'] for f in n['payments']))
                n['fetched_at'] = n['fetched_at'].isoformat() if n['fetched_at'] else None
    return {
        'schema': 1, 'captured_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        'scope': '全部月份通知书（含剔除/撤单）及全部生效付款流水；不访问i8',
        'complete': True, 'database_fingerprint': database_fingerprint(engine),
        'method_column_available': 'planned_pay_method' in columns,
        'notices': notices, 'projects': projects,
    }
