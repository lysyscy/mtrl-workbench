"""Annotate OOXML in place without rewriting business cells or formula caches."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import posixpath
from tempfile import NamedTemporaryFile
from xml.dom.minidom import parseString
from zipfile import ZipFile
from openpyxl.utils import column_index_from_string

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
META = '__付款核对标记'
OWNER = 'payment-plan-audit:v1'
RULE = 'N("payment-plan-audit:v1")=0'
INFO_RULE = 'N("payment-plan-audit:paid")=0'


def children(node, tag):
    return [c for c in node.childNodes if c.nodeType == c.ELEMENT_NODE and c.localName == tag]


def add(parent, tag, attrs=None, value=None):
    node = parent.ownerDocument.createElementNS(parent.namespaceURI, tag)
    for k, v in (attrs or {}).items():
        node.setAttribute(k, str(v))
    if value is not None:
        node.appendChild(parent.ownerDocument.createTextNode(str(value)))
    parent.appendChild(node)
    return node


def string(node):
    return ''.join(n.data for n in node.childNodes if n.nodeType == n.TEXT_NODE)


def value(cell, shared):
    if cell is None:
        return ''
    if cell.getAttribute('t') == 'inlineStr':
        return ''.join(string(n) for n in cell.getElementsByTagNameNS(NS, 't'))
    vs = children(cell, 'v')
    raw = string(vs[0]) if vs else ''
    return shared[int(raw)] if cell.getAttribute('t') == 's' else raw


def write(cell, content):
    for node in list(cell.childNodes):
        cell.removeChild(node)
    cell.setAttribute('t', 'inlineStr')
    add(add(cell, 'is'), 't', {'xml:space': 'preserve'}, content)


def method_note(row):
    if ((row.get('system') or {}).get('jc_contract') or {}).get('method_conflict'):
        return '多合同付款方式冲突，待人工核实'
    if row['pay_method_raw']:
        return f"方式“{row['pay_method_raw']}”待确认"
    candidates = row.get('method_candidates', [])
    resolved = row.get('resolved_payee') or ''
    if row.get('method_prefill') and candidates:
        last_paid = max(c['last_paid_on'] for c in candidates)
        who = f'（{resolved}）' if resolved else ''
        return f"已按唯一历史方式预填：{row['method_prefill']}{who}（最近{last_paid}）"
    contract = (row.get('system') or {}).get('jc_contract') or {}
    c_prefix = ''
    if contract.get('payment_method'):
        cno = contract.get('contract_no') or ''
        c_prefix = f"工作台集采合同（{cno}）约定{contract['payment_method']}；" if cno else f"工作台集采合同约定{contract['payment_method']}；"
    if candidates:
        groups = defaultdict(list)
        for candidate in candidates:
            groups[candidate['scope']].append(f"{candidate['method']}（{candidate['last_paid_on']}）")
        evidence = '；'.join(f"{scope}{'、'.join(groups[scope])}"
                            for scope in ('本项目', '其他项目', '项目未核定') if groups[scope])
        who = f'（{resolved}）' if resolved else ''
        if c_prefix:
            return f'{c_prefix}历史候选{who}：{evidence}'
        return f'付款方式待确认，历史候选{who}：{evidence}'
    status = row.get('method_history_status')
    if status == '已查询':
        status = (f'未查到同实际收款单位（{resolved}）有明确方式的有效流水' if resolved
                  else '未查到同收款单位有明确方式的有效流水')
    if c_prefix:
        return f'{c_prefix}{status}' if status and status != '未查询' else c_prefix.rstrip('；')
    return f'付款方式待确认，{status}' if status and status != '未查询' else '方式“空”待确认'


def instructions(plan):
    notes, targets, paid_targets = defaultdict(list), set(), set()
    def amount(n):
        value = Decimal(n)
        return format(value, ',.0f') if value == value.to_integral() else format(value, ',.2f')
    duplicates = defaultdict(list)
    for r in plan['rows']:
        if r['doc_no']:
            duplicates[r['doc_no']].append(r['row'])
    for r in plan['rows']:
        if r['final_status'] == '核对通过' and not r.get('month_payments') and not r.get('acceptance_history') and not r.get('jc_unlinked'):
            continue
        def issue(message, key='doc_no', row=r):
            notes[row['row']].append(message)
            targets.add(row['cells'].get(key, f"A{row['row']}"))
            targets.add(f"M{row['row']}")
        n = r['system']
        result = r['audit_result']
        if r.get('month_payments'):
            def day(p):
                return f"{int(p['pay_date'][5:7])}/{int(p['pay_date'][8:10])}"
            if sum(Decimal(p['amount']) for p in r['month_payments']) == Decimal(r['planned_amount'] or '0'):
                days = '、'.join(day(p) for p in r['month_payments'])+('累计' if len(r['month_payments'])>1 else '')
                paid = f"本月计划已付：{days}已付同金额（{amount(r['planned_amount'])}元），无需再付"
            else:
                paid = '本月'+'、'.join(f"{day(p)}已付{amount(p['amount'])}元" for p in r['month_payments'])
            notes[r['row']].append(paid)
            paid_targets.update((r['cells']['planned_amount'], f"M{r['row']}"))
        if r.get('plan_already_paid'):
            continue
        def candidate_hint(row=r):
            cands = row.get('candidate_notices') or []
            if not cands:
                return ''
            if len(cands) == 1:
                c = cands[0]
                return f"；疑似正确单号：{c['bill_no']}（{c['payee']}，审批{amount(c['approved'])}元）"
            nos = '、'.join(c['bill_no'] for c in cands)
            return f"；疑似正确单号：{nos}（同项目同金额）"
        if result == '无单据号':
            issue('缺单据号' + candidate_hint())
        elif result == '单据号查不到':
            if not str(r.get('doc_no') or '').strip().upper().startswith('QTZC'):
                issue('系统快照中未找到此号' + candidate_hint())
        elif result == '重复上报':
            others = '、'.join(str(i) for i in duplicates[r['doc_no']] if i != r['row'])
            if n and r.get('flow_amount') and Decimal(r['flow_amount']) != Decimal(n['approved']):
                issue(f"单号重复（另见{others}行），且流程金额{amount(r['flow_amount'])}元与该单审批{amount(n['approved'])}元不符{candidate_hint()}")
            elif n and r.get('flow_amount') and Decimal(r['flow_amount']) == Decimal(n['approved']):
                issue(f"单号重复（另见{others}行），本行金额与该单审批一致")
            else:
                issue(f"单号重复，另见{others}行")
        elif result == '金额不符':
            unpaid = Decimal(n['approved']) - Decimal(n['paid'])
            issue(
                f"流程金额{amount(r['flow_amount'])}元与系统审批{amount(n['approved'])}元不符"
                f"（已付{amount(n['paid'])}元，未付{amount(unpaid)}元）{candidate_hint()}",
                'flow_amount',
            )
        elif result == '超过未付':
            paid_total = Decimal(n['paid'])
            unpaid = Decimal(n['approved'])-paid_total
            over = Decimal(r['planned_amount'])-unpaid
            payments = n.get('payments') or []
            def fmt_pay(p):
                return f"{str(p['pay_date']).replace('-', '/')}付{amount(p['amount'])}元"
            if unpaid <= 0:
                if len(payments) == 1:
                    detail = fmt_pay(payments[0])
                elif 1 < len(payments) <= 3:
                    detail = '、'.join(fmt_pay(p) for p in payments)+f"，合计{amount(paid_total)}元"
                elif len(payments) > 3:
                    detail = '、'.join(fmt_pay(p) for p in payments[-2:])+f"等共{len(payments)}笔，合计{amount(paid_total)}元"
                else:
                    detail = f"已付{amount(paid_total)}元"
                issue(f"系统已全额付清（{detail}），未付0元，无需再付", 'planned_amount')
            else:
                if len(payments) == 1:
                    paid_desc = f"系统已付{amount(paid_total)}元（{str(payments[0]['pay_date']).replace('-', '/')}）"
                elif 1 < len(payments) <= 3:
                    paid_desc = f"系统已付{amount(paid_total)}元（{'、'.join(fmt_pay(p) for p in payments)}）"
                elif len(payments) > 3:
                    paid_desc = f"系统已付{amount(paid_total)}元（{'、'.join(fmt_pay(p) for p in payments[-2:])}等共{len(payments)}笔）"
                else:
                    paid_desc = f"系统已付{amount(paid_total)}元"
                issue(f"{paid_desc}，剩余未付{amount(unpaid)}元；本次计划{amount(r['planned_amount'])}元，超付{amount(over)}元", 'planned_amount')
        for problem in r['input_issues']:
            if '流程金额' in problem:
                issue(f"缺流程金额，系统审批{amount(n['approved'])}元" if n else '流程金额缺失或无效', 'flow_amount')
            elif '预付款金额' in problem:
                issue('计划金额缺失或无效', 'planned_amount')
            elif '合同付款方式' in problem:
                issue(problem, 'pay_method')
            elif '付款方式' in problem:
                if r.get('method_prefill'):
                    notes[r['row']].append(method_note(r))
                else:
                    issue(method_note(r), 'pay_method')
            elif '项目未唯一' in problem:
                issue('项目归属待核：系统为'+r['system_owner'], 'project')
            elif '项目未识别' in problem:
                issue('项目未识别', 'project')
            elif '剔除或撤单' in problem:
                parts = []
                if n.get('excluded'):
                    src = {'rule': '规则', 'manual': '人工'}.get(n.get('exclude_source') or '')
                    parts.append(f'剔除（{src}）' if src else '剔除')
                if n.get('i8_revoked'):
                    parts.append('撤单')
                label = '系统已' + '/'.join(parts)
                bill_name = str(n.get('bill_name') or '').strip()
                issue(f'{label}：{bill_name}' if bill_name else label)
            else:
                issue(problem)
        if r.get('jc_unlinked') and not r.get('plan_already_paid'):
            issue('工作台未关联集采合同，付款方式待核实', 'pay_method')
        if r.get('acceptance_history') and not r.get('plan_already_paid'):
            ah = r['acceptance_history']
            who = f"（{ah['payee']}）" if ah.get('payee') else ''
            plan_m = r.get('pay_method_raw') or r.get('pay_method') or '现汇'
            issue(f"该供应商{who}历史上付过承兑（最近{ah['last_paid_on']}），本次计划为{plan_m}，可核实是否改付承兑", 'pay_method')
    for warning in plan['source_warnings']:
        cell = warning['cell'].rsplit('!', 1)[1]
        row = int(''.join(c for c in cell if c.isdigit()))
        targets.add(cell)
        targets.add(f'M{row}')
        if warning.get('expected') is not None:
            field = {'flow_amount':'流程汇总','planned_amount':'计划汇总'}.get(warning.get('amount_field'),'汇总')
            notes[row].append(f"{field}{amount(warning['observed'])}，明细和{amount(warning['expected'])}（差{amount(warning['difference'])}元）")
        else:
            notes[row].append(warning['issue'])
    for r in plan['structures']:
        if r['kind'] == '待确认行':
            notes[r['row']].append('行用途待确认，未纳入明细')
            targets.add(f"A{r['row']}")
    targets.update(f'M{row}' for row in notes if f'M{row}' not in paid_targets)
    return {row: '；'.join(dict.fromkeys(messages)) for row, messages in notes.items()}, targets, paid_targets-targets


def appearance(styles):
    """Append only our note styles; preserve every original style definition."""
    root = styles.documentElement
    def collection(tag, before=()):
        nodes = children(root, tag)
        if nodes:
            return nodes[0]
        node = add(root, tag, {'count': 0})
        later = next((n for n in root.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName in before), None)
        if later:
            root.insertBefore(node, later)
        return node
    def intern(parent, node):
        existing = [n for n in parent.childNodes if n.nodeType == n.ELEMENT_NODE]
        found = next((i for i,n in enumerate(existing) if n.toxml() == node.toxml()), None)
        if found is not None:
            return found
        parent.appendChild(node)
        parent.setAttribute('count', str(len(existing)+1))
        return len(existing)
    dxfs = collection('dxfs', ('tableStyles', 'colors', 'extLst'))
    palette = {RULE: ('FFFBE9E7','FF9C3930'), INFO_RULE: ('FFEAF2FA','FF285C87')}
    ids = {}
    for rule, (bg,fg) in palette.items():
        dxf = styles.createElementNS(NS, 'dxf')
        add(add(dxf,'font'), 'color', {'rgb':fg})
        fill = add(add(dxf,'fill'),'patternFill',{'patternType':'solid'})
        add(fill,'fgColor',{'rgb':bg})
        add(fill,'bgColor',{'indexed':64})
        ids[rule] = intern(dxfs,dxf)
    fonts, fills, xfs = collection('fonts'), collection('fills'), collection('cellXfs')
    note_ids = {}
    for kind,fg,bg in [('body','FF334155',None),('header','FFFFFFFF','FF294D68')]:
        font = styles.createElementNS(NS,'font')
        add(font,'sz',{'val':10})
        add(font,'color',{'rgb':fg})
        add(font,'name',{'val':'Microsoft YaHei'})
        if kind == 'header':
            add(font,'b')
        font_id = intern(fonts,font)
        fill = styles.createElementNS(NS,'fill')
        pattern = add(fill,'patternFill',{'patternType':'solid' if bg else 'none'})
        if bg:
            add(pattern,'fgColor',{'rgb':bg})
            add(pattern,'bgColor',{'indexed':64})
        fill_id = intern(fills,fill)
        xf = styles.createElementNS(NS,'xf')
        for key,v in dict(numFmtId=0,fontId=font_id,fillId=fill_id,borderId=0,xfId=0,
                          applyFont=1,applyFill=1,applyAlignment=1).items():
            xf.setAttribute(key,str(v))
        add(xf,'alignment',{'horizontal':'left','vertical':'center','wrapText':1,'indent':1})
        note_ids[kind] = intern(xfs,xf)
    return ids, note_ids


def annotate(plan, backup_dir):
    source = Path(plan['source'])
    original = source.read_bytes()
    if sha256(original).hexdigest() != plan['source_sha256']:
        raise ValueError('原表已变化，未标注；请重新核对')
    if source.with_name('~$'+source.name).exists():
        raise ValueError('Excel可能正打开此表，请保存并关闭后重跑，未覆盖原件')
    with ZipFile(BytesIO(original)) as archive:
        entries = archive.infolist()
        if len({e.filename for e in entries}) != len(entries):
            raise ValueError('工作簿含重名部件，未标注')
        parts = {e.filename: archive.read(e) for e in entries}
    wb = parseString(parts['xl/workbook.xml'])
    rels = parseString(parts['xl/_rels/workbook.xml.rels'])
    sheets = children(wb.documentElement, 'sheets')[0]
    relationships = {n.getAttribute('Id'): n.getAttribute('Target') for n in children(rels.documentElement, 'Relationship')}
    def path_of(s):
        target = relationships[s.getAttributeNS(REL, 'id')]
        return target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl', target))
    sheet = next(s for s in children(sheets, 'sheet') if s.getAttribute('name') == plan['sheet'])
    path = path_of(sheet)
    ws = parseString(parts[path])
    prefills = {
        r['cells']['pay_method']: r['method_prefill']
        for r in plan['rows']
        if r.get('method_prefill') and not r.get('plan_already_paid') and r['cells'].get('pay_method')
    }
    business_cells = {c.getAttribute('r'): c.toxml() for c in ws.getElementsByTagNameNS(NS, 'c')
                      if c.getAttribute('r').rstrip('0123456789') != 'M' and c.getAttribute('r') not in prefills}
    shared = []
    if 'xl/sharedStrings.xml' in parts:
        shared = [''.join(string(t) for t in n.getElementsByTagNameNS(NS, 't'))
                  for n in children(parseString(parts['xl/sharedStrings.xml']).documentElement, 'si')]
    metadata = next((s for s in children(sheets, 'sheet') if s.getAttribute('name') == META), None)
    previous, other_records = {}, []
    if metadata:
        meta_path = path_of(metadata)
        prior = parseString(parts[meta_path])
        cells = {n.getAttribute('r'): n for n in prior.getElementsByTagNameNS(NS, 'c')}
        if value(cells.get('A1'), shared) != OWNER:
            raise ValueError('同名核对元数据表不属于本skill，未覆盖')
        for row in prior.getElementsByTagNameNS(NS, 'row'):
            cs = children(row, 'c')
            if int(row.getAttribute('r')) > 1 and len(cs) == 3:
                record = tuple(value(c, shared) for c in cs)
                if record[0] == plan['sheet']:
                    previous[record[1]] = record[2]
                else:
                    other_records.append(record)
    else:
        meta_path = 'xl/worksheets/paymentPlanAudit.xml'
        if meta_path in parts:
            raise ValueError('核对元数据部件已被占用')
        ids = {n.getAttribute('Id') for n in children(rels.documentElement, 'Relationship')}
        rid = 'rIdPaymentPlanAudit'
        if rid in ids:
            raise ValueError('核对元数据关系已被占用')
        metadata = add(sheets, 'sheet', {'name': META, 'sheetId': max(int(s.getAttribute('sheetId')) for s in children(sheets, 'sheet'))+1, 'state': 'veryHidden'})
        metadata.setAttribute('xmlns:r', REL)
        metadata.setAttributeNS(REL, 'r:id', rid)
        add(rels.documentElement, 'Relationship', {'Id': rid, 'Type': REL+'/worksheet', 'Target': 'worksheets/paymentPlanAudit.xml'})
        types = parseString(parts['[Content_Types].xml'])
        add(types.documentElement, 'Override', {'PartName': '/'+meta_path, 'ContentType': 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'})
        parts['[Content_Types].xml'] = types.toxml(encoding='utf-8')
    data = children(ws.documentElement, 'sheetData')[0]
    rows = {int(r.getAttribute('r')): r for r in children(data, 'row')}
    for row in rows.values():
        for cell in children(row, 'c'):
            if cell.getAttribute('r').rstrip('0123456789') == 'M':
                current = value(cell, shared)
                if not previous and current:
                    raise ValueError('M列已有人工内容，未覆盖；须先确定说明列位置')
                if current in previous:
                    write(cell, previous[current])
    for cf in list(children(ws.documentElement, 'conditionalFormatting')):
        for rule in list(children(cf, 'cfRule')):
            if any(string(f) in (RULE, INFO_RULE) for f in children(rule, 'formula')):
                cf.removeChild(rule)
        if not children(cf, 'cfRule'):
            ws.documentElement.removeChild(cf)
    styles = parseString(parts['xl/styles.xml'])
    style_ids, note_ids = appearance(styles)
    notes, targets, paid_targets = instructions(plan)
    texts = dict(notes)
    texts.update({r['row']: '核对说明' for r in plan['structures'] if r['kind'] == '表头'})
    headers = {r['row'] for r in plan['structures'] if r['kind'] == '表头'}
    records = list(other_records)
    for coord, method in sorted(prefills.items()):
        col_letters = coord.rstrip('0123456789')
        row_num = int(coord[len(col_letters):])
        row = rows[row_num]
        cell = next((c for c in children(row, 'c') if c.getAttribute('r') == coord), None)
        if cell is not None and value(cell, shared):
            continue
        if cell is None:
            col_idx = column_index_from_string(col_letters)
            cell = add(row, 'c', {'r': coord})
            later = next((c for c in children(row, 'c') if c is not cell and column_index_from_string(c.getAttribute('r').rstrip('0123456789')) > col_idx), None)
            if later:
                row.insertBefore(cell, later)
        write(cell, method)
    for number, note in sorted(texts.items()):
        row = rows[number]
        cell = next((c for c in children(row, 'c') if c.getAttribute('r') == f'M{number}'), None)
        if cell is None:
            cell = add(row, 'c', {'r': f'M{number}'})
            later = next((c for c in children(row, 'c') if c is not cell and column_index_from_string(c.getAttribute('r').rstrip('0123456789')) > 13), None)
            if later:
                row.insertBefore(cell, later)
        manual = value(cell, shared)
        written = manual+'；'+note if manual else note
        write(cell, written)
        cell.setAttribute('s', str(note_ids['header' if number in headers else 'body']))
        records.append((plan['sheet'], written, manual))
    for rule_formula, addresses in ((RULE, targets), (INFO_RULE, paid_targets)):
        if not addresses:
            continue
        cf = add(ws.documentElement, 'conditionalFormatting', {'sqref': ' '.join(sorted(addresses))})
        later = next((n for n in ws.documentElement.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName in ('dataValidations', 'hyperlinks', 'printOptions', 'pageMargins', 'pageSetup', 'headerFooter', 'drawing', 'legacyDrawing', 'extLst')), None)
        if later:
            ws.documentElement.insertBefore(cf, later)
        priorities = [int(r.getAttribute('priority')) for r in ws.getElementsByTagNameNS(NS, 'cfRule') if r.hasAttribute('priority')]
        add(add(cf, 'cfRule', {'type': 'expression', 'dxfId': style_ids[rule_formula], 'priority': max(priorities, default=0)+1}), 'formula', value=rule_formula)
    cols = children(ws.documentElement, 'cols')
    if not cols:
        cols = add(ws.documentElement, 'cols')
        ws.documentElement.insertBefore(cols, data)
    else:
        cols = cols[0]
    for c in list(children(cols, 'col')):
        low, high = int(c.getAttribute('min')), int(c.getAttribute('max'))
        if low <= 13 <= high:
            for a, b in ((low, 12), (14, high)):
                if a <= b:
                    split = c.cloneNode(True)
                    split.setAttribute('min', str(a))
                    split.setAttribute('max', str(b))
                    cols.insertBefore(split, c)
            cols.removeChild(c)
    note_col = add(cols, 'col', {'min': 13, 'max': 13, 'width': 82, 'customWidth': 1})
    later = next((c for c in children(cols, 'col') if int(c.getAttribute('min')) > 13), None)
    if later:
        cols.insertBefore(note_col, later)
    dimensions = children(ws.documentElement, 'dimension')
    if dimensions and ':' in dimensions[0].getAttribute('ref'):
        end = dimensions[0].getAttribute('ref').split(':')[1]
        if len(end.rstrip('0123456789')) == 1 and end[0] < 'M':
            dimensions[0].setAttribute('ref', 'A1:M'+''.join(c for c in end if c.isdigit()))
    meta = parseString(f'<worksheet xmlns="{NS}"><sheetData/></worksheet>')
    md = children(meta.documentElement, 'sheetData')[0]
    for i, values in enumerate([(OWNER, plan['snapshot']['captured_at'], plan['month']), *records], 1):
        row = add(md, 'row', {'r': i})
        for col, v in zip('ABC', values, strict=True):
            write(add(row, 'c', {'r': f'{col}{i}'}), v)
    parts.update({path: ws.toxml(encoding='utf-8'), meta_path: meta.toxml(encoding='utf-8'),
                  'xl/styles.xml': styles.toxml(encoding='utf-8'),
                  'xl/workbook.xml': wb.toxml(encoding='utf-8'),
                  'xl/_rels/workbook.xml.rels': rels.toxml(encoding='utf-8')})
    written_cells = {c.getAttribute('r'): c.toxml() for c in parseString(parts[path]).getElementsByTagNameNS(NS, 'c')
                     if c.getAttribute('r').rstrip('0123456789') != 'M' and c.getAttribute('r') not in prefills}
    if written_cells != business_cells:
        raise ValueError('标注改变了业务单元格，未替换原件')
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+plan['source_sha256'][:12]+'-'+source.name)
    with backup.open('xb') as out:
        out.write(original)
    temp = None
    try:
        with NamedTemporaryFile(dir=source.parent, suffix='.xlsx', delete=False) as out:
            temp = Path(out.name)
        with ZipFile(temp, 'w') as archive:
            for entry in entries:
                archive.writestr(entry, parts.pop(entry.filename))
            for name, content in parts.items():
                archive.writestr(name, content)
        with ZipFile(temp) as archive:
            if archive.testzip():
                raise ValueError('标注工作簿校验失败，原件未替换')
        if sha256(source.read_bytes()).hexdigest() != plan['source_sha256']:
            raise ValueError('标注期间原表变化，未覆盖；请重新核对')
        os.replace(temp, source)
    finally:
        if temp and temp.exists():
            temp.unlink()
    return {'backup': str(backup), 'sha256': sha256(source.read_bytes()).hexdigest(),
            'rows_with_notes': len(notes), 'marked_cells': len(targets|paid_targets)}
