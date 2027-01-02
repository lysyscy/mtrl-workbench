"""Local business snapshot for the owned frontend preview; never writes its source."""
from __future__ import annotations
import hashlib
import json
import re
from sqlalchemy import MetaData, Table, create_engine, inspect, literal, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

OMITTED = {'app_setting', 'app_setting_log', 'audit_log', 'run_record'}
LOCAL = {'localhost', '127.0.0.1', '::1'}
_PG_ARRAY_TEXT_CAST = re.compile(
    r"ARRAY\[((?:'(?:''|[^'])*'::character varying(?:::text)?(?:\s*,\s*)?)+)\](?:::text\[\])?"
)


def normalize_check_sqltext(sqltext: str | None) -> str | None:
    if not isinstance(sqltext, str):
        return sqltext
    return _PG_ARRAY_TEXT_CAST.sub(
        lambda m: 'ARRAY[' + re.sub(r'::character varying::text\b', '::character varying', m.group(1)) + ']::text[]',
        sqltext,
    )


def normalize_check_constraints(constraints: list[dict]) -> list[dict]:
    return [{**item, 'sqltext': normalize_check_sqltext(item.get('sqltext'))} for item in constraints]


def identifier(value):
    if not re.fullmatch(r'[a-z_][a-z0-9_]*', value):
        raise ValueError('Unsupported database identifier')
    return '"' + value + '"'


def projection(table):
    columns = []
    for column in table.columns:
        if table.name == 'user_account' and column.name in {'password', 'i8_user', 'i8_password'}:
            columns.append(literal('').label(column.name))
        elif table.name == 'user_account' and column.name == 'account':
            columns.append((literal('preview-source-') + table.c.id.cast(column.type)).label(column.name))
        elif table.name == 'user_account' and column.name == 'status':
            columns.append(literal('已停用').label(column.name))
        else:
            columns.append(column)
    return select(*columns).order_by(*table.primary_key.columns)


_EMPTY_SHA256 = hashlib.sha256(b'').hexdigest()


def _schema_columns_on(connection, schema: str) -> dict[str, list[str]]:
    rows = connection.execute(text('''
        SELECT table_name, column_name
        FROM information_schema.columns
        WHERE table_schema = :schema
        ORDER BY table_name, ordinal_position
    '''), {'schema': schema}).all()
    result: dict[str, list[str]] = {}
    for table_name, col_name in rows:
        if table_name != 'alembic_version':
            result.setdefault(table_name, []).append(col_name)
    return result


def _projection_sql(schema: str, table_name: str, columns: list[str]) -> str:
    exprs = []
    for col in columns:
        qcol = identifier(col)
        if table_name == 'user_account' and col in {'password', 'i8_user', 'i8_password'}:
            exprs.append(f"''::text AS {qcol}")
        elif table_name == 'user_account' and col == 'account':
            exprs.append(f"('preview-source-' || {identifier('id')}::text) AS {qcol}")
        elif table_name == 'user_account' and col == 'status':
            exprs.append(f"'已停用'::text AS {qcol}")
        else:
            exprs.append(qcol)
    return f"SELECT {', '.join(exprs)} FROM {identifier(schema)}.{identifier(table_name)}"


def _fingerprint_sql(connection, select_sql: str) -> tuple[int, str]:
    """Compute deterministic row count + SHA-256 multiset digest directly inside PostgreSQL."""
    sql = (
        'SELECT count(*), '
        f"coalesce(encode(sha256(convert_to(string_agg(h, E'\\n' ORDER BY h), 'UTF8')), 'hex'), '{_EMPTY_SHA256}') "
        f'FROM (SELECT md5(row_to_json(_fp)::text) AS h FROM ({select_sql}) AS _fp) AS _hashes'
    )
    count, digest = connection.exec_driver_sql(sql).one()
    return int(count), str(digest)


def fingerprint(connection, statement):
    compiled = statement.compile(dialect=connection.dialect, compile_kwargs={'literal_binds': True})
    return _fingerprint_sql(connection, str(compiled))


