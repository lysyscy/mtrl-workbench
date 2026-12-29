"""One receipt service for uploads and delivery adapters; money comes from allocations."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
import re
from uuid import uuid4

from sqlalchemy import case, cast, select
from sqlalchemy.dialects.postgresql import JSONB

from app.core.db import any_ids
from app.core.errors import DataConflictError, MustReportError
from app.core.identity import current_operator
from app.core.money import ZERO, sum_money, to_money
from app.mod01_projects import service as projects
from .invoice_retirement import protected_invoice, record_deletion
from .models import OilAccount, OilCard, OilContinuationSource, OilInvoice, OilInvoiceAllocation, OilInvoiceNumber, OilInvoiceOriginal
from .tx import check_version, get_locked, lock_domain, parse_amount, parse_date, resolve_attribution


def original_data(row, reviews=None):
    facts = json.loads(row.recognized_json)
    review = (reviews or {}).get(row.sha256)
    return {**{key: getattr(row, key) for key in ('id', 'sha256', 'invoice_id', 'byte_size', 'outcome', 'reason')},
        'recognized': {key: facts.get(key) for key in ('invoice_no', 'invoice_date', 'amount', 'card_no')},
        'resolution': review['note'] if review else None}


def _allocations(session, invoice_id):
    return list(session.scalars(select(OilInvoiceAllocation).where(OilInvoiceAllocation.invoice_id == invoice_id).order_by(OilInvoiceAllocation.id)))


def allocation_data(row):
    return {**{key: getattr(row, key) for key in ('id', 'account_id', 'project_id', 'card_id')}, 'amount': str(row.amount)}


def number_owner(session, number):
    """Aliases replay with history; immutable observed source numbers never vanish."""
    ids = set(session.scalars(select(OilInvoiceNumber.invoice_id).where(OilInvoiceNumber.number == number)))
    ids.update(session.scalars(select(OilInvoice.id).where(OilInvoice.invoice_no == number)))
    ids.update(session.scalars(select(OilInvoiceOriginal.invoice_id).where(
        cast(OilInvoiceOriginal.recognized_json, JSONB)['invoice_no'].astext == number)))
    if len(ids) > 1:
        raise MustReportError('此票号的历史身份存在冲突，请核对原件，不能再次登记。')
    return next(iter(ids)) if ids else None


def _continuation_invoice_notes(session):
    """Recognize older audit notes by their recorded invoice and original value."""
    notes = set()
    for raw in session.scalars(select(OilContinuationSource.confirmations_json)):
        for result in json.loads(raw).values():
            note = result['decision'].get('note', '').strip()
            if note:
                notes.update((target['id'], note) for target in result['targets']
                    if target['kind'] == 'invoice' and target['snapshot'].get('change_note') == note)
    return notes


def invoice_data(session, row, *, continuation_notes=None, allocations=None, originals=None):
    if allocations is None:
        allocations = _allocations(session, row.id)
    if row.status == 'registered' and (row.amount is None or not allocations or sum_money(a.amount for a in allocations) != row.amount):
        raise MustReportError('发票分配合计未能核对，请核对票面和分配后再继续。')
    if originals is None:
        originals = list(session.scalars(select(OilInvoiceOriginal).where(OilInvoiceOriginal.invoice_id == row.id).order_by(_original_order())))
    change_note = row.change_note
    if change_note and row.kind == 'normal' and row.status != 'voided':
        notes = _continuation_invoice_notes(session) if continuation_notes is None else continuation_notes
        if (row.id, change_note) in notes:
            change_note = ''
    return {**{key: getattr(row, key) for key in ('id', 'invoice_no', 'card_no', 'status', 'deleted', 'reason', 'remark', 'version', 'kind',
        'related_invoice_id', 'manual_request_id', 'manual_date_text', 'manual_cutoff_ym')}, 'change_note': change_note,
        'void_date': row.void_date.isoformat() if row.void_date else None,
        'invoice_date': row.invoice_date.isoformat() if row.invoice_date else None,
        'amount': str(row.amount) if row.amount is not None else None,
        'allocations': [allocation_data(a) for a in allocations], 'originals': [original_data(o, json.loads(row.review_json)) for o in originals]}


@dataclass(frozen=True)
class ReceivedOriginal:
    """Receipt identity and per-delivery repetition; upload replay stays unchanged."""
    _source: OilInvoiceOriginal
    repeated: bool = False

    @property
    def original_id(self):
        return self._source.id

    @property
    def invoice_id(self):
        return self._source.invoice_id

    @property
    def duplicate(self):
        return self.repeated or self._source.outcome == 'duplicate'

    def upload_response(self, session):
        item = invoice_data(session, session.get(OilInvoice, self.invoice_id))
        return {'ok': True, 'original': next(o for o in item['originals'] if o['id'] == self.original_id),
            'item': item, **receipt_outcome(session, self._source, repeated=self.repeated)}


def _archive(session, content, recognized, invoice_id, outcome, reason):
    source = OilInvoiceOriginal(sha256=sha256(content).hexdigest(), invoice_id=invoice_id,
        content=content, byte_size=len(content), outcome=outcome, reason=reason,
        recognized_json=json.dumps(recognized, ensure_ascii=False, sort_keys=True), received_by=current_operator())
    session.add(source)
    session.flush()
    return ReceivedOriginal(source)


def _original_order():
    return case((OilInvoiceOriginal.outcome == 'received', -OilInvoiceOriginal.id), else_=OilInvoiceOriginal.id)


def _receipt_account(session, card_no):
    card = session.scalar(select(OilCard).where(OilCard.card_no == card_no, OilCard.status == 'active'))
    if card is None:
        return None, '完整卡号没有在用账户，请确认归属。'

    accounts = select(OilAccount).where(OilAccount.status == 'active')
    if card.kind == 'primary':
        accounts = accounts.join(OilCard, OilAccount.card_id == OilCard.id).where(
            OilCard.parent_card_id == card.id, OilCard.kind == 'secondary', OilCard.status == 'active')
        label = '主卡下'
    else:
        accounts = accounts.where(OilAccount.card_id == card.id)
        label = '该副卡'
    candidates = list(session.scalars(accounts.limit(2)))
    if len(candidates) == 1:
        return candidates[0], ''
    condition = '有多个在用账户' if candidates else '没有在用账户'
    return None, f'{label}{condition}，请确认归属。'


def _apply_receipt(session, invoice, recognized):

    number = recognized['invoice_no']
    if number and not session.scalar(select(OilInvoiceNumber.id).where(OilInvoiceNumber.number == number)):
        session.add(OilInvoiceNumber(invoice_id=invoice.id, number=number))
    invoice.invoice_no = number
    invoice.invoice_date = date.fromisoformat(recognized['invoice_date']) if recognized['invoice_date'] else None
    invoice.amount = to_money(recognized['amount']) if recognized['amount'] is not None else None
    invoice.card_no = recognized['card_no']
    account, reason = _receipt_account(session, invoice.card_no) if recognized['reliable'] else (None, recognized['reason'])
    allocations = [{'account_id': account.id, 'project_id': account.project_id, 'amount': recognized['amount']}] if account else []
    _replace_allocations(session, invoice, allocations, refresh_attribution=True)
    invoice.reason = reason
    _touch(invoice)


def can_receive_deleted(session, invoice):
    return (invoice.deleted and invoice.kind == 'normal' and invoice.status != 'voided'
            and not protected_invoice(session, invoice.id))


def _reopen(session, invoice, recognized, submitted_at):
    if not can_receive_deleted(session, invoice) or (submitted_at and invoice.updated_at > submitted_at):
        return False
    number = recognized['invoice_no']
    if number and number_owner(session, number) not in (None, invoice.id):
        raise DataConflictError('PDF识别票号已登记在另一张发票，请核对原件。')
    invoice.deleted = False
    invoice.remark, invoice.change_note, invoice.review_json = '', '', '{}'
    invoice.manual_request_id = invoice.manual_date_text = invoice.manual_cutoff_ym = None
    _apply_receipt(session, invoice, recognized)
    session.flush()
    return True


def receive_pdf(session, content, recognized, *, submitted_at=None):
    """Caller extracts first. Hash + invoice number are cross-batch identities.

    Receipt evidence is immutable and deliberately not undoable. Later changes
    to notes, facts and allocations use the existing operation history.
    """
    lock_domain(session)
    digest = sha256(content).hexdigest()
    existing = session.scalar(select(OilInvoiceOriginal).where(OilInvoiceOriginal.sha256 == digest))
    if existing is not None:
        invoice = get_locked(session, OilInvoice, existing.invoice_id)
        if existing.outcome != 'conflict' and _reopen(session, invoice, recognized, submitted_at):
            return ReceivedOriginal(existing)
        return ReceivedOriginal(existing, repeated=True)
    number = recognized['invoice_no']
    known = number_owner(session, number) if number else None
    invoice = session.get(OilInvoice, known) if known else None
    outcome, reason = 'received', recognized['reason']
    if invoice is not None:
        if _reopen(session, invoice, recognized, submitted_at):
            return _archive(session, content, recognized, invoice.id, outcome, reason)
        first = session.scalar(select(OilInvoiceOriginal).where(OilInvoiceOriginal.invoice_id == invoice.id).order_by(_original_order()).limit(1))
        original_facts = json.loads(first.recognized_json) if first else {}
        same = bool(recognized.get('text_sha256') and recognized['text_sha256'] == original_facts.get('text_sha256')) and all(
            recognized[key] == original_facts.get(key) for key in ('invoice_no', 'invoice_date', 'amount', 'card_no'))
        outcome = 'duplicate' if same else 'conflict'
        reason = '同票号票面一致，原件已补档，未重复记金额。' if same else '同票号内容不同，原件已保留待核；原已确认金额保持。'
    else:
        invoice = OilInvoice(updated_by=current_operator())
        session.add(invoice)
        session.flush()
        _apply_receipt(session, invoice, recognized)
    return _archive(session, content, recognized, invoice.id, outcome, reason)


def receipt(session, digest):
    source = session.scalar(select(OilInvoiceOriginal).where(OilInvoiceOriginal.sha256 == digest))
    if source is None:
        return {'received': False, 'original': None}
    invoice = session.get(OilInvoice, source.invoice_id)
    return {'received': True, 'original': original_data(source, json.loads(invoice.review_json)),
            **receipt_outcome(session, source, repeated=True)}


def receipt_outcome(session, source, *, repeated=False):
    """A receipt is durable; its processing result follows the current invoice."""
    return _receipt_outcome(session.get(OilInvoice, source.invoice_id), source, repeated=repeated)


def _receipt_outcome(invoice, source, *, repeated):
    review = json.loads(invoice.review_json).get(source.sha256)
    duplicate = repeated or source.outcome == 'duplicate'
    if invoice.deleted:
        return {'receipt_status': 'deleted', 'receipt_message': '该次收票对应的登记已删除。'}
    if invoice.status == 'voided':
        return {'receipt_status': 'duplicate' if duplicate else 'success', 'receipt_message': '该票已登记作废，原件保留，不计开票金额。'}
    if invoice.status == 'pending':
        return {'receipt_status': 'pending', 'receipt_message': invoice.reason or '原件已接收，请核对票面及归属。'}
    if source.outcome == 'conflict' and not review:
        return {'receipt_status': 'pending', 'receipt_message': source.reason}
    if review:
        message = '原件已核对：' + review['note']
    elif invoice.kind == 'credit':
        message = '红票已登记并关联原票，未重复计金额。'
    else:
        message = '台账已存在。' if duplicate else '已入账。'
    return {'receipt_status': 'duplicate' if duplicate else 'success', 'receipt_message': message}


def invoices(session):
    validate_credits(session)
    notes = _continuation_invoice_notes(session)
    visible = list(session.scalars(select(OilInvoice).where(OilInvoice.deleted.is_(False)).order_by(OilInvoice.id)))
    ids = [row.id for row in visible]
    allocations = defaultdict(list)
    originals = defaultdict(list)
    if ids:
        for allocation in session.scalars(select(OilInvoiceAllocation).where(
                OilInvoiceAllocation.invoice_id == any_ids(ids)).order_by(OilInvoiceAllocation.id)):
            allocations[allocation.invoice_id].append(allocation)
        for original in session.scalars(select(OilInvoiceOriginal).where(
                OilInvoiceOriginal.invoice_id == any_ids(ids)).order_by(_original_order())):
            originals[original.invoice_id].append(original)
    rows = [invoice_data(session, row, continuation_notes=notes,
                         allocations=allocations[row.id], originals=originals[row.id]) for row in visible]
    return {'invoices': rows, 'total_amount': str(sum_money(a['amount'] for row in rows if row['status'] == 'registered' for a in row['allocations']))}


def require_editable(row):
    if row.deleted:
        raise MustReportError('这张发票已从本地台账删除，请重新读取台账并核对发票状态。')


def save_remark(session, invoice_id, values):
    lock_domain(session)
    row = get_locked(session, OilInvoice, invoice_id)
    check_version(row, values['version'])
    require_editable(row)
    if row.remark != values['remark']:
        row.remark, row.version, row.updated_by = values['remark'], str(uuid4()), current_operator()
        session.flush()
    return row


def registered_allocations(session):
    # Validate whole invoices before exposing any money to reconciliation.
    rows = validate_credits(session)
    by_invoice = defaultdict(list)
    if rows:
        for allocation in session.scalars(select(OilInvoiceAllocation).where(
                OilInvoiceAllocation.invoice_id == any_ids([r.id for r in rows])).order_by(OilInvoiceAllocation.id)):
            by_invoice[allocation.invoice_id].append(allocation)
    result = []
    for invoice in rows:
        allocations = by_invoice[invoice.id]
        if invoice.amount is None or not allocations or sum_money(a.amount for a in allocations) != invoice.amount:
            raise MustReportError('发票分配合计未能核对，请核对后再继续。')
        result.extend(allocations)
    return result


def _safe_name(value):
    return re.sub(r'[\x00-\x1f\\/:*?"<>|]', '_', value).strip(' .')[:70] or '待确认'


def original_file(session, original_id):
    source = session.get(OilInvoiceOriginal, original_id)
    if source is None:
        raise MustReportError('这份发票原件不存在，请重读核对。')
    invoice = get_locked(session, OilInvoice, source.invoice_id)
    allocations = _allocations(session, invoice.id)
    project_ids = {a.project_id for a in allocations}
    names = {p.id: p.disp.strip() or '未设置展示名' for p in projects.all_projects(session)}
    project = '多项目' if len(project_ids) > 1 else names.get(next(iter(project_ids)), '待确认') if project_ids else '待确认'
    tail = invoice.card_no[-3:] if invoice.card_no else '卡号待核'
    amount = str(invoice.amount) if invoice.amount is not None else '金额待核'
    number = invoice.invoice_no or f'待核-{invoice.id}'
    resolution = json.loads(invoice.review_json).get(source.sha256)
    if source.outcome == 'conflict' and (not resolution or resolution['decision'] != 'corrected'):
        # A conflicting PDF is evidence awaiting confirmation, not the main
        # invoice's facts or attribution. Its filename must describe its bytes.
        recognized = json.loads(source.recognized_json)
        tail = recognized['card_no'][-3:] if recognized['card_no'] else '卡号待核'
        amount = recognized['amount'] or '金额待核'
        number = recognized['invoice_no'] or f'待核-{source.id}'
        project = '待确认'
    suffix = f" {'核对原件' if resolution else '待核原件'}-{source.id}" if source.outcome == 'conflict' else ''
    filename = f'{_safe_name(project)} {_safe_name(tail)} {amount} {_safe_name(number)}{suffix}.pdf'
    content = source.content
    if len(content) != source.byte_size or sha256(content).hexdigest() != source.sha256:
        raise MustReportError('发票原件完整性未能核对，请联系维护人员检查备份。')
    return content, filename


def original_files(session, invoice_ids):
    for invoice_id in sorted(set(invoice_ids)):
        invoice = get_locked(session, OilInvoice, invoice_id)
        original_id = session.scalar(select(OilInvoiceOriginal.id).where(
            OilInvoiceOriginal.invoice_id == invoice_id).order_by(_original_order()).limit(1))
        if invoice.deleted or original_id is None:
            raise MustReportError('所选发票有已删除或无原件的记录，请重读后重新选择。')
        yield original_file(session, original_id)


def export_snapshot(session):
    data = invoices(session)
    names = {p.id: p.disp.strip() or '未设置展示名' for p in projects.all_projects(session)}
    accounts = {a.id: a.name for a in session.scalars(select(OilAccount))}
    return {**data, 'rows': [{**row, 'project': '、'.join(dict.fromkeys(names[a['project_id']] for a in row['allocations'])) or '待确认',
        'account': '、'.join(accounts[a['account_id']] for a in row['allocations']) or '待确认'} for row in data['invoices']]}


def validate_credits(session):
    rows = {r.id: r for r in session.scalars(select(OilInvoice).where(OilInvoice.deleted.is_(False)))}
    registered = []
    credited = {}
    for row in rows.values():
        if row.status != 'registered':
            continue
        registered.append(row)
        if row.kind == 'normal':
            if row.amount is None or row.amount <= ZERO or row.related_invoice_id is not None:
                raise MustReportError('原票金额或关联未能核对，请先核对发票。')
            continue
        original = rows.get(row.related_invoice_id)
        if row.amount is None or row.amount >= ZERO or original is None or original.status != 'registered' or original.kind != 'normal' or not original.invoice_no:
            raise MustReportError('红票须关联有效原票，金额填负数。')
        credited.setdefault(original.id, []).append(-row.amount)
    for key, amounts in credited.items():
        if sum_money(amounts) > rows[key].amount:
            raise MustReportError('本台账累计红冲金额超过原票金额，请一起核对原票和红票。')
    return registered


def _touch(row):
    row.version, row.updated_by = str(uuid4()), current_operator()


def _parent_touch(session, ids):
    # Credits and their parent share an aggregate version in normal history.
    # A later credit by another actor must block undoing an older parent value.
    for key in sorted(x for x in set(ids) if x is not None):
        _touch(get_locked(session, OilInvoice, key))


def _alias(session, row, number):
    owner = number_owner(session, number)
    if owner is not None and owner != row.id:
        raise DataConflictError('此票号已属于另一张发票（含原件识别号），请先核对，不能重复登记。')
    existing = session.scalar(select(OilInvoiceNumber).where(OilInvoiceNumber.number == number))
    if existing is not None:
        if existing.invoice_id != row.id:
            raise DataConflictError('此票号已属于另一张发票（含原识别票号），请先核对，不能重复登记。')
    else:
        session.add(OilInvoiceNumber(invoice_id=row.id, number=number))


def _facts(values, kind):
    number = values['invoice_no'].strip()
    if not re.fullmatch(r'(?:\d{8}|\d{20})', number):
        raise MustReportError('请按票面填写完整的8位或20位发票号码。')
    try:
        issued = date.fromisoformat(values['invoice_date'])
    except (ValueError, TypeError) as exc:
        raise MustReportError('请填写明确的开票日期。') from exc
    amount = parse_amount(values['amount'])
    if kind == 'normal' and amount <= ZERO or kind == 'credit' and amount >= ZERO:
        raise MustReportError('普通发票填正数；实际红冲请使用“登记红冲”填写负数并关联原票。')
    card = (values.get('card_no') or '').strip() or None
    if card is not None and not re.fullmatch(r'(?:\d{16}|\d{19})', card):
        raise MustReportError('卡号请填写完整16位或19位；无法确认时留空，人工明确选择账户。')
    return {'invoice_no': number, 'invoice_date': issued, 'amount': amount, 'card_no': card}


def _replace_allocations(session, row, values, *, refresh_attribution=False):
    existing = {a.account_id: a for a in session.scalars(select(OilInvoiceAllocation).where(OilInvoiceAllocation.invoice_id == row.id))}
    fields = []
    seen = set()
    for value in values:
        if value['account_id'] in seen:
            raise MustReportError('同一用卡账户请合并成一项分配。')
        seen.add(value['account_id'])
        current = existing.get(value['account_id'])
        if value.get('account_version') is not None:
            check_version(get_locked(session, OilAccount, value['account_id']), value['account_version'])
        amount = parse_amount(value['amount'])
        if amount == ZERO or row.amount is None or (amount > ZERO) != (row.amount > ZERO):
            raise MustReportError('每项分配须与票面金额同号且不为0。')
        fields.append({**resolve_attribution(session, value, None if refresh_attribution else current), 'amount': amount})
    if fields and (row.amount is None or sum_money(a['amount'] for a in fields) != row.amount):
        raise MustReportError('分配合计必须严格等于票面价税合计，请核对后整体保存。')
    for account_id, allocation in existing.items():
        if account_id not in seen:
            session.delete(allocation)
    for field in fields:
        current = existing.get(field['account_id'])
        if current:
            for key, value in field.items():
                setattr(current, key, value)
        else:
            session.add(OilInvoiceAllocation(invoice_id=row.id, **field))
    row.status = 'registered' if fields else 'pending'
    row.reason = '' if fields else '票面已核对，请确认用卡账户和金额分配。'


def _review(session, row, original_id, decision, note):
    source = get_locked(session, OilInvoiceOriginal, original_id)
    if source.invoice_id != row.id:
        raise MustReportError('请选择这张发票的原件。')
    if not note.strip():
        raise MustReportError('请填写核对结论，保留本次处理依据。')
    reviews = json.loads(row.review_json)
    reviews[source.sha256] = {'decision': decision, 'note': note.strip()}
    row.review_json = json.dumps(reviews, ensure_ascii=False, sort_keys=True)


def save_manual(session, values, *, key=None):
    """Register confirmed money without requiring a ticket; a later ticket can identify the same row."""
    lock_domain(session)
    date_text = values['date_text']
    issued = parse_date(date_text.strip())
    if not issued and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', date_text.strip()):
        raise MustReportError('请核对开票日期。无实际日期时可留空或保留原标记。')
    cutoff = values.get('cutoff_ym') or None
    if cutoff and (issued or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', cutoff) or cutoff.startswith('0000-')):
        raise MustReportError('仅无实际开票日期的记录可填写截至月，请使用 YYYY-MM。')
    number = (values.get('invoice_no') or '').strip() or None
    if number and (not issued or not re.fullmatch(r'(?:[0-9]{8}|[0-9]{20})', number)):
        raise MustReportError('填写票号时，请同时提供真实开票日期和完整的8位或20位发票号码。')
    amount = parse_amount(values['amount'])
    if amount <= ZERO or not values['allocations']:
        raise MustReportError('请填写正数金额，并确认至少一个用卡账户。')
    fields = {'invoice_no': number, 'invoice_date': issued, 'manual_date_text': date_text,
        'manual_cutoff_ym': cutoff, 'amount': amount, 'remark': values['remark']}
    if key is None:
        request_id = values['request_id']
        existing = session.scalar(select(OilInvoice).where(OilInvoice.manual_request_id == request_id))
        if existing is not None:
            actual = {a.account_id: (a.project_id, a.amount) for a in _allocations(session, existing.id)}
            expected = {a['account_id']: (a['project_id'], parse_amount(a['amount'])) for a in values['allocations']}
            if (existing.deleted or existing.status != 'registered' or len(expected) != len(values['allocations'])
                    or actual != expected or any(getattr(existing, field) != value for field, value in fields.items())):
                raise DataConflictError('这次手工登记已有记录或已经更正，请重读核对，勿重复登记。')
            return existing
        row = OilInvoice(manual_request_id=request_id)
        session.add(row)
        session.flush()
    else:
        row = get_locked(session, OilInvoice, key)
        check_version(row, values['version'])
        require_editable(row)
        if not row.manual_request_id or row.invoice_no or row.status != 'registered':
            raise MustReportError('请在发票表中选择仍未补票号的手工登记。')
    if number:
        _alias(session, row, number)
    for field, value in fields.items():
        setattr(row, field, value)
    _replace_allocations(session, row, values['allocations'])
    _touch(row)
    session.flush()
    validate_credits(session)
    return row


def correct(session, key, values, *, credit=False):
    lock_domain(session)
    row = get_locked(session, OilInvoice, key)
    check_version(row, values['version'])
    require_editable(row)
    if row.status == 'voided':
        raise MustReportError('这张票已登记作废，请核对发票状态，无法继续调整。')
    if row.manual_request_id and not row.invoice_no:
        raise MustReportError('请通过修改手工登记补填真实票号。')
    if not values['note'].strip():
        raise MustReportError('请填写更正或红冲说明。')
    previous_parent = row.related_invoice_id
    kind = 'credit' if credit else row.kind
    facts = _facts(values, kind)
    parent_id = values.get('related_invoice_id') if credit else row.related_invoice_id
    if kind == 'credit':
        parent = get_locked(session, OilInvoice, parent_id) if parent_id else None
        if parent is None or parent.id == row.id or parent.deleted or parent.kind != 'normal' or parent.status != 'registered' or not parent.invoice_no:
            raise MustReportError('红票请选择另一张已登记且未作废的普通原票。')
    _alias(session, row, facts['invoice_no'])
    for field, value in facts.items():
        setattr(row, field, value)
    row.kind, row.related_invoice_id = kind, parent_id
    row.change_note = values['note'].strip()
    _replace_allocations(session, row, values['allocations'])
    if values.get('review_original_id'):
        _review(session, row, values['review_original_id'], 'corrected', values['note'])
    _touch(row)
    _parent_touch(session, (previous_parent, parent_id))
    session.flush()
    validate_credits(session)
    return row


def allocate(session, key, values):
    lock_domain(session)
    row = get_locked(session, OilInvoice, key)
    check_version(row, values['version'])
    require_editable(row)
    if row.status == 'voided':
        raise MustReportError('作废票保留原分配，请先核对作废记录。')
    if (not row.manual_request_id and (not row.invoice_no or not row.invoice_date)
            or row.amount is None or row.kind == 'normal' and row.amount <= ZERO):
        raise MustReportError('请先更正完整票面信息；负数红票使用“登记红冲”。')
    if not values['allocations']:
        raise MustReportError('请填写完整分配，至少选择一个用卡账户。')
    _replace_allocations(session, row, values['allocations'])
    _touch(row)
    _parent_touch(session, (row.related_invoice_id,))
    session.flush()
    validate_credits(session)
    return row


def resolve_original(session, key, original_id, values):
    lock_domain(session)
    row = get_locked(session, OilInvoice, key)
    check_version(row, values['version'])
    require_editable(row)
    _review(session, row, original_id, 'keep', values['note'])
    _touch(row)
    session.flush()
    return row


def void(session, key, values):
    lock_domain(session)
    row = get_locked(session, OilInvoice, key)
    check_version(row, values['version'])
    require_editable(row)
    if row.kind != 'normal' or row.status != 'registered' or not row.invoice_no:
        raise MustReportError('请选择有效的普通原票登记作废；录错请使用更正。')
    if session.scalar(select(OilInvoice.id).where(OilInvoice.related_invoice_id == row.id,
            OilInvoice.status == 'registered', OilInvoice.deleted.is_(False)).limit(1)):
        raise MustReportError('原票已有有效红冲，不能在本台账再次作废冲减，请先核对关联红票。')
    try:
        row.void_date = date.fromisoformat(values['date'])
    except ValueError as exc:
        raise MustReportError('请填写实际作废日期。') from exc
    if not values['note'].strip():
        raise MustReportError('请填写作废依据。')
    row.status, row.change_note, row.reason = 'voided', values['note'].strip(), '已登记作废'
    _touch(row)
    session.flush()
    return row


def delete(session, key, values):
    """Remove one local ledger row from totals while retaining every receipt identity."""
    lock_domain(session)
    row = get_locked(session, OilInvoice, key)
    check_version(row, values['version'])
    require_editable(row)
    if session.scalar(select(OilInvoice.id).where(OilInvoice.related_invoice_id == row.id,
            OilInvoice.status == 'registered', OilInvoice.deleted.is_(False)).limit(1)):
        raise MustReportError('这张原票仍有关联的有效红票，请先逐张删除关联红票，再删除原票；本次未修改数据。')
    row.deleted = True
    record_deletion(session, row)
    _touch(row)
    _parent_touch(session, (row.related_invoice_id,))
    session.flush()
    validate_credits(session)
    return row
