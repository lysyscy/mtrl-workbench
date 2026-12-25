"""Apply the approved equipment reconciliation or restore its original rows."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import Connection, make_url

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'backend' / 'pyproject.toml').is_file())
sys.path.insert(0, str(ROOT / 'backend'))

from app.mod16_equipment.reconcile import demand, journal_text, reconcile, undo  # noqa: E402


def target_identity(db: Connection, expected_database: str, expected_schema: str) -> dict:
    found = db.execute(text("""
        SELECT current_database() AS database, current_schema() AS schema,
               inet_server_addr()::text AS address, inet_server_port() AS port,
               (SELECT oid FROM pg_database WHERE datname = current_database()) AS oid
    """)).mappings().one()
    demand(found['database'] == expected_database and found['schema'] == expected_schema, '数据库或 schema 与显式目标不符')
    return dict(found)


def save_journal(path: Path | None, content: str) -> Path:
    output = (path.open('x', encoding='utf-8') if path else
              NamedTemporaryFile(mode='w', encoding='utf-8', prefix='m16-reconcile-undo-', suffix='.json', delete=False))
    with output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())
        return Path(output.name).resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, help='核对 DATABASE_URL 实际连接到的数据库名')
    parser.add_argument('--schema', default='public', help='核对当前 PostgreSQL schema')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--rollback', type=Path, metavar='UNDO_JSON')
    parser.add_argument('--undo-file', type=Path, help='--apply 生成的撤销文件路径，默认写到系统临时目录')
    args = parser.parse_args()
    if args.undo_file and not args.apply:
        parser.error('--undo-file 只能用于 --apply')
    if args.undo_file and args.undo_file.exists():
        parser.error('撤销文件已存在')

    try:
        url = make_url(os.environ.get('DATABASE_URL', ''))
    except SQLAlchemyError:
        parser.error('请显式设置 DATABASE_URL')
    if url.get_backend_name() != 'postgresql' or url.database != args.database or url.query:
        parser.error('DATABASE_URL 必须指向显式指定的 PostgreSQL 数据库')
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as db:
            if not args.apply and not args.rollback:
                db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
            identity = target_identity(db, args.database, args.schema)
            if args.rollback:
                journal = json.loads(args.rollback.read_text(encoding='utf-8'))
                demand(journal['identity'] == identity, '撤销文件与目标库不符')
                result = {'mode': 'rollback', 'reverted_mutations': undo(db, journal)}
            else:
                result, changes, checks = reconcile(db, apply=args.apply)
                result['mode'] = 'apply' if args.apply else 'dry-run'
                if changes or (args.apply and any(not valid for valid in checks.values())):
                    result['undo_file'] = str(save_journal(args.undo_file, journal_text(changes, checks, identity)))
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, TypeError, KeyError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        print(f'数据库操作失败（{type(exc).__name__}）', file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
