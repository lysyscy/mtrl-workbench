"""机械费工作台的共用字段校验与带版本的记录读写。"""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import MustReportError
from app.core.money import QUANT, to_money
from app.mod01_projects import service as project_service
from app.mod06_proc.workbench_models import MechanicalWorkbenchRecord as Record


def money(value, *, nullable=True, nonnegative=True, precise=False):
    if value is None or value == '':
        if nullable:
            return None
        raise MustReportError('金额不能为空')
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        number = Decimal(str(value))
        if not number.is_finite() or abs(number) >= Decimal('10000000000000000'):
            raise InvalidOperation
        if nonnegative and number < 0:
            raise InvalidOperation
        if not precise and number != number.quantize(QUANT):
            raise InvalidOperation
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise MustReportError('请输入有效金额，最多两位小数') from exc
    return format(number, 'f') if precise else format(to_money(number), '.2f')


def warehouse(s, value):
    value = str(value or '').strip()
    if not value or value not in project_service.warehouse_index(s):
        raise MustReportError('项目尚未可靠对应仓库档案，请先明确项目映射')
    return value


def key(kind, *parts):
    return kind + ':' + json.dumps(parts, ensure_ascii=False, separators=(',', ':'))


def read(s, record_key, *, records=None):
    row = s.get(Record, record_key) if records is None else records.get(record_key)
    if not row:
        return {}, 0
    return (deepcopy(row.payload) if records is None else row.payload), row.revision


def write(s, record_key, payload, revision):
    """CAS covers another tab/device; no stale full-document overwrite."""
    revision = int(revision)
    if revision == 0:
        created = s.scalar(insert(Record).values(key=record_key, payload=deepcopy(payload), revision=1)
                           .on_conflict_do_nothing(index_elements=[Record.key]).returning(Record.revision))
        if created is None:
            raise MustReportError('数据已被其他操作修改，请刷新后重试')
    else:
        changed = s.execute(update(Record).where(Record.key == record_key, Record.revision == revision)
                            .values(payload=deepcopy(payload), revision=revision + 1, updated_at=datetime.now())
                            .execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise MustReportError('数据已被其他操作修改，请刷新后重试')
        s.expire_all()
    s.flush()
    return revision + 1
