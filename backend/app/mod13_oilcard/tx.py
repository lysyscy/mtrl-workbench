"""油卡域共用的事务锁、版本校验与账务输入解析。"""
from datetime import date, timedelta
from decimal import Decimal
import re

from sqlalchemy import text

from app.core.errors import DataConflictError, MustReportError
from app.core.money import amount_text, to_money
from .models import OilAccount

DELIVERY_LEASE = timedelta(minutes=3)


def lock_domain(session):
    # 档案量小，串行校验主副卡关系，避免交叉修改形成非法关联。
    session.execute(text('SELECT pg_advisory_xact_lock(453, 13)'))


def get_locked(session, model, key):
    row = session.get(model, key, with_for_update=True, populate_existing=True)
    if row is None:
        raise MustReportError('这条油卡档案已不存在，请重读核对。')
    return row


def check_version(row, version):
    if row.version != version:
        raise DataConflictError('这条档案已被修改，请重读核对后再保存。')


def parse_amount(raw):
    try:
        result = to_money(amount_text(raw))
        if abs(result) >= Decimal('10000000000000000'):
            raise ValueError()
        return result
    except (ValueError, ArithmeticError) as exc:
        raise MustReportError('请填写有效金额，最多16位整数和两位小数。') from exc


def parse_date(raw):
    # 原文保持；无法明确识别的日期/文字/空白都不摊入某个核算月。
    try:
        return date.fromisoformat(raw) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw) else None
    except ValueError:
        return None


def resolve_attribution(session, values, row=None):
    if row is not None and (row.project_id, row.account_id) == (values['project_id'], values['account_id']):
        return {'project_id': row.project_id, 'account_id': row.account_id, 'card_id': row.card_id}
    account = get_locked(session, OilAccount, values['account_id'])
    if account.project_id != values['project_id']:
        raise MustReportError('项目与用卡账户不对应，请重新选择账户后一起保存。')
    return {'project_id': account.project_id, 'account_id': account.id, 'card_id': account.card_id}
