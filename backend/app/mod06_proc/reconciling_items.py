"""挂项的版本写入、销账流水与历史记录转换。"""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import re
from uuid import uuid4

from app.core.errors import MustReportError
from app.core.identity import current_operator
from app.core.money import ZERO
from app.mod06_proc import mech_reconciliation as recon
from app.mod06_proc.workbench_records import key, money, read, warehouse, write


def reverse_amount(amount):
    return recon.difference(ZERO, amount)


def reverse_item_amounts(item):
    # 外部约束: 生产存量和旧版应用共用原符号，库内挂项与销账流水沿用原方向。
    result = {**item, 'original_amount': reverse_amount(item['original_amount'])}
    if 'clearings' in item:
        result['clearings'] = [{**entry, 'amount': reverse_amount(entry['amount'])} for entry in item['clearings']]
    return result


def legacy_item(record_type, data):
    if not data or data.get('withdrawn') or data.get('migrated_to'):
        return None
    if record_type == 'reconciling-item':
        return reverse_item_amounts(data)
    wh = data['warehouse']
    if record_type == 'ignore':
        amount = data.get('amount', '0.00')
        if Decimal(amount) == 0:
            return None
        relation = data['relation']
        return {'id': f'legacy-ignore:{wh}:{relation}', 'kind': 'permanent', 'warehouse': wh,
                'relation': relation, 'origin_month': '', 'original_amount': reverse_amount(amount),
                'note': '历史存量忽略', 'legacy_kind': 'ignore'}
    return {'id': 'legacy-matter:' + data['id'], 'kind': 'clue', 'warehouse': wh, 'relation': 'report',
            'origin_month': data.get('origin_month', ''), 'original_amount': None, 'note': data['text'],
            'completed': data.get('completed', False), 'metadata': data.get('metadata', {}),
            'legacy_kind': 'matter'}


def grouped_items(records, as_of):
    result = defaultdict(list)
    for record in records.values():
        record_type = record.key.partition(':')[0]
        if record_type in ('reconciling-item', 'ignore', 'matter'):
            item = legacy_item(record_type, record.payload)
            if item:
                result[item['warehouse']].append(recon.item_state({**item, 'revision': record.revision}, as_of))
    return result


def item_record(item_id):
    if item_id.startswith('legacy-ignore:'):
        wh, _, relation = item_id.removeprefix('legacy-ignore:').rpartition(':')
        return 'ignore', key('ignore', wh, relation)
    if item_id.startswith('legacy-matter:'):
        return 'matter', key('matter', item_id.removeprefix('legacy-matter:'))
    return 'reconciling-item', key('reconciling-item', item_id)


def expected_revision(data):
    revision = data.get('revision')
    if type(revision) is not int or revision < 0:
        raise MustReportError('须提供当前记录版本，请刷新后重试')
    return revision


def note_text(value):
    if not isinstance(value, str) or not value.strip():
        raise MustReportError('请填写处理说明')
    return value.strip()


def validate_clearing_month(mode, origin, target):
    if mode == 'retrospective' and target != origin:
        raise MustReportError('回改原月的入账月份须等于发生月份')
    if mode == 'prospective' and target <= origin:
        raise MustReportError('后续月补报的入账月份须晚于发生月份')


def edit_item(old, data):
    kind = data.get('kind', old.get('kind'))
    if kind not in ('timing', 'permanent', 'clue'):
        raise MustReportError('挂项处理方式无效')
    if old['relation'] == 'notice' and kind == 'timing' and old.get('kind') != 'timing':
        raise MustReportError('通知书核对无需登记待补平，通知书入账后差额会自动更新；永久不走通知书的请登记不再补平')
    origin = recon.month(data.get('origin_month', old.get('origin_month')), optional=kind != 'timing')
    if old['relation'] == 'notice' and origin and origin < recon.NOTICE_START_MONTH:
        raise MustReportError(f'通知书核对的发生月份须为 {recon.NOTICE_START_MONTH} 或以后')
    item = {**old, 'kind': kind, 'origin_month': origin, 'note': note_text(data.get('note', old.get('note')))}
    clearings = old.get('clearings', [])
    active = [c for c in clearings if not c.get('undone_at')]
    if active and kind != 'timing':
        raise MustReportError('请先撤销有效销账再更改处理方式')
    if origin != old.get('origin_month'):
        for clearing in active:
            validate_clearing_month(clearing['mode'], origin, clearing['target_month'])
    if kind == 'clue':
        completed = data.get('completed', old.get('completed', False))
        if type(completed) is not bool:
            raise MustReportError('完成状态无效')
        if data.get('original_amount') is not None:
            raise MustReportError('待核实事项不能填写金额')
        item.update(original_amount=None, completed=completed)
    else:
        amount = money(data.get('original_amount', old.get('original_amount')), nullable=False, nonnegative=False)
        if Decimal(amount) == 0:
            raise MustReportError('差异金额不能为零')
        used = sum((Decimal(c['amount']) for c in active), ZERO)
        if used and (used * Decimal(amount) < 0 or abs(used) > abs(Decimal(amount))):
            raise MustReportError('差异金额与有效销账不符，请先撤销销账')
        item['original_amount'] = amount
        item.pop('completed', None)
    if kind == 'timing':
        expected = recon.month(data.get('expected_month', old.get('expected_month')), optional=True)
        if not expected:
            year, m = map(int, origin.split('-'))
            expected = recon.month(f'{year + (m == 12):04d}-{m % 12 + 1:02d}')
        item.update(expected_month=expected, clearings=clearings)
    else:
        item.pop('expected_month', None)
    if 'metadata' in data and not isinstance(data['metadata'], dict):
        raise MustReportError('事项附注格式无效')
    if kind == 'clue' or 'metadata' in data:
        item['metadata'] = {**old.get('metadata', {}), **data.get('metadata', {})}
    return item


