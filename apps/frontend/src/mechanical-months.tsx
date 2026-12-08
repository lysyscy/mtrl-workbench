import { Fragment, useState } from 'react';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import { Button, Input } from 'antd';
import { detailSum, mechanicalMoney, noticeStartMonth } from './mechanical-api';
import type { MonthComparison, MonthlyBreakdown, NoticeComparison, NoticeRelation, ReconcilingItem, ReconciliationMode, ReconciliationState } from './mechanical-api';
import { MonthPicker } from './mechanical-fields';
import { gapClass, monthElimination, monthGap, noticeOverdueSignal, reconciliationLabels, signedMoney } from './mechanical-work-model';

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

type NoticeTableRow = NoticeComparison['notices'][number] | NoticeComparison['excluded_notices'][number];
function NoticeRows({rows, empty}: {rows: NoticeTableRow[]; empty: string}) {
  return <tbody>{rows.map(row => <tr key={row.id}>
    <th scope="row">{row.doc_date}</th>
    <td>{row.bill_no || `#${row.id}`}{row.title && <small>{row.title}</small>}</td>
    <td>{row.payee || '—'}{'exclude_reason' in row && <small>{row.exclude_reason}</small>}</td>
    <td className="recon-notice-amount"><Amount value={row.stat_settle}/>
      {'amount_approved' in row && <small>审批 <Amount value={row.amount_approved}/></small>}</td>
  </tr>)}
    {!rows.length && <tr><td className="muted" colSpan={4}>{empty}</td></tr>}
  </tbody>;
}

const noticeColumns = ['单据日期', '单号 / 标题', '收款单位', '统计结算'];
const normalizeSearch = (value: string) => value.toLowerCase().replace(/[,，]/g, '');
export function NoticeTotalComparison({data, relation}: {data: NoticeComparison; relation: NoticeRelation}) {
  const [query, setQuery] = useState('');
  const keyword = normalizeSearch(query.trim());
  const matches = (...fields: (string | null)[]) => fields.some(field => normalizeSearch(field ?? '').includes(keyword));
  const reportMonths = data.report_months.flatMap(row => {
    if (!keyword || matches(row.ym, row.zero, row.monthly, row.total)) return [row];
    const details = row.details.filter(detail => matches(detail.supplier, detail.amount));
    return details.length ? [{ ...row, details }] : [];
  });
  const byNotice = (row: NoticeTableRow) => !keyword || matches(row.doc_date, row.bill_no, row.title, row.payee, row.stat_settle,
    ...('exclude_reason' in row ? [row.amount_approved, row.exclude_reason] : []));
  const notices = data.notices.filter(byNotice);
  const excluded = data.excluded_notices.filter(byNotice);
  const overdue = noticeOverdueSignal(relation);
  const reportTitle = `外租报表明细（自 ${noticeStartMonth} 起）`;
  const noticeTitle = `机械付款通知书明细（自 ${noticeStartMonth} 起）`;
  const totalLabel = keyword ? '合计（全部）' : '合计';
  const noMatch = '没有匹配的记录。';
  const noticeHeader = <thead><tr>{noticeColumns.map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>;
  return <section className="recon-section recon-notice-comparison" aria-label="外租报表与付款通知书">
    {overdue && <p className="recon-warning">{overdue} 元（截至 {relation.due_cutoff} 的报表）</p>}
    {data.supplier_hints.length > 0 && <div className="recon-warning recon-notice-hints">
      <strong>供应商差额（同月明细与通知书）</strong>
      <ul>{data.supplier_hints.map(hint => <li key={hint.ym + hint.supplier}>
        {hint.ym} {hint.supplier} · 报表 <Amount value={hint.report_amount}/> · 通知书 <Amount value={hint.notice_amount}/>
        {' · 差额 '}<Amount value={hint.diff} gap/>
      </li>)}</ul>
    </div>}
    {data.excluded_notices.length > 0 && <p className="recon-notice-excluded-note">有 {data.excluded_notices.length} 笔已剔除通知书，详见通知书明细下方。</p>}
    <Input aria-label="筛选报表和通知书" placeholder="筛选供应商、标题、月份或金额" allowClear value={query}
      onChange={event => setQuery(event.target.value)}/>
    <div className="recon-notice-tables">
      <div className="recon-table-scroll" role="region" aria-label={reportTitle} tabIndex={0}>
        <table className="wb-native-table recon-notice-table recon-notice-report">
          <caption>{reportTitle}</caption>
          <thead><tr>{['月份', '含税零租', '含税包月', '外租小计'].map(column => <th scope="col" key={column}>{column}</th>)}</tr></thead>
          <tbody>{reportMonths.map(row => <Fragment key={row.ym}>
            <tr>
              <th scope="row">{row.ym}{row.in_grace && <span className="status-tag status-neutral">宽限内</span>}</th>
              <td className="recon-notice-amount"><Amount value={row.zero}/></td>
              <td className="recon-notice-amount"><Amount value={row.monthly}/></td>
              <td className="recon-notice-amount"><Amount value={row.total}/></td>
            </tr>
            {row.details.length > 0 && <tr><td colSpan={4}>
              <details key={keyword ? 'filtered' : 'all'} open={Boolean(keyword)}>
                <summary>{row.ym} 供应商明细（{row.details.length}）</summary>
                <ul>{row.details.map(detail => <li key={detail.category + detail.supplier}>
                  <span>{categories[detail.category]} · {detail.supplier || '未填供应商'}</span><Amount value={detail.amount}/>
                </li>)}</ul>
              </details>
            </td></tr>}
          </Fragment>)}
            {!reportMonths.length && <tr><td className="muted" colSpan={4}>{keyword ? noMatch : '暂无外租报表。'}</td></tr>}
          </tbody>
          <tfoot><tr><th scope="row" colSpan={3}>{totalLabel}</th><td className="recon-notice-amount"><Amount value={relation.left}/></td></tr></tfoot>
        </table>
      </div>
      <div>
        <div className="recon-table-scroll" role="region" aria-label={noticeTitle} tabIndex={0}>
          <table className="wb-native-table recon-notice-table">
            <caption>{noticeTitle}</caption>
            {noticeHeader}
            <NoticeRows rows={notices} empty={keyword ? noMatch : '暂无纳入核对的通知书。'}/>
            <tfoot><tr><th scope="row" colSpan={3}>{totalLabel}</th><td className="recon-notice-amount"><Amount value={relation.right}/></td></tr></tfoot>
          </table>
        </div>
        {data.excluded_notices.length > 0 && <details className="recon-notice-excluded">
          <summary>已剔除通知书（{keyword ? `${excluded.length} / ` : ''}{data.excluded_notices.length}）</summary>
          <div className="recon-table-scroll" role="region" aria-label="已剔除通知书" tabIndex={0}>
            <table className="wb-native-table recon-notice-table" aria-label="已剔除通知书">{noticeHeader}
              <NoticeRows rows={excluded} empty={noMatch}/>
            </table>
          </div>
        </details>}
      </div>
    </div>
  </section>;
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
    <th scope="col">月份</th><th scope="col">{report ? '报表金额' : labels.left}</th><th scope="col">{report ? 'i8 班组使用' : labels.right}</th><th scope="col">差额</th><th scope="col">操作</th>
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
