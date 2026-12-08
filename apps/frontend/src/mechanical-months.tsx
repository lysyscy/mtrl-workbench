import { Fragment, useState } from 'react';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import { Button, Checkbox, Input } from 'antd';
import { detailSum, mechanicalMoney } from './mechanical-api';
import type { MonthComparison, MonthlyBreakdown, NoticeComparison, ReconcilingItem, ReconciliationMode, ReconciliationState } from './mechanical-api';
import { MonthPicker } from './mechanical-fields';
import { gapClass, monthElimination, monthGap, noticeSelection, reconciliationLabels, signedMoney } from './mechanical-work-model';

export type WorkWrite = (action: string, payload: Record<string,unknown>, message: string, after?: () => void) => void;
const kinds = {usage:'班组使用', project:'项目结算', team:'班组审批'} as const;
const categories = {zero:'零租', monthly:'包月', internal:'内租'} as const;
const sourceKinds = ['usage','project','team'] as const;
type BillSet = MonthComparison['bills'];
type Diff = ReconciliationState['i8_diffs'][string];
export function Amount({value, gap = false, eliminated = false}: {value: string | null; gap?: boolean; eliminated?: boolean}) {
  const text = gap ? signedMoney(value) : mechanicalMoney(value);
  if (eliminated) return <del className="recon-money">{text}</del>;
  return <span className={gap ? 'recon-money ' + gapClass(value) : 'recon-money'}>{text}</span>;
}

type ReportItem = NoticeComparison['unmatched_reports'][number];
type SettlementNotice = NoticeComparison['unmatched_notices'][number];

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

