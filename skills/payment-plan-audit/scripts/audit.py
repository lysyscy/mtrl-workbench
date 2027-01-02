"""Read a plan, reuse the workbench rules, annotate issues in the original file."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from unicodedata import normalize

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from snapshot import capture, configure, validate
from annotate import META, annotate
from projects import context, decisions


def norm(value):
    return re.sub(r'[\s：:（）()/、]', '', str(value or ''))


ALIASES = {
    'project': ('项目', '项目名称', '工程名称'),
    'doc_no': ('单据号', '单据编码', '付款单号', '材料：其他支出付资产处/贸易公司（编号）',
               '外租机械：付款通知书（编号）'),
    'flow_amount': ('该流程金额', '流程金额'),
    'planned_amount': ('本月预付款金额', '本月计划付款金额'),
    'payee': ('收款单位',), 'pay_method': ('付款方式', '支付方式'),
    'remark': ('备注',), 'pay_date': ('付款时间',),
}
FIELD_OF = {norm(label): key for key, labels in ALIASES.items() for label in labels}
METHODS = {'现汇': '现汇', '现金': '现汇', '电汇': '现汇',
           '银行承兑': '银行承兑', '银承': '银行承兑', '承兑': '银行承兑',
           '商业承兑': '商业承兑', '商承': '商业承兑', '供应链': '供应链', '其他': '其他'}


def text(value):
    return '' if value is None else str(value).strip()


def read_plan(source, month, sheet_name=None):
    from app.core.money import amount_text, to_money
    digest = sha256(source.read_bytes()).hexdigest()
    formulas = load_workbook(source, data_only=False)
    values = load_workbook(source, data_only=True)
    try:
        candidates = []
        for ws in values:
            if any({'doc_no', 'flow_amount', 'planned_amount'} <= {
                    FIELD_OF.get(norm(c.value)) for c in row}
                   for row in ws.iter_rows(max_row=min(12, ws.max_row))):
                candidates.append(ws.title)
        chosen = sheet_name or (candidates[0] if len(candidates) == 1 else None)
        if chosen not in values.sheetnames:
            raise ValueError(f'请用--sheet明确核对表；可识别候选：{candidates}')
        ws, fs = values[chosen], formulas[chosen]
        rows, structures, warnings = [], [], []
        header, project, title_cell = {}, '', ''
        project_rows, subtotal_rows = [], []

        def total_check(n, detail, kind):
            for key in ('flow_amount', 'planned_amount'):
                col = header.get(key)
                if col is None or not detail:
                    continue
                observed = ws.cell(n, col + 1).value
                if observed is None and fs.cell(n, col + 1).value is None:
                    continue
                known = [r[key] for r in detail]
                if any(r[key] is None and key not in r['blank_amounts'] for r in detail):
                    warnings.append({'cell': f'{chosen}!{get_column_letter(col+1)}{n}',
                                     'amount_field': key,
                                     'issue': f'{kind}包含缺失金额，无法独立验证', 'expected': None,
                                     'observed': text(observed)})
                    continue
                try:
                    got = to_money(amount_text(observed))
                except ValueError:
                    warnings.append({'cell': f'{chosen}!{get_column_letter(col+1)}{n}',
                                     'amount_field': key,
                                     'issue': f'{kind}金额无有效值', 'expected': None,
                                     'observed': text(observed)})
                    continue
                expected = sum((Decimal(v or '0') for v in known), Decimal('0.00'))
                if got != expected:
                    warnings.append({'cell': f'{chosen}!{get_column_letter(col+1)}{n}',
                                     'amount_field': key,
                                     'issue': f'{kind}与独立明细合计不符', 'expected': str(expected),
                                     'observed': str(got), 'difference': str(expected-got),
                                     'formula': text(fs.cell(n, col+1).value)})

        for n in range(1, fs.max_row + 1):
            raw = [c.value for c in fs[n]]
            if not any(v is not None for v in raw):
                continue
            vals = [c.value for c in ws[n]]
            fields = {FIELD_OF[norm(v)]: i for i, v in enumerate(vals) if norm(v) in FIELD_OF}
            first = text(vals[0])
            if '付款计划' in first and '项目' in first:
                project = first.split('项目', 1)[0].strip()
                title_cell = f'{chosen}!A{n}'
                header, project_rows, subtotal_rows = {}, [], []
                kind = '项目标题'
            elif {'flow_amount', 'planned_amount', 'doc_no'} <= fields.keys():
                header = fields
                kind = '表头'
            elif fields and all(v is None or norm(v) in FIELD_OF for v in vals):
                kind = '表头续行'
            elif header:
                def cell(key, _vals=vals, _header=header):
                    return _vals[_header[key]] if key in _header else None
                doc = text(cell('doc_no'))
                label = re.sub(r'[\s：:]', '', doc)
                if label in ('小计', '合计', '总计', '大合计'):
                    kind = '小计' if label == '小计' else '项目合计'
                    total_check(n, subtotal_rows if kind == '小计' else project_rows, kind)
                    if kind == '小计':
                        subtotal_rows = []
                elif n == fs.max_row and not any(vals[:4]) and any(
                        fs.cell(n, header[k]+1).data_type == 'f'
                        for k in ('flow_amount', 'planned_amount')):
                    kind = '全表总计'
                    total_check(n, rows, kind)
                elif any(cell(k) is not None for k in ('doc_no', 'payee', 'flow_amount', 'planned_amount')):
                    kind = '明细'
                    issues = []
                    item = {'sheet': chosen, 'row': n, 'project': text(cell('project')) or project,
                            'project_title_cell': title_cell, 'doc_no': doc,
                            'cells': {key: f'{get_column_letter(col+1)}{n}' for key, col in header.items()},
                            'payee': text(cell('payee')), 'pay_method_raw': text(cell('pay_method')),
                            'pay_method': METHODS.get(text(cell('pay_method')), ''),
                            'remark': text(cell('remark')), 'hidden': bool(fs.row_dimensions[n].hidden),
                            'original': {get_column_letter(i+1): text(v) for i, v in enumerate(vals) if v is not None},
                            'formulas': {c.coordinate: c.value for c in fs[n] if c.data_type == 'f'}}
                    item['blank_amounts'] = []
                    for key in ('flow_amount', 'planned_amount'):
                        if cell(key) is None and fs.cell(n, header[key]+1).data_type != 'f':
                            item['blank_amounts'].append(key)
                        try:
                            amount = to_money(amount_text(cell(key)))
                            if amount < 0:
                                raise ValueError('负金额')
                            item[key] = str(amount)
                        except ValueError:
                            item[key] = None
                            issues.append(f'{ALIASES[key][0]}缺失或无效')
                    if len(re.findall(r'[A-Za-z]{2,}\d{6,}', doc)) > 1:
                        issues.append('同格多个单据号，未自动拆分')
                    if not item['project']:
                        issues.append('项目未识别')
                    item['cells'].setdefault('project', title_cell.rsplit('!', 1)[-1] or f'A{n}')
                    if not item['pay_method']:
                        issues.append('付款方式为空或需人工确认')
                    item['input_issues'] = issues
                    rows.append(item)
                    project_rows.append(item)
                    subtotal_rows.append(item)
                else:
                    kind = '待确认行'
            else:
                kind = '待确认行'
            structures.append({'sheet': chosen, 'row': n, 'kind': kind,
                               'content': ' | '.join(text(v) for v in vals if v is not None)})
        if not rows:
            raise ValueError('未识别出明细，请确认表与列结构，原件未改动')
        return {'source': str(source), 'source_sha256': digest, 'month': month, 'sheet': chosen,
                'not_audited_sheets': [s for s in values.sheetnames if s not in (chosen, META)],
                'rows': rows, 'structures': structures, 'source_warnings': warnings}
    finally:
        formulas.close()
        values.close()
        if sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError('核对期间原文件发生变化，请重新核对')


def payee_key(value):
    return ' '.join(normalize('NFKC', text(value)).split()).casefold()


def needs_method_history(row):
    cell = row['cells'].get('pay_method')
    return bool(cell and not row['pay_method_raw'] and cell not in row['formulas'])


def load_method_history(plan, *, offline=False, server=None, session_file=None):
    from remote import call

    if not any((needs_method_history(row) or row.get('pay_method') == '现汇') and (row.get('payee') or row.get('remark'))
               for row in plan['rows']):
        return '未查询', []
    if offline:
        return '离线复核未查付款流水', []
    try:
        response = call('/api/m05/flows?year_month=&status=effective',
                        server=server, session_file=session_file)
        if (not isinstance(response, dict) or response.get('year_month') != ''
                or response.get('status') != 'effective' or response.get('paginated') is not False
                or not isinstance(response.get('rows'), list)):
            raise ValueError('付款流水返回范围不完整')
        required = {'status', 'payee', 'pay_method', 'pay_date', 'project_id'}
        if any(not isinstance(flow, dict) or not required <= flow.keys() for flow in response['rows']):
            raise ValueError('付款流水返回字段不完整')
    except (ValueError, OSError):
        return '付款流水查询失败', []
    return '已查询', response['rows']


def enrich_excluded_details(snapshot, *, server=None, session_file=None, offline=False):
    if offline:
        return
    notices = snapshot.get('notices') or []
    need = [n for n in notices if 'jc_supplier' not in n or ((n.get('excluded') or n.get('i8_revoked')) and 'bill_name' not in n)]
    if not need:
        return
    import remote
    try:
        response = remote.call('/api/m03/notice-list?period=', server=server, session_file=session_file)
    except (ValueError, OSError):
        return
    items = response.get('items') if isinstance(response, dict) else None
    if not isinstance(items, list):
        return
    by_id = {item.get('notice_id'): item for item in items if isinstance(item, dict) and item.get('notice_id') is not None}
    for n in need:
        info = by_id.get(n.get('id'))
        if info:
            if 'bill_name' not in n:
                n['bill_name'] = text(info.get('bill_name'))
                n['exclude_source'] = text(info.get('exclude_source'))
            if 'jc_supplier' not in n:
                n['jc_supplier'] = text(info.get('jc_supplier'))


def method_history_index(flows, notice_suppliers=None):
    index = defaultdict(list)
    suppliers = notice_suppliers or {}
    for flow in flows:
        if flow['status'] != 'effective':
            continue
        payee = payee_key(flow['payee'])
        jc_sup = payee_key(suppliers.get(flow.get('notice_id'), ''))
        method = METHODS.get(text(flow['pay_method']))
        try:
            paid_on = date.fromisoformat(flow['pay_date'])
        except (TypeError, ValueError):
            continue
        if not method:
            continue
        entry = (flow['project_id'], method, paid_on.isoformat())
        if payee and payee not in GENERIC_PAYEES:
            index[payee].append(entry)
        if jc_sup and jc_sup != payee:
            index[jc_sup].append(entry)
    return index


GENERIC_PAYEES = {'资产处', '资产处集中采购', '集团公司资产管理部集采户', '集采', '贸易公司', '集团公司贸易公司'}


def extract_payee_candidates(payee_raw, remark_raw):
    payee = text(payee_raw)
    remark = text(remark_raw)
    candidates = []
    seen = set()

    def push(name):
        name = text(name)
        key = payee_key(name)
        if key and key not in GENERIC_PAYEES and key not in seen:
            seen.add(key)
            candidates.append(name)

    for match in re.findall(r'[（(]([^）)]+)[）)]', payee):
        if not re.fullmatch(r'[A-Za-z0-9_-]+', match.strip()):
            push(match)
    if '/' in payee:
        for part in payee.split('/')[1:]:
            push(part)
    if '-' in payee:
        head, _, tail = payee.partition('-')
        if any(tag in head for tag in ('资产处', '集采', '贸易')):
            push(tail)
    if remark:
        push(remark)
        for token in re.split(r'[、，,；;/\s（）()]+', remark):
            push(token)
    return candidates


def resolve_payee_history(payee_raw, remark_raw, history, *, jc_supplier=''):
    jc_key = payee_key(jc_supplier)
    if jc_key and jc_key not in GENERIC_PAYEES:
        if jc_key in history:
            return text(jc_supplier), history[jc_key]
    raw_key = payee_key(payee_raw)
    if raw_key and raw_key not in GENERIC_PAYEES and raw_key in history:
        return text(payee_raw), history[raw_key]
    candidates = extract_payee_candidates(payee_raw, remark_raw)
    if jc_key and jc_key not in GENERIC_PAYEES:
        candidates = [text(jc_supplier), *[c for c in candidates if payee_key(c) != jc_key]]
    for cand in candidates:
        key = payee_key(cand)
        if key in history:
            return cand, history[key]
    for cand in candidates:
        key = payee_key(cand)
        if len(key) < 2:
            continue
        hits = [k for k in history if key in k]
        if len(hits) == 1:
            return cand, history[hits[0]]
    if raw_key in GENERIC_PAYEES:
        return (candidates[0] if candidates else text(payee_raw)), ()
    if candidates and ('/' in text(payee_raw) or '集采' in text(payee_raw)):
        return candidates[0], ()
    return text(payee_raw), history.get(raw_key, ())


def suggest_notices(row, expected_id, notices, *, to_money):
    if expected_id is None or not row.get('flow_amount'):
        return []
    try:
        target_amount = Decimal(row['flow_amount'])
    except (ValueError, TypeError, ArithmeticError):
        return []
    if target_amount <= 0:
        return []
    payee_hint = payee_key(row.get('resolved_payee') or row.get('payee') or '')
    matches = []
    for item in notices:
        if item.get('excluded') or item.get('i8_revoked'):
            continue
        if item.get('ownership_id') != expected_id:
            continue
        if text(item.get('bill_no')) == row.get('doc_no'):
            continue
        if to_money(item.get('approved')) != target_amount:
            continue
        unpaid = to_money(item.get('approved')) - to_money(item.get('paid'))
        item_payee = payee_key(item.get('payee') or '')
        payee_score = 1 if (payee_hint and item_payee and (payee_hint in item_payee or item_payee in payee_hint)) else 0
        matches.append((1 if unpaid > 0 else 0, payee_score, item.get('id') or 0, {
            'bill_no': text(item.get('bill_no')),
            'approved': str(item.get('approved')),
            'unpaid': str(unpaid),
            'payee': text(item.get('payee')),
        }))
    if not matches:
        return []
    if any(m[0] == 1 for m in matches):
        matches = [m for m in matches if m[0] == 1]
    matches.sort(key=lambda m: (m[0], m[1], m[2]), reverse=True)
    return [m[3] for m in matches[:3]]


def method_candidates(history, project_id):
    latest = {}
    for paid_project, method, paid_on in history:
        if project_id is None or paid_project is None:
            scope = '项目未核定'
        else:
            scope = '本项目' if paid_project == project_id else '其他项目'
        key = (scope, method)
        latest[key] = max(paid_on, latest.get(key, ''))
    return [{'scope': scope, 'method': method, 'last_paid_on': paid_on}
            for (scope, method), paid_on in sorted(latest.items(), key=lambda item: item[1], reverse=True)]


def compare(plan, snapshot, project_map=None, confirmed_method_rows=(), *,
            method_history=None, include_zero_planned_rows=()):
    from app.core.payment_contracts import is_compatible_pay_method
    from app.mod04_plan.domain import NoticeAmounts, ProjectBrief, audit_rows, match_project
    from app.core.money import to_money
    validate(snapshot)
    selected = decisions(project_map, snapshot, plan)
    plan['project_decisions'] = list(selected.values())
    by_doc = defaultdict(list)
    for notice in snapshot['notices']:
        by_doc[text(notice['bill_no'])].append(notice)
    projects = [ProjectBrief(**{k: p.get(k) for k in ('id', 'disp', 'warehouse_name', 'name_full')},
                             keywords=tuple(p.get('match_keywords') or ())) for p in snapshot['projects']]
    views = {doc: NoticeAmounts(doc, to_money(ns[0]['approved']), to_money(ns[0]['paid']))
             for doc, ns in by_doc.items() if len(ns) == 1 and doc}
    inputs = [dict(r, year_month=plan['month']) for r in plan['rows']]
    results = audit_rows(inputs, views)
    confirmed = set(confirmed_method_rows)
    zero_rows = set(include_zero_planned_rows)
    detail_rows = {r['row'] for r in plan['rows']}
    if not zero_rows <= detail_rows:
        raise ValueError('零金额回写的行号不在本次明细中，请核对原表行号')
    if not confirmed <= detail_rows:
        raise ValueError('确认例外的行号不在本次明细中，请核对原表行号')
    history_status, flows = method_history or ('未查询', [])
    notice_suppliers = {n['id']: text(n.get('jc_supplier')) for n in snapshot['notices'] if n.get('jc_supplier')}
    history = method_history_index(flows, notice_suppliers)
    changes = []
    for row, result in zip(plan['rows'], results, strict=True):
        hits = by_doc.get(row['doc_no'], [])
        n = hits[0] if len(hits) == 1 else None
        jc_sup = text((n or {}).get('jc_supplier'))
        match = match_project(row['project'], projects)
        choice = selected.get(row['project'])
        expected_id = choice['project_id'] if choice is not None else match.project_id
        row['project_match'] = next((p.disp or p.warehouse_name for p in projects if p.id == expected_id), '待确认')
        row['project_match_reason'] = choice['reason'] if choice else '现有规则匹配'
        if needs_method_history(row):
            resolved_payee, matched_flows = resolve_payee_history(row['payee'], row.get('remark', ''), history, jc_supplier=jc_sup)
            row['resolved_payee'] = resolved_payee if resolved_payee and resolved_payee != text(row['payee']) else ''
            row['method_history_status'] = history_status if (row['payee'] or resolved_payee) else '缺收款单位，无法查付款流水'
            row['method_candidates'] = method_candidates(matched_flows, expected_id)
        row['acceptance_history'] = None
        if row.get('pay_method') == '现汇' and history:
            acc_payee, acc_flows = resolve_payee_history(row['payee'], row.get('remark', ''), history, jc_supplier=jc_sup)
            acc_dates = [paid_on for _, m, paid_on in acc_flows if m in ('银行承兑', '商业承兑', '承兑')]
            if acc_dates:
                row['acceptance_history'] = {
                    'payee': acc_payee if acc_payee != text(row['payee']) else '',
                    'last_paid_on': max(acc_dates),
                }
        row['audit_result'] = result
        if len(hits) > 1:
            row['input_issues'].append('系统单据号不唯一，未选择其中一条')
        if any('多个单据号' in s or '金额缺失' in s or '金额缺失或无效' in s for s in row['input_issues']):
            row['audit_result'] = '输入待核对'
        row['system'] = n
        row['jc_unlinked'] = bool(
            n and payee_key(n.get('payee')) in GENERIC_PAYEES
            and 'jc_contract' in n and n.get('jc_contract') is None
            and not n.get('excluded') and not n.get('i8_revoked')
        )
        need_suggest = (
            row['audit_result'] in ('金额不符', '无单据号')
            or (row['audit_result'] == '单据号查不到' and not str(row.get('doc_no') or '').strip().upper().startswith('QTZC'))
            or (row['audit_result'] == '重复上报' and n is not None and row.get('flow_amount') and to_money(n['approved']) != to_money(row['flow_amount']))
        )
        row['candidate_notices'] = suggest_notices(row, expected_id, snapshot['notices'], to_money=to_money) if need_suggest else []
        row['system_owner'] = next((p.disp or p.warehouse_name or f'#{p.id}' for p in projects
                                    if n and p.id == n.get('ownership_id')), '未归属')
        if expected_id is None and '项目未识别' not in row['input_issues']:
            row['input_issues'].append('项目未识别')
        elif n and expected_id is not None and n.get('ownership_id') != expected_id:
            row['input_issues'].append('项目未唯一对应系统通知书归属')
        if n and (n.get('excluded') or n.get('i8_revoked')):
            row['input_issues'].append('系统通知书已剔除或撤单')
        contract = (n or {}).get('jc_contract')
        row['method_exception_confirmed'] = False
        row['method_prefill'] = ''
        method_problem = ('工作台集采合同付款方式上下文缺失，请重新取得系统快照核实'
                          if n and 'jc_contract' not in n else None)
        if contract and contract.get('method_conflict'):
            if row['pay_method'] and row['row'] in confirmed:
                row['method_exception_confirmed'] = True
            else:
                method_problem = '多合同付款方式冲突，待人工核实'
        elif contract and row['pay_method']:
            method = contract.get('payment_method') or ''
            cno = contract.get('contract_no') or ''
            suffix = f'（{cno}）' if cno else ''
            if not is_compatible_pay_method(method, row['pay_method']):
                problem = (f'工作台集采合同付款方式未填写{suffix}，待核实' if not method else
                           f"工作台集采合同付款方式为{method}{suffix}，计划为{row['pay_method']}，请核对")
                if row['row'] in confirmed:
                    row['method_exception_confirmed'] = True
                else:
                    method_problem = problem
        elif needs_method_history(row) and not row['pay_method_raw'] and row.get('method_candidates'):
            unique_methods = {c['method'] for c in row['method_candidates']}
            if len(unique_methods) == 1:
                only_method = next(iter(unique_methods))
                contract_method = (contract or {}).get('payment_method') or ''
                if not contract_method or is_compatible_pay_method(contract_method, only_method):
                    row['method_prefill'] = only_method
        row['final_status'] = ('核对通过' if row['audit_result'] == '完全匹配' and not row['input_issues']
                               else '待人工核对')
        row['month_payments'] = []
        monthly = defaultdict(Decimal)
        for payment in (n or {}).get('payments', []):
            try:
                paid_date = date.fromisoformat(payment['pay_date'])
            except (ValueError, TypeError):
                continue
            if paid_date.strftime('%Y-%m') == plan['month']:
                monthly[paid_date.isoformat()] += to_money(payment['amount'])
        row['month_payments'] = [{'pay_date': day, 'amount': str(total)} for day, total in sorted(monthly.items())]
        row['plan_already_paid'] = (bool(monthly) and not row['input_issues']
                                   and result in ('完全匹配', '超过未付')
                                   and Decimal(row['planned_amount'] or '0') > 0
                                   and sum(monthly.values()) >= Decimal(row['planned_amount']))
        if row['plan_already_paid']:
            row['final_status'] = '本月已付'
        elif method_problem:
            row['input_issues'].append(method_problem)
            row['final_status'] = '待人工核对'
        planned = Decimal(row['planned_amount'] or 0)
        allow_zero = planned == 0 and row['row'] in zero_rows
        eligible = (n and row['audit_result'] == '完全匹配' and not row['input_issues']
                    and not row['plan_already_paid'] and (planned > 0 or allow_zero))
        row['method_action'] = '待人工处理'
        if eligible:
            old = n.get('planned_pay_method') or ''
            row['method_action'] = '无需变更' if old == row['pay_method'] else '可预览回写'
            if old != row['pay_method']:
                changes.append({'id': n['id'], 'bill_no': n['bill_no'],
                                'ownership_id': n.get('ownership_id'), 'old': old,
                                'new': row['pay_method'], 'source_row': row['row'],
                                **({'allow_zero_planned': True} if allow_zero else {}),
                                'source_method': row['pay_method_raw'],
                                'jc_contract': contract, 'method_exception_confirmed': row['method_exception_confirmed'],
                                'approved': n['approved'], 'paid': n['paid'],
                                'flow_amount': row['flow_amount'], 'planned_amount': row['planned_amount']})
    if len({c['id'] for c in changes}) != len(changes):
        raise ValueError('回写候选重复定位同一通知书')
    plan['snapshot'] = {k: snapshot[k] for k in ('captured_at', 'scope', 'database_fingerprint', 'method_column_available')}
    plan['summary'] = {'rows': len(plan['rows']), 'projects': len({r['project'] for r in plan['rows']}),
                       'planned_total': str(sum((Decimal(r['planned_amount']) for r in plan['rows']
                                                if r['planned_amount'] is not None), Decimal('0.00'))),
                       'results': dict(Counter(r['audit_result'] for r in plan['rows'])),
                       'row_status': dict(Counter(r['final_status'] for r in plan['rows'])),
                       'with_input_issues': sum(bool(r['input_issues']) for r in plan['rows']),
                       'method_changes': len(changes)}
    return {'schema': 1, 'source': plan['source'], 'source_sha256': plan['source_sha256'],
            'month': plan['month'], 'sheet': plan['sheet'], 'snapshot': plan['snapshot'], 'changes': changes}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repo', help='仅开发时使用本地仓库规则；普通使用无需此参数')
    ap.add_argument('--server')
    ap.add_argument('--session-file')
    ap.add_argument('--source', required=True)
    ap.add_argument('--month', required=True)
    ap.add_argument('--sheet')
    ap.add_argument('--snapshot')
    ap.add_argument('--prepare', action='store_true', help='只生成项目匹配上下文，原表不标注')
    ap.add_argument('--include-zero-planned-row', action='append', type=int, default=[],
                    help='允许指定原Excel行在本月计划金额为零时预览回写付款方式，可重复传入')
    ap.add_argument('--confirm-method-row', action='append', type=int, default=[], help='仅对用户明确确认的特殊付款方式行使用，可重复传入原Excel行号')
    ap.add_argument('--project-map', help='Agent根据当前项目清单给出的匹配决策JSON')
    ap.add_argument('--output-dir', required=True)
    args = ap.parse_args()
    configure(args.repo)
    if not args.prepare and not args.project_map:
        raise ValueError('请先用--prepare取得当前项目清单，由AI给出--project-map后再标注原表')
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', args.month):
        raise ValueError('月份须为YYYY-MM')
    source = Path(args.source).resolve()
    output = Path(args.output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    for name in ('audit.json', 'snapshot.json', 'method-preview.json', 'context.json'):
        if (output/name).exists() or output/name == source:
            raise ValueError('本次输出已存在，请使用新的独立输出目录')
    snapshot = (json.loads(Path(args.snapshot).read_text(encoding='utf-8')) if args.snapshot
                else capture(server=args.server, session_file=args.session_file))
    validate(snapshot)
    enrich_excluded_details(snapshot, server=args.server, session_file=args.session_file, offline=bool(args.snapshot))
    plan = read_plan(source, args.month, args.sheet)
    if args.prepare:
        for name, data in [('snapshot.json', snapshot), ('context.json', context(plan, snapshot))]:
            (output/name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'context': str(output/'context.json'), 'source_unchanged': True}, ensure_ascii=False))
        return
    plan['snapshot_origin'] = '离线复核，沿用旧快照' if args.snapshot else '本次系统接口只读快照'
    mapping = json.loads(Path(args.project_map).read_text(encoding='utf-8')) if args.project_map else None
    history = load_method_history(plan, offline=bool(args.snapshot), server=args.server,
                                  session_file=args.session_file)
    preview = compare(plan, snapshot, mapping, args.confirm_method_row, method_history=history,
                      include_zero_planned_rows=args.include_zero_planned_row)
    plan['input_source_sha256'] = plan['source_sha256']
    backups = (Path(args.repo)/'var/backups/payment-plan-audit' if args.repo
               else Path.home()/'.mtrl-workbench/backups/payment-plan-audit')
    plan['annotation'] = annotate(plan, backups)
    plan['source_sha256'] = preview['source_sha256'] = plan['annotation']['sha256']
    for name, data in [('audit.json', plan), ('snapshot.json', snapshot), ('method-preview.json', preview)]:
        (output/name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    if sha256(source.read_bytes()).hexdigest() != plan['source_sha256']:
        raise ValueError('标注后原文件再次变化，请重新核对')
    print(json.dumps({'summary': plan['summary'], 'output': str(output), 'annotation': plan['annotation'],
                      'preview_sha256': sha256((output/'method-preview.json').read_bytes()).hexdigest()}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit(f'核对未完成：{type(exc).__name__}；请检查文件及本次输出；原表可能已标注，未写入系统数据库') from None
