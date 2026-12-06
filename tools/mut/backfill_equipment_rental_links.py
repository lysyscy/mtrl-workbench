"""为历史未关联租赁行在设备分布补建档案，并按单价×20补填缺失原值。默认只核对，显式 --apply 才写入。"""
import argparse
import json
from pathlib import Path
import re
import sys

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

from app.core.config import ENV_FILE, Settings  # noqa: E402
from app.mod16_equipment.backfill import backfill_rental_links  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-env', type=Path, default=ENV_FILE)
    parser.add_argument('--test-db', action='store_true', help='连接 TEST_DATABASE_URL（用于可丢弃预览或测试库）')
    parser.add_argument('--schema', default='', help='显式限定 PostgreSQL search_path（仅允许标识符）')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if args.schema and not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', args.schema):
        print('schema 名称无效', file=sys.stderr)
        return 1
    try:
        settings = Settings(_env_file=args.source_env.resolve(strict=True))
        url = settings.test_database_url if args.test_db else settings.database_url
        if not url:
            raise ValueError('缺少目标数据库连接串')
        connect_args = {'options': f'-c search_path={args.schema}'} if args.schema else {}
        db_engine = create_engine(url, connect_args=connect_args)
        try:
            with db_engine.begin() as conn:
                if args.schema:
                    actual = conn.execute(text('SELECT current_schema()')).scalar_one()
                    if actual != args.schema:
                        raise ValueError(f'schema 隔离未生效: {actual}')
                if not args.apply:
                    conn.execute(text('SET TRANSACTION READ ONLY'))
                result = backfill_rental_links(conn, apply=args.apply)
        finally:
            db_engine.dispose()
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