export function NoticeTotalComparison({data, warehouse, disabled, write}: {
  data: NoticeComparison; warehouse: string; disabled: boolean; write: WorkWrite;
}) {
  const [query, setQuery] = useState('');
  const [reportKeys, setReportKeys] = useState(new Set<string>());
  const [noticeIds, setNoticeIds] = useState(new Set<number>());
  const [note, setNote] = useState('');
  const keyword = normalizeSearch(query.trim());
  const matches = (...fields: string[]) => fields.some(field => normalizeSearch(field).includes(keyword));
  const reports = data.unmatched_reports.filter(row => matches(row.month, row.label, row.amount) ||
    row.details.some(detail => matches(detail.supplier, detail.amount)));
  const notices = data.unmatched_notices.filter(row => matches(row.doc_date, row.doc_no, row.title, row.payee, row.stat_settle));
  const checkedReports = data.unmatched_reports.filter(row => reportKeys.has(row.item_key));
  const checkedNotices = data.unmatched_notices.filter(row => noticeIds.has(row.id));
  const selection = noticeSelection(checkedReports, checkedNotices);
  function clearSelection() {
    setReportKeys(new Set());
    setNoticeIds(new Set());
    setNote('');
  }
  return <section className="recon-section recon-notice-comparison" aria-label="未对平明细">
    <Input aria-label="筛选报表和通知书" placeholder="筛选月份、金额、供应商或通知书" allowClear
      value={query} onChange={event => setQuery(event.target.value)}/>
    {checkedReports.length + checkedNotices.length > 0 && <form className="recon-notice-selection" onSubmit={event => {
      event.preventDefault();
      if (!disabled && selection.canConfirm) write('notice-matches', { warehouse, note,
        report_keys: checkedReports.map(row => row.item_key), notice_ids: checkedNotices.map(row => row.id),
      }, '已确认对平。', clearSelection);
    }}>
      <span aria-live="polite">已选通知书 {mechanicalMoney(selection.notice)} 元（{checkedNotices.length} 笔） − 已选报表 {mechanicalMoney(selection.report)} 元（{checkedReports.length} 项） = 差额 {signedMoney(selection.difference)} 元</span>
      <div className="recon-inline">
        <Input aria-label="对平备注" placeholder="备注（选填）" maxLength={200} disabled={disabled} value={note}
          onChange={event => setNote(event.target.value)}/>
        <Button type="primary" htmlType="submit" disabled={disabled || !selection.canConfirm}>确认已对平</Button>
        <Button disabled={disabled} onClick={clearSelection}>清除选择</Button>
      </div>
      {!selection.canConfirm && <small>两边都需勾选，差额为 0.00 元时可确认。</small>}
    </form>}
    <div className="recon-notice-tables">
      <section className="recon-notice-card" aria-label="未对平外租报表">
        <h3>未对平外租报表 <small>{data.unmatched_reports.length} 项</small></h3>
        {reports.map(row => <div className="recon-notice-entry" key={row.item_key}>
          <Checkbox aria-label={`选择报表 ${row.month} ${row.label}`} checked={reportKeys.has(row.item_key)} disabled={disabled}
            onChange={event => setReportKeys(prev => toggleSelection(prev, row.item_key, event.target.checked))}/>
          <div className="recon-notice-record"><NoticeReportLabel row={row} withStatus/><NoticeReportDetails row={row}/></div>
          <Amount value={row.amount}/>
        </div>)}
        {!reports.length && <p className="recon-empty">{data.unmatched_reports.length ? '没有符合筛选条件的报表' : '无未对平报表'}</p>}
      </section>
      <section className="recon-notice-card" aria-label="未对平机械通知书">
        <h3>未对平机械通知书 <small>{data.unmatched_notices.length} 笔</small></h3>
        {notices.map(row => <div className="recon-notice-entry" key={row.id}>
          <Checkbox aria-label={`选择通知书 ${row.doc_no || row.title || row.id}`} checked={noticeIds.has(row.id)} disabled={disabled}
            onChange={event => setNoticeIds(prev => toggleSelection(prev, row.id, event.target.checked))}/>
          <div className="recon-notice-record"><NoticeDocumentLabel row={row}/></div>
          <Amount value={row.stat_settle}/>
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
  const reportCount = groups.reduce((count, group) => count + group.report_items.length, 0);
  const noticeCount = groups.reduce((count, group) => count + group.notices.length, 0);
  const total = detailSum(groups.map(group => group.amount)) ?? '0.00';
  const undo = (group_id: string) => write('notice-match-undo', { warehouse, group_id }, '已撤销对平。');
  return <>
    {data.stale_manual_matches.length > 0 && <section className="recon-warning recon-notice-selection" aria-label="人工对平待复核">
      <strong>人工对平待复核</strong>
      <small>所选明细已变动，请核对当前报表和通知书。</small>
      {data.stale_manual_matches.map(group => <div className="recon-inline" key={group.group_id}>
        <span>{group.note || `${group.report_keys.length} 项报表 / ${group.notice_ids.length} 笔通知书`}</span>
        <Button size="small" disabled={disabled} onClick={() => undo(group.group_id)}>撤销对平</Button>
      </div>)}
    </section>}
    <details className="recon-section recon-notice-matched">
      <summary><strong>已确定对平 {groups.length} 组</strong>
        <span>（{reportCount} 项报表 / {noticeCount} 笔通知书，共 {mechanicalMoney(total)} 元）</span>
        <span className="recon-notice-expand">· 点击展开核查</span>
        <span className="recon-notice-collapse">· 收起</span>
      </summary>
      {groups.map(group => <section className="recon-notice-group" key={group.group_id} aria-label={group.evidence_label}>
        <div className="recon-notice-group-head">
          <span className="status-tag status-positive">{group.evidence_label}</span>
          <Amount value={group.amount}/>
          {group.can_undo && <Button size="small" disabled={disabled} onClick={() => undo(group.group_id)}>撤销对平</Button>}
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
      {!groups.length && <p className="recon-empty">暂无已确定对平的记录</p>}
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
function MapBill({onSave, disabled}: {onSave: (ym: string, after: () => void) => void; disabled: boolean}) {
  const [open,setOpen] = useState(false), [ym,setYm] = useState('');
  return open ? <div className="recon-inline"><MonthPicker label="指定归属月份" value={ym} disabled={disabled} onChange={setYm}/>
    <Button size="small" disabled={!ym || disabled} onClick={()=>onSave(ym,()=>setOpen(false))}>保存归月</Button><Button size="small" type="text" disabled={disabled} onClick={()=>setOpen(false)}>取消</Button></div>
    : <Button size="small" disabled={disabled} onClick={()=>setOpen(true)}>指定月份</Button>;
}
export function MonthlyComparison({warehouse, data, diff, mode, revision, disabled, create, write, counts, items, hasDraft,
  editingMonth, editor, collapseEditor, expanded, setExpanded}: {
  warehouse:string; data:MonthlyBreakdown; diff:Diff | undefined; mode:ReconciliationMode; revision:number; disabled:boolean;
  create:(ym:string, amount:string)=>void; write:WorkWrite;
  counts: Map<string, number>; items: ReconcilingItem[]; hasDraft: (ym: string) => boolean;
  editingMonth: string | undefined; editor: ReactNode; collapseEditor: (ym: string) => void;
  expanded: Set<string>; setExpanded: Dispatch<SetStateAction<Set<string>>>;
}) {
  function toggle(key:string) {
    setExpanded(prev=>{const next=new Set(prev); if(next.has(key)) next.delete(key); else next.add(key); return next;});
  }
  const report = mode === 'report';
  const rows = data.months;
  const difference = (row: MonthComparison) => monthGap(row, mode);
  const diffRows = rows.filter(row=>row.ym === editingMonth || (report ? row.has_diff : row.has_internal_diff));
  const balanced = rows.filter(row=>row.ym !== editingMonth && difference(row) != null && Number(difference(row)) === 0);
  const unknown = rows.filter(row=>row.ym !== editingMonth && difference(row) === null);
  const history = data.i6_history, unmapped = data.unmapped_bills;
  const hasUnmapped = sourceKinds.some(k=>unmapped[k].length>0) || Object.keys(unmapped.undetailed_totals).length>0;
  const showing = (key: string) => expanded.has(key) || key === editingMonth;
  function disclose(key: string) {
    if (key === editingMonth) collapseEditor(key);
    else toggle(key);
  }
  function toggleButton(key:string, label:string) {
    return <Button type="text" className="recon-disclose" aria-expanded={showing(key)} onClick={e=>{e.stopPropagation();disclose(key);}}>{label}</Button>;
  }
  function month(row: MonthComparison) {
    const gap = difference(row);
    const left = report ? row.report.total : row.i8.usage;
    const right = report ? row.i8.usage : row.i8.settlement_plus_approval;
    const count = counts.get(row.ym) ?? 0;
    const elimination = monthElimination(row, items, mode);
    const eliminated = elimination !== null;
    return <Fragment key={row.ym}><tr className={'recon-month-row' + (eliminated ? ' recon-month-eliminated' : '')} data-month={row.ym} onClick={()=>disclose(row.ym)}>
      <th scope="row"><div className="recon-month-label">{toggleButton(row.ym,row.ym)}
        {elimination ? <span className="status-tag status-neutral">{elimination.reason}</span>
          : count > 0 && <span className="status-tag status-info">已挂 {count} 项</span>}
        {!eliminated && hasDraft(row.ym) && <span className="status-tag status-neutral">草稿</span>}</div>
        {row.has_recent_change && <small>本次抓取变动</small>}
      </th>
      <td><Amount value={left} eliminated={eliminated}/></td>
      <td><Amount value={right} eliminated={eliminated}/></td>
      <td><Amount value={gap} gap eliminated={eliminated}/></td>
      <td>{!eliminated && gap != null && gapClass(gap) !== 'recon-gap-neutral' &&
        <Button size="small" disabled={disabled} aria-expanded={editingMonth === row.ym}
          onClick={e=>{e.stopPropagation();create(row.ym,gap);}}>挂项</Button>}</td>
    </tr>{showing(row.ym) && <tr><td className="recon-inset" colSpan={5}>
      {elimination && <div className="recon-elimination-note">
        <strong>{elimination.reason}依据</strong>
        <ul>
          {elimination.assigned.map(item => <li key={item.id}>{item.note} <Amount value={item.amount} gap/></li>)}
          {elimination.clearings.map(c => <li key={c.id}>{c.itemNote}，{c.from} → {c.to}，{c.note} <Amount value={c.amount} gap/></li>)}
        </ul>
      </div>}
      <MonthDetail row={row} diff={diff} mode={mode}/>
      {editingMonth === row.ym && editor}</td></tr>}</Fragment>;
  }
  function group(key:string, title:string, content:ReactNode, value?: string | null) {
    return <><tr className="recon-month-group" onClick={()=>disclose(key)}><th colSpan={3} scope="row">{toggleButton(key,title)}</th><td>{value !== undefined && <Amount value={value} gap/>}</td><td/></tr>
      {showing(key) && content}</>;
  }
  const labels = reconciliationLabels[mode];
  return <section className="recon-section"><h3>月度对账</h3><table className="wb-native-table recon-months" aria-label="月度对账"><thead><tr>
    <th scope="col">月份</th><th scope="col">{report ? '报表金额' : labels.left}</th>
    <th scope="col">{report ? 'i8 班组使用' : labels.right}</th>
    <th scope="col" title={labels.amountHint}>{report ? '差额（i8 − 报表）' : '差额（结算＋审批 − 班组使用）'}</th>
    <th scope="col">操作</th>
  </tr></thead><tbody>{diffRows.map(month)}
    {balanced.length>0 && group('balanced','其余 '+balanced.length+' 个已对平月份',balanced.map(month),'0.00')}
    {unknown.length>0 && group('unknown','金额待补月份（'+unknown.length+'）',unknown.map(month))}
    {group('history','i6 历史期（截至 '+history.cutoff_month+'）',<>
      <tr><td colSpan={5} className="recon-inset"><div className="recon-inline">报表期初 <Amount value={history.opening_remainder}/>　历史报表 <Amount value={history.report_total}/>　固定 i6 <Amount value={history.i6}/>
        {history.i8_usage != null && <>　历史 i8 使用 <Amount value={history.i8_usage}/></>}</div>
        {history.bills && <BillList bills={history.bills} diff={diff} mode={mode}/>}</td></tr>
      {history.months.map(m=><Fragment key={m.ym}><tr className="recon-month-row" onClick={()=>disclose(m.ym)}><th scope="row">{toggleButton(m.ym,m.ym)}</th><td>{!report && <small>历史报表</small>}<Amount value={m.total}/></td><td>—</td><td>—</td><td/></tr>
        {showing(m.ym)&&<tr><td colSpan={5} className="recon-inset"><ReportParts parts={m}/></td></tr>}</Fragment>)}
    </>,report ? history.diff : undefined)}
    {hasUnmapped && group('unmapped','待核月旧单',<tr><td colSpan={5} className="recon-inset">
      <BillList bills={unmapped} diff={diff} mode={mode} map={(kind,id)=><MapBill disabled={disabled} onSave={(ym,after)=>write('i8-period-map',{revision,bills:{[warehouse+':'+kind+':'+id]:ym}},'已指定单据归属月份。',after)}/>}/>
      {sourceKinds.map(k=>unmapped.undetailed_totals[k] != null && <p key={k}>{kinds[k]}未附单据余额 <Amount value={unmapped.undetailed_totals[k] ?? null}/></p>)}
    </td></tr>)}
  </tbody></table></section>;
}
