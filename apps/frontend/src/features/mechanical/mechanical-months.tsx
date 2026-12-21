import { Fragment, useState } from 'react';
import type { ReactNode } from 'react';
import { Button, Checkbox, Input } from 'antd';
import { detailSum, mechanicalMoney, noticeStartMonth } from './mechanical-api';
import type { MonthComparison, MonthlyBreakdown, NoticeComparison, NoticeTarget, ReconciliationMode, ReconciliationState } from './mechanical-api';
import { Amount, MonthPicker, validMonth } from './mechanical-fields';
import { PermanentReasonForm } from './mechanical-items';
import { gapClass, monthGap, monthOffsetSelection, noticeSelection, reconciliationLabels, signedMoney, unmappedCycleGroups } from './mechanical-work-model';

import type { WorkWrite } from './mechanical-types';
export type { WorkWrite } from './mechanical-types';
const kinds = {usage:'班组使用', project:'项目结算', team:'班组审批'} as const;
const categories = {zero:'零租', monthly:'包月', internal:'内租'} as const;
const sourceKinds = ['usage','project','team'] as const;
type BillSet = MonthComparison['bills'];
type Diff = ReconciliationState['i8_diffs'][string];
type ReportItem = NoticeComparison['matched_groups'][number]['report_items'][number];
type SettlementNotice = NoticeComparison['matched_groups'][number]['notices'][number];

function NoticeReportLabel({row, withStatus = false}: {row: ReportItem; withStatus?: boolean}) {
  return <>
    <strong>{row.month} · {row.label}</strong>
    {withStatus && <span className={`status-tag ${row.is_grace_period ? 'status-neutral' : 'status-negative'}`}>{row.status_tag}</span>}
  </>;
}

function NoticeReportDetails({row}: {row: ReportItem}) {
  if (!row.details.length) return null;
  return <details>
    <summary>表二、表三明细（{row.details.length} 项）</summary>
    <ul className="recon-notice-lines">{row.details.map(detail => <li key={detail.category + ':' + detail.supplier}>
      <span>{categories[detail.category]} · {detail.supplier || '未填供应商'}</span><Amount value={detail.amount}/>
    </li>)}</ul>
  </details>;
}

function NoticeDocumentLabel({row}: {row: SettlementNotice | NoticeComparison['excluded_notices'][number]}) {
  return <>
    <strong>{row.title || row.doc_no || `#${row.id}`}</strong>
    <small>{[row.doc_date, row.title && row.doc_no, row.payee].filter(Boolean).join(' · ')}</small>
  </>;
}

function toggleSelection<T>(selected: Set<T>, value: T, checked: boolean) {
  const next = new Set(selected);
  if (checked) next.add(value);
  else next.delete(value);
  return next;
}

const normalizeSearch = (value: string) => value.toLowerCase().replace(/[,，]/g, '');

export function filterNoticeComparison(data: NoticeComparison, query: string) {
  const keyword = normalizeSearch(query.trim());
  const matches = (...fields: string[]) => fields.some(field => normalizeSearch(field).includes(keyword));
  const reports = data.unmatched_reports.filter(row => matches(row.month, row.label, row.amount, row.remaining_amount) ||
    row.details.some(detail => matches(detail.supplier, detail.amount)));
  const notices = data.unmatched_notices.filter(row => matches(row.doc_date, row.doc_no, row.title, row.payee, row.stat_settle, row.remaining_amount));
  const suggestions = (data.suggested_matches ?? []).filter(row =>
    matches(row.month, row.amount, row.report_supplier, row.notice_payee, row.reason));
  return { reports, notices, suggestions };
}

function NoticeBalance({original, remaining}: {original: string; remaining: string}) {
  return <div className="recon-notice-balance">
    {original !== remaining && <small>原额 <Amount value={original}/></small>}
    <span>{original !== remaining && '剩余 '}<Amount value={remaining}/></span>
  </div>;
}

