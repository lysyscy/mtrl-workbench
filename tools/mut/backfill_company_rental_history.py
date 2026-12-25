"""导入核定的工程公司内租历史月值。默认只核对，显式 --apply 才写入。"""
import argparse
import json
from decimal import Decimal
from pathlib import Path
import re
import sys

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'backend' / 'pyproject.toml').is_file())
sys.path.insert(0, str(ROOT / 'backend'))

from app.core.config import ENV_FILE, Settings  # noqa: E402
from app.mod01_projects import service as projects  # noqa: E402
from app.mod06_proc.company_rental import COMPANY_RENTAL_CUTOFF  # noqa: E402
from app.mod06_proc.models import ProcCompanyRentalHistory  # noqa: E402
from app.mod16_equipment import service as equipment  # noqa: E402


class Entry(BaseModel):
    model_config = ConfigDict(extra='forbid')

    project_id: int = Field(strict=True, gt=0)
    ym: str
    amount: Decimal = Field(ge=0, max_digits=18, decimal_places=2)
    audit_batch: str = Field(min_length=1, max_length=64)
    source_ref: str | None = None
    note: str | None = None

    @field_validator('ym')
    @classmethod
    def before_cutoff(cls, value: str) -> str:
        if not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', value) or value >= COMPANY_RENTAL_CUTOFF:
            raise ValueError(f'月份须为 YYYY-MM 且早于 {COMPANY_RENTAL_CUTOFF}')
        return value


def read_entries(path: Path) -> dict[tuple[int, str], Entry]:
    data = json.loads(path.read_text(encoding='utf-8'), parse_float=Decimal)
    if not isinstance(data, list) or not data:
        raise ValueError('输入须为非空 JSON 数组')
    entries = {}
    for item in data:
        entry = Entry.model_validate(item)
        key = entry.project_id, entry.ym
        if key in entries:
            raise ValueError(f'输入含重复项目月份 {key}')
        entries[key] = entry
    return entries


def reconcile(db: Session, entries: dict[tuple[int, str], Entry], *, apply: bool) -> dict:
    if apply:
        equipment.lock_ledger(db)
    else:
        db.execute(text('SET TRANSACTION READ ONLY'))
    project_ids = {project_id for project_id, _ in entries}
    missing = sorted(project_ids - {project.id for project in projects.all_projects(db)})
    if missing:
        raise ValueError(f'找不到项目 ID {missing}')
    existing = {(row.project_id, row.ym): row.amount for row in db.scalars(
        select(ProcCompanyRentalHistory).where(ProcCompanyRentalHistory.project_id.in_(project_ids)))}
    conflicts = [f'{key}: 已有 {existing[key]:.2f}，输入 {entry.amount:.2f}'
                 for key, entry in entries.items() if key in existing and existing[key] != entry.amount]
    if conflicts:
        raise ValueError('金额冲突，整批未写入。请先核实并处理差异。\n' + '\n'.join(conflicts))
    new = [entry for key, entry in entries.items() if key not in existing]
    if apply:
        db.add_all(ProcCompanyRentalHistory(**entry.model_dump()) for entry in new)
    return {'mode': 'apply' if apply else 'dry-run', 'new': len(new), 'unchanged': len(entries) - len(new),
            'total': format(sum((entry.amount for entry in entries.values()), Decimal(0)), '.2f')}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--source-env', type=Path, default=ENV_FILE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    try:
        entries = read_entries(args.input)
        database_url = Settings(_env_file=args.source_env.resolve(strict=True)).database_url
        if not database_url:
            raise ValueError('缺少 DATABASE_URL')
        db_engine = create_engine(database_url)
        try:
            with Session(db_engine) as session, session.begin():
                result = reconcile(session, entries, apply=args.apply)
        finally:
            db_engine.dispose()
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