def change_clearing(item, data, *, undo, operator):
    if item['kind'] != 'timing':
        raise MustReportError('只有待补平项可以销账')
    now = datetime.now(recon.BEIJING)
    entries = list(item['clearings'])
    if undo:
        pos = next((i for i, c in enumerate(entries) if c['id'] == data.get('clearing_id')), None)
        if pos is None or entries[pos].get('undone_at'):
            raise MustReportError('该销账记录不存在或已撤销')
        entries[pos] = {**entries[pos], 'undone_at': now.isoformat(), 'undone_by': operator}
    else:
        amount = Decimal(money(data.get('amount'), nullable=False))
        remaining = Decimal(recon.item_state(item, now.strftime('%Y-%m'))['remaining_amount'])
        if amount <= 0 or amount > abs(remaining):
            raise MustReportError('销账金额须大于零且不能超过未销账余额')
        mode = data.get('mode')
        if mode not in ('retrospective', 'prospective'):
            raise MustReportError('请选择回改原月或后续月补报')
        target_month = recon.month(data.get('target_month'))
        validate_clearing_month(mode, item['origin_month'], target_month)
        entries.append({'id': str(uuid4()), 'amount': recon.currency(amount.copy_sign(remaining)), 'mode': mode,
                        'target_month': target_month, 'note': note_text(data.get('note')),
                        'created_at': now.isoformat(), 'operator': operator, 'undone_at': None, 'undone_by': None})
    return {**item, 'clearings': entries}


def item_action(s, name, data, operator):
    revision = expected_revision(data)
    item_id = data.get('id', '')
    if not isinstance(item_id, str):
        raise MustReportError('挂项标识无效')
    record_type, record_key = item_record(item_id)
    original, current = read(s, record_key)
    old = legacy_item(record_type, original)
    if revision != current or (item_id and not old) or (not item_id and name != 'reconciling-item-save'):
        raise MustReportError('挂项已变化，请刷新后重试')
    if name == 'reconciling-item-delete':
        if any(not c.get('undone_at') for c in old.get('clearings', [])):
            raise MustReportError('请先撤销有效销账再撤回')
        tombstone = {'amount': '0.00'} if record_type == 'ignore' else {'withdrawn': True}
        rev = write(s, record_key, {**original, **tombstone}, revision)
        return {'id': item_id, 'deleted': True, 'revision': rev}
    if name == 'reconciling-item-save':
        wh = warehouse(s, data.get('warehouse', (old or {}).get('warehouse')))
        relation = data.get('relation', (old or {}).get('relation'))
        if relation not in recon.RELATIONS or (old and (old['relation'], old['warehouse']) != (relation, wh)):
            raise MustReportError('核对关系或项目不正确')
        item = edit_item(old or {'warehouse': wh, 'relation': relation}, data)
    else:
        item = change_clearing(old, data, undo=name == 'reconciling-item-unclear',
                               operator=operator or current_operator())
    if record_type == 'matter' and item['kind'] == 'clue':
        payload = {**original, 'text': item['note'], 'origin_month': item['origin_month'],
                   'metadata': item['metadata'], 'completed': item['completed']}
        revision = write(s, record_key, payload, revision)
    else:
        if not item_id or record_type != 'reconciling-item':
            item['id'] = str(uuid4())
            if record_type != 'reconciling-item':
                item['legacy_id'] = item_id
                item.pop('legacy_kind')
                retired = {**original, 'migrated_to': item['id']}
                if record_type == 'ignore':
                    retired['amount'] = '0.00'
                write(s, record_key, retired, revision)
            record_key, revision = key('reconciling-item', item['id']), 0
        revision = write(s, record_key, reverse_item_amounts(item), revision)
    return recon.item_state({**item, 'revision': revision}, recon.as_of_month())


def cycle_map(s, *, records=None):
    saved, revision = read(s, 'i8-period-map', records=records)
    return {'verified': recon.VERIFIED_CYCLES, 'cycle_keys': saved.get('cycle_keys', {}),
            'bills': saved.get('bills', {}), 'revision': revision}


def period_map_save(s, data):
    revision = expected_revision(data)
    patches = {field: data[field] for field in ('cycle_keys', 'bills') if field in data}
    if not patches and 'ym' in data:
        if 'periodKey' in data:
            patches['cycle_keys'] = {str(data['periodKey'] or ''): data['ym']}
        elif data.get('doc_id'):
            patches['bills'] = {f"{data.get('warehouse', '')}:{data.get('kind', '')}:{data['doc_id']}": data['ym']}
    if not patches:
        raise MustReportError('请选择需要归月的周期或单据')
    current = cycle_map(s)
    changed = {k: dict(current[k]) for k in ('cycle_keys', 'bills')}
    for field, patch in patches.items():
        if not isinstance(patch, dict):
            raise MustReportError('归月映射格式无效')
        for identifier, value in patch.items():
            if not isinstance(identifier, str) or not identifier.strip():
                raise MustReportError('归月标识不能为空')
            if field == 'bills':
                match = re.fullmatch(r'(.+):(usage|project|team):(.+)', identifier)
                if not match:
                    raise MustReportError('单据标识须包含项目、来源和单据 ID')
                warehouse(s, match[1])
            ym = recon.month(value, optional=True)
            if ym:
                changed[field][identifier] = ym
            else:
                changed[field].pop(identifier, None)
    revision = write(s, 'i8-period-map', changed, revision)
    return {**current, **changed, 'revision': revision}