function noticeOrigin(date: string) {
  const month = date.slice(0, 7);
  if (!validMonth(month) || month < noticeStartMonth || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return '';
  const value = new Date(date);
  return Number.isFinite(value.getTime()) && value.toISOString().slice(0, 10) === date ? month : '';
}

export function NoticeTotalComparison({data, warehouse, disabled, write, editing, reason, changeReason,
  resolve, cancel, saved, confirmDraftChange}: {
  data: NoticeComparison; warehouse: string; disabled: boolean; write: WorkWrite;
  editing: NoticeTarget | undefined; reason: string; changeReason: (reason: string) => void;
  resolve: (target: NoticeTarget) => void; cancel: () => void; saved: () => void;
  confirmDraftChange: (change: () => void) => void;
}) {
  const [query, setQuery] = useState('');
  const [reportKeys, setReportKeys] = useState(new Set<string>());
  const [noticeIds, setNoticeIds] = useState(new Set<number>());
  const [note, setNote] = useState('');
  const { reports, notices, suggestions } = filterNoticeComparison(data, query);
  const suggestedReportKeys = new Set(suggestions.flatMap(s => s.report_keys));
  const suggestedNoticeIds = new Set(suggestions.flatMap(s => s.notice_ids));
  const checkedReports = data.unmatched_reports.filter(row => reportKeys.has(row.item_key));
  const checkedNotices = data.unmatched_notices.filter(row => noticeIds.has(row.id));
  const selection = noticeSelection(checkedReports, checkedNotices);
  function clearSelection() {
    setReportKeys(new Set());
    setNoticeIds(new Set());
    setNote('');
  }
  function resolution(target: NoticeTarget, open: boolean, origin: string, amount: string) {
    return <>
      <Button size="small" disabled={disabled || Number(amount) === 0} aria-expanded={open}
        onClick={() => open ? cancel() : resolve(target)}>不再补平</Button>
      {open && <PermanentReasonForm warehouse={warehouse} mode="notice" origin={origin} amount={amount} target={target}
        note={reason} setNote={changeReason} disabled={disabled || Number(amount) === 0} write={write} cancel={cancel} saved={() => {
          if (target.kind === 'report') setReportKeys(prev => toggleSelection(prev, target.item_key, false));
          else setNoticeIds(prev => toggleSelection(prev, target.id, false));
          saved();
        }}/>}
    </>;
  }
  return <section className="recon-section recon-notice-comparison" aria-label="未对平明细">
    <Input aria-label="筛选报表和通知书" placeholder="筛选月份、金额、供应商或通知书" allowClear
      value={query} onChange={event => setQuery(event.target.value)}/>
    {checkedReports.length + checkedNotices.length > 0 && <form className="recon-notice-selection" onSubmit={event => {
      event.preventDefault();
      if (!disabled && !selection.error) confirmDraftChange(() => write('notice-matches', { warehouse, note,
        report_keys: checkedReports.map(row => row.item_key), notice_ids: checkedNotices.map(row => row.id),
      }, selection.partial ? '已确认部分抵消。' : '已确认对平。', () => { clearSelection(); if (editing) saved(); }));
    }}>
      <span aria-live="polite">已选通知书 {mechanicalMoney(selection.notice)} 元（{checkedNotices.length} 笔） − 已选报表 {mechanicalMoney(selection.report)} 元（{checkedReports.length} 项） = 差额 {signedMoney(selection.difference)} 元</span>
      <div className="recon-inline">
        <Input aria-label="对平备注" placeholder="备注（选填）" maxLength={200} disabled={disabled} value={note}
          onChange={event => setNote(event.target.value)}/>
        <Button htmlType="button" size="small" disabled={disabled} onClick={clearSelection}>清除选择</Button>
        <Button type="primary" size="small" htmlType="submit" disabled={disabled || Boolean(selection.error)}>
          {selection.partial && !selection.error ? '确认部分抵消' : '确认已对平'}
        </Button>
      </div>
      <small aria-live="polite">{selection.error || (selection.partial && `本次抵消 ${mechanicalMoney(selection.offset)} 元。`)}</small>
    </form>}
    {suggestions.length > 0 && <section className="recon-notice-suggestions" aria-label="供应商名称核对建议">
      {suggestions.map(s => <div className="recon-notice-suggestion-row" key={s.suggestion_id}>
        <strong>{s.month} · <Amount value={s.amount}/> 元</strong>
        <div>报表「{s.report_supplier}」与通知书「{s.notice_payee}」<small>{s.reason}</small></div>
        <Button type="primary" size="small" disabled={disabled}
          onClick={() => confirmDraftChange(() => write('notice-matches', {
            warehouse, note: '确认供应商名称差异对平', report_keys: s.report_keys, notice_ids: s.notice_ids,
          }, '已确认对平。', () => { clearSelection(); if (editing) saved(); }))}>确认对平</Button>
      </div>)}
    </section>}
    <div className="recon-notice-tables">
      <section className="recon-notice-card" aria-label="未对平外租报表">
        <h3>未对平外租报表 <small>{data.unmatched_reports.length} 项</small></h3>
        {reports.map(row => <div key={row.item_key}
          className={suggestedReportKeys.has(row.item_key) ? 'recon-notice-entry recon-notice-entry-suggested' : 'recon-notice-entry'}>
          <Checkbox aria-label={`选择报表 ${row.month} ${row.label}`} checked={reportKeys.has(row.item_key)} disabled={disabled}
            onChange={event => setReportKeys(prev => toggleSelection(prev, row.item_key, event.target.checked))}/>
          <div className="recon-notice-record">
            {suggestedReportKeys.has(row.item_key) && <span className="status-tag status-pending">疑似笔误</span>}
            <NoticeReportLabel row={row} withStatus/><NoticeReportDetails row={row}/></div>
          <NoticeBalance original={row.amount} remaining={row.remaining_amount}/>
          {resolution({kind: 'report', item_key: row.item_key}, editing?.kind === 'report' && editing.item_key === row.item_key,
            row.month, row.remaining_amount.startsWith('-') ? row.remaining_amount.slice(1) : '-' + row.remaining_amount)}
        </div>)}
        {!reports.length && <p className="recon-empty">{data.unmatched_reports.length ? '没有符合筛选条件的报表' : '无未对平报表'}</p>}
      </section>
      <section className="recon-notice-card" aria-label="未对平机械通知书">
        <h3>未对平机械通知书 <small>{data.unmatched_notices.length} 笔</small></h3>
        {notices.map(row => <div key={row.id}
          className={suggestedNoticeIds.has(row.id) ? 'recon-notice-entry recon-notice-entry-suggested' : 'recon-notice-entry'}>
          <Checkbox aria-label={`选择通知书 ${row.doc_no || row.title || row.id}`} checked={noticeIds.has(row.id)} disabled={disabled}
            onChange={event => setNoticeIds(prev => toggleSelection(prev, row.id, event.target.checked))}/>
          <div className="recon-notice-record">
            {suggestedNoticeIds.has(row.id) && <span className="status-tag status-pending">疑似笔误</span>}
            <NoticeDocumentLabel row={row}/></div>
          <NoticeBalance original={row.stat_settle} remaining={row.remaining_amount}/>
          {resolution({kind: 'notice', id: row.id}, editing?.kind === 'notice' && editing.id === row.id,
            noticeOrigin(row.doc_date), row.remaining_amount)}
        </div>)}
        {!notices.length && <p className="recon-empty">{data.unmatched_notices.length ? '没有符合筛选条件的通知书' : '无未对平通知书'}</p>}
      </section>
    </div>
    {data.excluded_notices.length > 0 && <details className="recon-notice-excluded">
      <summary>已剔除 {data.excluded_notices.length} 笔通知书</summary>
      <ul className="recon-notice-lines">{data.excluded_notices.map(row => <li key={row.id}>
        <div className="recon-notice-record"><NoticeDocumentLabel row={row}/><small>{row.exclude_reason}</small></div>
        <span>统计结算 <Amount value={row.stat_settle}/> · 审批 <Amount value={row.amount_approved}/></span>
      </li>)}</ul>
    </details>}
  </section>;
}

export function NoticeMatched({data, warehouse, disabled, write}: {
  data: NoticeComparison; warehouse: string; disabled: boolean; write: WorkWrite;
}) {
  const groups = data.matched_groups;
  const reportCount = new Set(groups.flatMap(group => group.report_items.map(row => row.item_key))).size;
  const noticeCount = new Set(groups.flatMap(group => group.notices.map(row => row.id))).size;
  const total = detailSum(groups.map(group => group.amount)) ?? '0.00';
  const undo = (group_id: string, partial?: boolean) => write('notice-match-undo', { warehouse, group_id },
    partial ? '已撤销抵消。' : '已撤销对平。');
  return <>
    {data.stale_manual_matches.length > 0 && <section className="recon-warning recon-notice-selection" aria-label="人工对平与抵消待复核">
      <strong>人工对平与抵消待复核</strong>
      <small>所选明细已变动，请核对当前报表和通知书。</small>
      {data.stale_manual_matches.map(group => <div className="recon-inline" key={group.group_id}>
        <span>{group.note || `${group.report_keys.length} 项报表 / ${group.notice_ids.length} 笔通知书`}</span>
        <Button size="small" disabled={disabled} onClick={() => undo(group.group_id, group.partial)}>
          {group.partial ? '撤销抵消' : '撤销对平'}
        </Button>
      </div>)}
    </section>}
    <details className="recon-section recon-notice-matched">
      <summary><strong>已对平与抵消 {groups.length} 组</strong>
        <span>（{reportCount} 项报表 / {noticeCount} 笔通知书，共 {mechanicalMoney(total)} 元）</span>
        <span className="recon-notice-expand">· 点击展开核查</span>
        <span className="recon-notice-collapse">· 收起</span>
      </summary>
      {groups.map(group => <section className="recon-notice-group" key={group.group_id} aria-label={group.evidence_label}>
        <div className="recon-notice-group-head">
          <span className={group.match_type === 'auto_partial' ? 'status-tag status-pending' : 'status-tag status-positive'}>
            {group.evidence_label}</span>
          <span>{'partial' in group && group.partial ? '抵消 ' : ''}<Amount value={group.amount}/></span>
          {group.can_undo && <Button size="small" disabled={disabled} onClick={() => undo(group.group_id, group.partial)}>
            {group.partial ? '撤销抵消' : '撤销对平'}
          </Button>}
        </div>
        {group.note && <p>{group.note}</p>}
        <div className="recon-notice-tables">
          <div><h4>外租报表</h4>
            <ul className="recon-notice-lines">{group.report_items.map(row => <li key={row.item_key}>
              <div><NoticeReportLabel row={row}/><NoticeReportDetails row={row}/></div><Amount value={row.amount}/>
            </li>)}</ul>
          </div>
          <div><h4>机械通知书</h4>
            <ul className="recon-notice-lines">{group.notices.map(row => <li key={row.id}>
              <div className="recon-notice-record"><NoticeDocumentLabel row={row}/></div><Amount value={row.stat_settle}/>
            </li>)}</ul>
          </div>
        </div>
      </section>)}
      {!groups.length && <p className="recon-empty">暂无对平或抵消记录</p>}
    </details>
  </>;
}

type BillRow = { kind: keyof BillSet; bill: BillSet[keyof BillSet][number] };
const billAmount = ({ kind, bill }: BillRow) => (kind === 'team' ? bill.approval : bill.amount) ?? null;

function BillTable({ rows, label, diff, map }: { rows: BillRow[]; label: string; diff: Diff | undefined; map: ((kind: keyof BillSet, id: string) => ReactNode) | undefined }) {
  if (!rows.length) return <p className="muted">没有已采用的 i8 单据。</p>;
  return <table className="wb-native-table recon-bills" aria-label={label}><thead><tr>
    <th scope="col">单号 / 类型</th><th scope="col">标题</th><th scope="col">金额</th>
  </tr></thead><tbody>{rows.map(({kind,bill}) => <tr key={kind+bill.id}>
    <td>{bill.bill || bill.id}<small>{kinds[kind]}</small></td>
    <td>{bill.title || '未填标题'}{bill.cross_month_hint && <small className="recon-hint">{bill.cross_month_hint}</small>}
      {diff && [...diff.added,...diff.changed].some(d => d.kind === kind && d.id === bill.id) && <small>本次抓取变动</small>}{map?.(kind,bill.id)}</td>
    <td><Amount value={billAmount({ kind, bill })}/></td>
  </tr>)}</tbody></table>;
}
function BillList({bills, diff, mode, totals, map}: {
  bills: BillSet; diff: Diff | undefined; mode: ReconciliationMode; totals?: MonthComparison['i8']; map?: (kind: keyof BillSet, id: string) => ReactNode;
}) {
  const rows = sourceKinds.flatMap(kind => bills[kind].map(bill => ({kind,bill})));
  const usage = rows.filter(row => row.kind === 'usage');
  const reference = rows.filter(row => row.kind !== 'usage');
  function heading(label: string, group: BillRow[], subtotal?: string | null) {
    const amounts = group.map(billAmount);
    const known = amounts.every(amount => amount !== null) ? (detailSum(amounts) ?? '0.00') : null;
    const total = subtotal === undefined ? known : subtotal;
    return `${label}（${group.length} 笔，小计 ${total === null ? '待核实' : mechanicalMoney(total)+' 元'}）`;
  }
  const usageTitle = heading('班组使用', usage, totals?.usage);
  const otherTitle = heading(mode === 'report' ? '参考：项目结算 / 班组审批' : '项目结算 ＋ 班组审批', reference, totals?.settlement_plus_approval);
  return <div className="recon-bill-groups">
    <div><strong>{usageTitle}</strong><BillTable rows={usage} label="班组使用单据" diff={diff} map={map}/></div>
    {mode === 'report' ? <details open={map ? true : undefined}><summary>{otherTitle}</summary>
      <BillTable rows={reference} label="项目结算与班组审批参考单据" diff={diff} map={map}/>
    </details> : <div><strong>{otherTitle}</strong>
      {bills.project.length > 0 && bills.team.length > 0 && <small>{(['project', 'team'] as const).map(kind => heading(kinds[kind], reference.filter(row => row.kind === kind), totals?.[kind])).join('，')}</small>}
      <BillTable rows={reference} label="项目结算与班组审批单据" diff={diff} map={map}/>
    </div>}
  </div>;
}
function ReportParts({parts}: {parts: Pick<MonthComparison['report'],'zero'|'monthly'|'internal'>}) {
  return <dl className="recon-parts">{(['zero','monthly','internal'] as const).map(k => <div key={k}><dt>{categories[k]}</dt><dd><Amount value={parts[k]}/></dd></div>)}</dl>;
}
function MonthDetail({row, diff, mode}: {row: MonthComparison; diff: Diff | undefined; mode: ReconciliationMode}) {
  const changedAway = diff?.changed.filter(d => d.before_month === row.ym && d.month !== row.ym) ?? [];
  const removed = diff?.removed.filter(d => d.month === row.ym) ?? [];
  return <div className="recon-breakdown"><div><h4>报表分项</h4><ReportParts parts={row.report}/>
    {(['zero','monthly'] as const).map(k => <details key={k}><summary>{categories[k]}原始明细（{row.report.detail_counts[k]}）</summary>
      {row.report_details[k].map(r => <div className="recon-detail-line" key={r.id}><span>{String(r.device ?? '未填设备')} {String(r.date ?? '')}</span>{mechanicalMoney(r.amount)}</div>)}</details>)}
  </div><div><h4>i8 单据</h4><BillList bills={row.bills} diff={diff} mode={mode} totals={row.i8}/>
    {changedAway.map(d => <small key={d.kind+d.id}>本次抓取变动 · {d.bill || d.id} 转入 {d.month}</small>)}
    {removed.map(d => <small key={d.kind+d.id}>本次抓取变动 · 已移除 {d.bill || d.id}（{kinds[d.kind]}）</small>)}
  </div></div>;
}
function MapBill({onSave, disabled, buttonLabel = '指定月份'}: {onSave: (ym: string, after: () => void) => void; disabled: boolean; buttonLabel?: string}) {
  const [open,setOpen] = useState(false), [ym,setYm] = useState('');
  return open ? <div className="recon-inline"><MonthPicker label="指定归属月份" value={ym} disabled={disabled} onChange={setYm}/>
    <Button size="small" disabled={!ym || disabled} onClick={()=>onSave(ym,()=>setOpen(false))}>保存归月</Button><Button size="small" type="text" disabled={disabled} onClick={()=>setOpen(false)}>取消</Button></div>
    : <Button size="small" disabled={disabled} onClick={()=>setOpen(true)}>{buttonLabel}</Button>;
}
export function MonthlyComparison({warehouse, mode, data, diff, revision, disabled, write, create, counts, hasDraft,
  editingMonth, editor}: {
  warehouse: string; mode: 'report' | 'internal'; data: MonthlyBreakdown; diff: Diff | undefined;
  revision: number; disabled: boolean; write: WorkWrite; create: (ym: string) => void;
  counts: Map<string, number>; hasDraft: (ym: string) => boolean;
  editingMonth: string | undefined; editor: ReactNode;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [selected, setSelected] = useState<string[]>([]);
  const report = mode === 'report';
  const rows = data.months;
  const difference = (row: MonthComparison) => monthGap(row, mode);
  const diffRows = rows.filter(row => gapClass(difference(row)) !== 'recon-gap-neutral');
  const balanced = rows.filter(row => difference(row) !== null && gapClass(difference(row)) === 'recon-gap-neutral');
  const unknown = rows.filter(row => difference(row) === null);
  const offsets = data.month_offsets.filter(row => row.relation === mode);
  const checked = diffRows.filter(row => selected.includes(row.ym));
  const selection = monthOffsetSelection(checked, mode);
  const history = data.i6_history, unmapped = data.unmapped_bills;
  const hasUnmapped = sourceKinds.some(k => unmapped[k].length > 0) || Object.keys(unmapped.undetailed_totals).length > 0;
  const showing = (key: string) => expanded.has(key);
  function disclose(key: string) {
    setExpanded(previous => {
      const next = new Set(previous);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }
  function toggleButton(key: string, label: string) {
    return <Button type="text" className="recon-disclose" aria-expanded={showing(key)} onClick={e => {
      e.stopPropagation(); disclose(key);
    }}>{label}</Button>;
  }
  function month(row: MonthComparison) {
    const gap = difference(row);
    const raw = report ? row.report_diff : row.internal_diff;
    const left = report ? row.report.total : row.i8.usage;
    const right = report ? row.i8.usage : row.i8.settlement_plus_approval;
    const unmatched = gapClass(gap) !== 'recon-gap-neutral';
    const picked = checked.some(month => month.ym === row.ym);
    const count = counts.get(row.ym) ?? 0;
    return <Fragment key={row.ym}>
      <tr className="recon-month-row" data-month={row.ym} onClick={() => disclose(row.ym)}>
        <th scope="row">
          <div className="recon-month-label">
            {unmatched && <Checkbox aria-label={`选择 ${row.ym} 跨月抵消`} checked={picked}
              disabled={disabled || (!picked && checked.length === 2)} onClick={e => e.stopPropagation()}
              onChange={e => setSelected(e.target.checked ? [...checked.map(month => month.ym), row.ym]
                : checked.filter(month => month.ym !== row.ym).map(month => month.ym))}/>}
            {toggleButton(row.ym, row.ym)}
            {count > 0 && <span className="status-tag status-info">{count} 项记录</span>}
            {hasDraft(row.ym) && <span className="status-tag status-neutral">草稿</span>}
          </div>
          {row.has_recent_change && <small>本次抓取变动</small>}
        </th>
        <td><Amount value={left}/></td><td><Amount value={right}/></td><td><Amount value={gap} gap/></td>
        <td>{unmatched && <Button size="small" disabled={disabled} aria-expanded={editingMonth === row.ym}
          onClick={e => { e.stopPropagation(); create(row.ym); }}>不再补平</Button>}</td>
      </tr>
      {unmatched && editingMonth === row.ym && <tr><td className="recon-inset" colSpan={5}>{editor}</td></tr>}
      {showing(row.ym) && <tr><td className="recon-inset" colSpan={5}>
        {raw !== gap && <p>原始差额 <Amount value={raw} gap/> 元</p>}
        <MonthDetail row={row} diff={diff} mode={mode}/>
      </td></tr>}
    </Fragment>;
  }
  function group(key:string, title:string, content:ReactNode, value?: string | null) {
    return <><tr className="recon-month-group" onClick={()=>disclose(key)}><th colSpan={3} scope="row">{toggleButton(key,title)}</th><td>{value !== undefined && <Amount value={value} gap/>}</td><td/></tr>
      {showing(key) && content}</>;
  }
  const labels = reconciliationLabels[mode];
  return <section className="recon-section"><h3>月度对账</h3>
    {checked.length > 0 && <div className="recon-inline recon-preview" role="status">
      {selection ? <span>可跨月抵消 {mechanicalMoney(selection.amount)} 元（
        {selection.negative_ym} {selection.negative_after === '0.00' ? '归零' : '余 ' + signedMoney(selection.negative_after)}，
        {selection.positive_ym} {selection.positive_after === '0.00' ? '归零' : '余 ' + signedMoney(selection.positive_after)}）</span>
        : <span>请选择一个负差额月份和一个正差额月份。</span>}
      <Button htmlType="button" size="small" disabled={disabled} onClick={() => setSelected([])}>取消选择</Button>
      {selection && <Button htmlType="button" size="small" type="primary" disabled={disabled} onClick={() => write('month-offsets', {
        warehouse, relation: mode, negative_ym: selection.negative_ym, positive_ym: selection.positive_ym, amount: selection.amount,
      }, '已跨月抵消。', () => setSelected([]))}>跨月抵消</Button>}
    </div>}
    <table className="wb-native-table recon-months" aria-label="月度对账"><thead><tr>
    <th scope="col">月份</th><th scope="col">{report ? '报表金额' : labels.left}</th>
    <th scope="col">{report ? 'i8 班组使用' : labels.right}</th>
    <th scope="col" title={labels.amountHint}>剩余差额</th>
    <th scope="col">操作</th>
  </tr></thead><tbody>{diffRows.map(month)}
    {unknown.length>0 && group('unknown','金额待补月份（'+unknown.length+'）',unknown.map(month))}
    {group('history','i6 历史期（截至 '+history.cutoff_month+'）',<>
      <tr><td colSpan={5} className="recon-inset"><div className="recon-inline">报表期初 <Amount value={history.opening_remainder}/>　历史报表 <Amount value={history.report_total}/>　固定 i6 <Amount value={history.i6}/>
        {history.i8_usage != null && <>　历史 i8 使用 <Amount value={history.i8_usage}/></>}</div>
        {history.bills && <BillList bills={history.bills} diff={diff} mode={mode}/>}</td></tr>
      {history.months.map(m=><Fragment key={m.ym}><tr className="recon-month-row" onClick={()=>disclose(m.ym)}><th scope="row">{toggleButton(m.ym,m.ym)}</th><td>{!report && <small>历史报表</small>}<Amount value={m.total}/></td><td>—</td><td>—</td><td/></tr>
        {showing(m.ym)&&<tr><td colSpan={5} className="recon-inset"><ReportParts parts={m}/></td></tr>}</Fragment>)}
    </>,report ? history.diff : undefined)}
    {hasUnmapped && group('unmapped','待归月单据',<tr><td colSpan={5} className="recon-inset">
      {unmappedCycleGroups(unmapped).map(({ periodKey, periodName, count }) => (
        <div className="recon-inline" key={periodKey}>
          <span>原周期 {periodName || '—'}，周期键 {periodKey}（{count} 笔）</span>
          <MapBill buttonLabel="按周期键归月" disabled={disabled}
            onSave={(ym, after) => write('i8-period-map', { revision, cycle_keys: { [periodKey]: ym } }, '已按周期键指定归属月份。', after)}/>
        </div>
      ))}
      <BillList bills={unmapped} diff={diff} mode={mode} map={(kind,id)=><MapBill disabled={disabled} onSave={(ym,after)=>write('i8-period-map',{revision,bills:{[warehouse+':'+kind+':'+id]:ym}},'已指定单据归属月份。',after)}/>}/>
      {sourceKinds.map(k=>unmapped.undetailed_totals[k] != null && <p key={k}>{kinds[k]}未附单据余额 <Amount value={unmapped.undetailed_totals[k] ?? null}/></p>)}
    </td></tr>)}
  </tbody></table>
    {gapClass(data.outside_months[mode]) !== 'recon-gap-neutral' && <p className="muted">
      未分摊到月的净差 <Amount value={data.outside_months[mode]} gap/> 元
    </p>}
    {(balanced.length > 0 || offsets.length > 0) && <details className="recon-section">
      <summary>已对平 / 已抵消月份（{balanced.length} 个月）{offsets.some(offset => offset.stale) && '，有抵消待复核'}</summary>
      {offsets.map(offset => <div className="recon-entry recon-inline" key={offset.offset_id}>
        <span>{offset.negative_ym} 与 {offset.positive_ym} 抵消 <Amount value={offset.amount}/> 元</span>
        {offset.note && <span>{offset.note}</span>}
        {offset.stale && <span className="status-tag status-pending">余额已变化，抵消未生效</span>}
        <Button size="small" disabled={disabled} onClick={() => write('month-offset-undo', {
          warehouse, offset_id: offset.offset_id,
        }, '已撤销抵消。')}>撤销抵消</Button>
      </div>)}
      {balanced.length > 0 && <table className="wb-native-table recon-months" aria-label="已对平或已抵消月份">
        <thead><tr><th scope="col">月份</th><th scope="col">{report ? '报表金额' : labels.left}</th>
          <th scope="col">{report ? 'i8 班组使用' : labels.right}</th><th scope="col">剩余差额</th><th scope="col">操作</th>
        </tr></thead><tbody>{balanced.map(month)}</tbody>
      </table>}
    </details>}
  </section>;
}