def _copy_table_binary_sql(source, target, select_sql: str, target_schema: str, table_name: str, columns: list[str]) -> None:
    cols_sql = ','.join(identifier(col) for col in columns)
    copy_out = f'COPY ({select_sql}) TO STDOUT (FORMAT BINARY)'
    copy_in = f'COPY {identifier(target_schema)}.{identifier(table_name)} ({cols_sql}) FROM STDIN (FORMAT BINARY)'
    src_raw = source.connection.driver_connection
    dst_raw = target.connection.driver_connection
    with src_raw.cursor() as src_cur, dst_raw.cursor() as dst_cur:
        with src_cur.copy(copy_out) as reader, dst_cur.copy(copy_in) as writer:
            for chunk in reader:
                writer.write(chunk)


def copy_snapshot(source, target, source_schema, target_schema):
    """Connections are caller-owned; source must already be a read-only RR snapshot."""
    if source.exec_driver_sql('SHOW transaction_read_only').scalar_one() != 'on':
        raise RuntimeError('Source transaction must be read only')
    if source.exec_driver_sql('SHOW transaction_isolation').scalar_one() not in {'repeatable read', 'serializable'}:
        raise RuntimeError('Source requires a consistent snapshot')
    if source is target or source_schema == target_schema:
        raise RuntimeError('Source and target must be isolated')
    si, ti = inspect(source), inspect(target)
    tables = set(si.get_table_names(schema=source_schema))
    if tables != set(ti.get_table_names(schema=target_schema)):
        raise RuntimeError('Source and preview table sets differ')
    def revision(c, schema):
        return c.exec_driver_sql(f'SELECT version_num FROM {identifier(schema)}.alembic_version').scalars().all()

    if revision(source, source_schema) != revision(target, target_schema):
        raise RuntimeError('Source and preview migrations differ')
    ordered = si.get_sorted_table_and_fkc_names(schema=source_schema)
    if any(name is None and keys for name, keys in ordered):
        raise RuntimeError('Cyclic foreign keys need a dedicated copy procedure')
    retained = tables - OMITTED - {'alembic_version'}
    for name in tables:
        if si.get_pk_constraint(name, schema=source_schema)['constrained_columns'] != ti.get_pk_constraint(name, schema=target_schema)['constrained_columns']:
            raise RuntimeError('Primary keys differ')
        if si.get_unique_constraints(name, schema=source_schema) != ti.get_unique_constraints(name, schema=target_schema):
            raise RuntimeError('Unique or check constraints differ')
        if normalize_check_constraints(si.get_check_constraints(name, schema=source_schema)) != normalize_check_constraints(ti.get_check_constraints(name, schema=target_schema)):
            raise RuntimeError('Unique or check constraints differ')
        def foreign_keys(inspector, schema, table):
            return [{**fk, 'referred_schema': 'self' if fk['referred_schema'] in {None, schema} else fk['referred_schema']} for fk in inspector.get_foreign_keys(table, schema=schema)]
        if foreign_keys(si, source_schema, name) != foreign_keys(ti, target_schema, name):
            raise RuntimeError('Foreign keys differ')
    for name in retained:
        for fk in si.get_foreign_keys(name, schema=source_schema):
            if fk['referred_schema'] not in {None, source_schema} or fk['referred_table'] not in retained:
                raise RuntimeError('Copy would leave an external or omitted foreign key')
    names = ','.join(f'{identifier(target_schema)}.{identifier(name)}' for name in sorted(tables - {'alembic_version'}))
    target.exec_driver_sql('TRUNCATE TABLE ' + names + ' RESTART IDENTITY')
    source_cols = _schema_columns_on(source, source_schema)
    target_cols = _schema_columns_on(target, target_schema)
    receipt = {'tables': {}, 'omitted': sorted(OMITTED), 'sequences': 0, 'columns': target_cols}
    for name in sorted(OMITTED):
        if name in target_cols:
            receipt['tables'][name] = {'rows': 0, 'sha256': _EMPTY_SHA256}
    for name, _ in ordered:
        if name not in retained:
            continue
        scols = source_cols.get(name, [])
        tcols = target_cols.get(name, [])
        if scols != tcols:
            raise RuntimeError('Copy column sets differ')
        self_fks = [fk for fk in si.get_foreign_keys(name, schema=source_schema) if fk['referred_table'] == name]
        select_sql = _projection_sql(source_schema, name, scols)
        expected = _fingerprint_sql(source, select_sql)
        if expected[0] == 0:
            receipt['tables'][name] = {'rows': 0, 'sha256': _EMPTY_SHA256}
            continue
        target_sql = f"SELECT {', '.join(identifier(c) for c in scols)} FROM {identifier(target_schema)}.{identifier(name)}"
        target.exec_driver_sql(f'ALTER TABLE {identifier(target_schema)}.{identifier(name)} DISABLE TRIGGER USER')
        try:
            if self_fks:
                st = Table(name, MetaData(), schema=source_schema, autoload_with=source, resolve_fks=False)
                tt = Table(name, MetaData(), schema=target_schema, autoload_with=target, resolve_fks=False)
                rows = source.execute(projection(st)).mappings()
                pending = [dict(row) for row in rows]
                inserted = set()
                while pending:
                    keys = {tuple(row[col] for col in fk['referred_columns']) for row in pending for fk in self_fks}
                    ready = [row for row in pending if all(any(row[col] is None for col in fk['constrained_columns']) or tuple(row[col] for col in fk['constrained_columns']) not in keys or tuple(row[col] for col in fk['constrained_columns']) in inserted for fk in self_fks)]
                    if not ready:
                        raise RuntimeError('Self-referential records cannot be safely ordered')
                    target.execute(tt.insert(), ready)
                    for row in ready:
                        for fk in self_fks:
                            inserted.add(tuple(row[col] for col in fk['referred_columns']))
                    ready_ids = {id(row) for row in ready}
                    pending = [row for row in pending if id(row) not in ready_ids]
            else:
                _copy_table_binary_sql(source, target, select_sql, target_schema, name, scols)
        finally:
            target.exec_driver_sql(f'ALTER TABLE {identifier(target_schema)}.{identifier(name)} ENABLE TRIGGER USER')
        actual = _fingerprint_sql(target, target_sql)
        if expected != actual:
            raise RuntimeError('Copied row count or content digest differs')
        receipt['tables'][name] = {'rows': actual[0], 'sha256': actual[1]}
    for sequence in si.get_sequence_names(schema=source_schema):
        if sequence not in ti.get_sequence_names(schema=target_schema):
            raise RuntimeError('Sequence missing from preview')
        value, called = source.exec_driver_sql(f'SELECT last_value,is_called FROM {identifier(source_schema)}.{identifier(sequence)}').one()
        if sequence == 'audit_log_id_seq':
            cur_val, cur_called = target.exec_driver_sql(f'SELECT last_value,is_called FROM {identifier(target_schema)}.{identifier(sequence)}').one()
            if cur_val > value or (cur_val == value and cur_called and not called):
                value, called = cur_val, cur_called
        target.execute(text('SELECT setval(CAST(:name AS regclass), :value, :called)'), {'name': f'{target_schema}.{sequence}', 'value': value, 'called': called})
        receipt['sequences'] += 1
    target.exec_driver_sql('SET CONSTRAINTS ALL IMMEDIATE')
    from app import core_bindings, domain_bindings, project_lifecycle_bindings
    core_bindings.register_all()
    project_lifecycle_bindings.register_all()
    domain_bindings.register_all()
    from app.mod05_flow.service import build_ledger
    with Session(bind=source, join_transaction_mode='rollback_only') as left, Session(bind=target, join_transaction_mode='rollback_only') as right:
        projects = source.exec_driver_sql(f"SELECT id FROM {identifier(source_schema)}.project WHERE project_type <> 'shell' ORDER BY id").scalars().all()
        digest = hashlib.sha256()
        for project in projects:
            before, after = build_ledger(left, project_id=project), build_ledger(right, project_id=project)
            if before != after:
                raise RuntimeError('Copied ledger rows or amounts differ')
            digest.update(json.dumps(before, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8'))
        receipt['ledger_projects_verified'] = len(projects)
        receipt['ledger_sha256'] = digest.hexdigest()
    return receipt


def clone_from_source(source_url, target_url, target_schema):
    origin, destination = make_url(source_url), make_url(target_url)
    if origin.host not in LOCAL or destination.host not in LOCAL or origin.database == destination.database:
        raise RuntimeError('Copy requires separate local source and test databases')
    source_engine = create_engine(source_url, isolation_level='REPEATABLE READ', hide_parameters=True)
    target_engine = create_engine(target_url, connect_args={'options': f'-c search_path={target_schema}'}, hide_parameters=True)
    try:
        with source_engine.connect() as source, source.begin(), target_engine.begin() as target:
            source.exec_driver_sql('SET TRANSACTION READ ONLY')
            if source.exec_driver_sql('SELECT current_database()').scalar_one() != origin.database or target.exec_driver_sql('SELECT current_database()').scalar_one() != destination.database:
                raise RuntimeError('Actual database identity differs')
            if target.exec_driver_sql('SHOW search_path').scalar_one() != target_schema:
                raise RuntimeError('Preview search path differs')
            receipt = copy_snapshot(source, target, 'public', target_schema)
        from tools.dev.workspace_paths import output
        output('preview-copy-verification.json', kind='logs').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
        return receipt
    except Exception as error:
        detail = str(error) if type(error) is RuntimeError else type(error).__name__
        raise RuntimeError(f'隔离复制未完成：{detail}；源库未写入') from None
    finally:
        source_engine.dispose()
        target_engine.dispose()


def restrict_copy_preview(app, *, full_app=False, browser_notice_check=None, preview_account=''):
    from contextlib import nullcontext
    from fastapi.responses import JSONResponse
    reads = {'/healthz', '/app', '/login', '/api/m15/users', '/api/m01/projects',
             '/api/m05/ledger', '/api/m05/ledger/export', '/api/m05/debt', '/api/m05/debt/export', '/api/m05/stats', '/api/m05/flows'}
    writes = {'/m15/login', '/api/m15/logout', '/api/m05/history/save', '/api/m05/history/delete', '/api/m05/ledger/remark'}

    from collections import deque
    from fastapi import Request
    from tools.dev.frontend_preview_browser_check import approved_notice_context

    async def permits(request):
        path = request.url.path
        if full_app:
            # Full local business routes; live browser checks require a separately approved scope.
            external = path in {'/api/m11/fetch', '/api/m11/auto-link-preview', '/api/m11/auto-link',
                '/api/m07/fetch', '/api/m08/fetch', '/api/m06/workbench/i8-fetch',
                '/api/m03/notices/warehouse-check'}
            external = external or path == '/api/m03/notices/fetch-jobs' or (
                request.method not in {'GET', 'HEAD'} and path.startswith('/api/m03/print-batches/'))
            external = external or path.startswith('/api/m02/') and not (
                request.method in {'GET','HEAD'} and path in {'/api/m02/config','/api/m02/fetch/records','/api/m02/browser/state'})
            allowed = not external
            if browser_notice_check is not None:
                if external:
                    allowed = await browser_notice_check.allows(request, preview_account=preview_account)
                elif request.method not in {'GET', 'HEAD'}:
                    allowed = request.method == 'POST' and (
                        path in {'/m15/login', '/api/m15/logout'} or
                        re.fullmatch(r'/api/m03/notices/fetch-jobs/[0-9]+/ack', path) is not None)
        else:
            allowed = request.method in {'GET', 'HEAD'} and (path in reads or path.startswith(('/preview/', '/static/')))
            allowed = allowed or request.method == 'POST' and path in writes
        return allowed

    class LocalOnly:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope['type'] != 'http':
                await self.app(scope, receive, send)
                return

            # Replay only messages read by the notice check, then resume the live stream.
            buffered = deque()

            async def record():
                message = await receive()
                buffered.append(message)
                return message

            async def replay():
                return buffered.popleft() if buffered else await receive()

            request = Request(scope, record)
            if not await permits(request):
                reason = '此副本未授权外部动作。' if full_app else '隔离预览仅开放台账本地操作。'
                response = JSONResponse(status_code=403, content={'ok': False, 'message': reason})
                await response(scope, receive, send)
                return
            scoped_notice = (full_app and browser_notice_check is not None and
                             request.method == 'POST' and request.url.path == '/api/m03/notices/fetch-jobs')
            with approved_notice_context(browser_notice_check) if scoped_notice else nullcontext():
                await self.app(scope, replay if buffered else receive, send)

    app.add_middleware(LocalOnly)
    return app


def head_migration() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from tools.dev.workspace_paths import ROOT

    config = Config(str(ROOT / 'backend/alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'backend/alembic'))
    script = ScriptDirectory.from_config(config)
    heads = script.get_heads()
    if len(heads) != 1:
        raise RuntimeError('Migration chain must have a single head')
    return heads[0]


def source_revision(source_url):
    """Inspect the read-only source before preparing a compatible target."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from tools.dev.workspace_paths import ROOT
    engine = create_engine(source_url, isolation_level='REPEATABLE READ', hide_parameters=True)
    try:
        with engine.connect() as connection, connection.begin():
            connection.exec_driver_sql('SET TRANSACTION READ ONLY')
            if connection.exec_driver_sql('SELECT current_database()').scalar_one() != make_url(source_url).database:
                raise RuntimeError('Source database identity differs')
            revision = connection.exec_driver_sql('SELECT version_num FROM public.alembic_version').scalar_one()
        config = Config(str(ROOT / 'backend/alembic.ini'))
        config.set_main_option('script_location', str(ROOT / 'backend/alembic'))
        script = ScriptDirectory.from_config(config)
        heads = script.get_heads()
        if len(heads) != 1 or revision not in {node.revision for node in script.iterate_revisions(heads[0], 'base')}:
            raise RuntimeError('Source migration is unknown or not on the current single migration chain')
        return revision
    finally:
        engine.dispose()


def schema_columns(url, schema):
    """Capture existing table columns so additive migrations compare original facts."""
    engine = create_engine(url, connect_args={'options': f'-c search_path={schema}'}, hide_parameters=True)
    try:
        with engine.connect() as connection, connection.begin():
            connection.exec_driver_sql('SET TRANSACTION READ ONLY')
            if connection.exec_driver_sql('SELECT current_schema()').scalar_one() != schema:
                raise RuntimeError('Column schema differs')
            return _schema_columns_on(connection, schema)
    finally:
        engine.dispose()


def schema_fingerprints(url, schema, *, tables=None, columns=None):
    """Private content digests, never business values; compare target migration preservation."""
    engine = create_engine(url, connect_args={'options': f'-c search_path={schema}'}, hide_parameters=True)
    try:
        with engine.connect() as connection, connection.begin():
            connection.exec_driver_sql('SET TRANSACTION READ ONLY')
            if connection.exec_driver_sql('SELECT current_schema()').scalar_one() != schema:
                raise RuntimeError('Fingerprint schema differs')
            all_cols = columns if columns is not None else _schema_columns_on(connection, schema)
            names = tables if tables is not None else sorted(all_cols)
            result = {}
            for name in sorted(names):
                col_names = all_cols[name]
                cols_sql = ','.join(identifier(col) for col in col_names)
                count, digest = _fingerprint_sql(
                    connection, f'SELECT {cols_sql} FROM {identifier(schema)}.{identifier(name)}'
                )
                result[name] = {'rows': count, 'sha256': digest}
            return result
    finally:
        engine.dispose()


_UPGRADE_DROPPED_TABLES: dict[str, set[str]] = {
    'jcundo261202': {'jc_import_undo'},
    'auditlog261223': {'operation_history'},
    'retirelegacy261225': {'analysis_big_project'},
}
_UPGRADE_MIGRATED_TABLES: dict[str, set[str]] = {
    'retirelegacy261225': {'mechanical_workbench_record'},
}


def upgrade_table_expectations(from_revision: str, to_revision: str = 'head') -> tuple[set[str], set[str]]:
    """Return (dropped_tables, migrated_tables) declared for revisions traversed in (from_revision, to_revision]."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from tools.dev.workspace_paths import ROOT

    config = Config(str(ROOT / 'backend/alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'backend/alembic'))
    script = ScriptDirectory.from_config(config)
    target = script.get_current_head() if to_revision == 'head' else to_revision
    if not target or from_revision == target:
        return set(), set()
    traversed = {node.revision for node in script.iterate_revisions(target, from_revision)}
    dropped = {table for rev in traversed for table in _UPGRADE_DROPPED_TABLES.get(rev, ())}
    migrated = {table for rev in traversed for table in _UPGRADE_MIGRATED_TABLES.get(rev, ())}
    return dropped, migrated


def assert_upgrade_preserved(url: str, schema: str, *, before: dict, columns: dict, from_revision: str, to_revision: str = 'head') -> dict:
    dropped, migrated = upgrade_table_expectations(from_revision, to_revision)
    after_columns = schema_columns(url, schema)
    still_present = sorted(dropped & set(after_columns))
    if still_present:
        raise RuntimeError(f'预期退役表未删除: {", ".join(still_present)}')
    preserved_tables = sorted(set(before) - dropped - migrated)
    after = schema_fingerprints(url, schema, tables=preserved_tables, columns=columns)
    expected = {name: before[name] for name in preserved_tables}
    return {'preserved': expected == after, 'expected': expected, 'after': after}
