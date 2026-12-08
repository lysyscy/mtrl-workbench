import { Fragment, useState } from 'react';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import { Button } from 'antd';
import { detailSum, mechanicalMoney } from './mechanical-api';
import type { MonthComparison, MonthlyBreakdown, NoticeMonthComparison, ReconcilingItem, ReconciliationMode, ReconciliationState } from './mechanical-api';
import { MonthPicker } from './mechanical-fields';
import { gapClass, monthElimination, monthGap, reconciliationLabels, signedMoney } from './mechanical-work-model';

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
function NoticeMonthDetail({row, items}: {row: NoticeMonthComparison; items: ReconcilingItem[]}) {
  const related = items.filter(item => item.origin_month === row.ym);
  const clearings = items.flatMap(item => item.kind === 'timing'
    ? item.clearings.filter(c => item.origin_month === row.ym || c.target_month === row.ym)
      .map(c => ({ clearing: c, item }))
    : []);
  return <>
    <div className="recon-breakdown">
      <div><h4>外租报表分项</h4><dl className="recon-parts">
        <div><dt>含税零租</dt><dd><Amount value={row.zero}/></dd></div>
        <div><dt>含税包月</dt><dd><Amount value={row.monthly}/></dd></div>
      </dl></div>
      <div className="recon-bill-groups"><h4>付款通知书</h4>
        {row.notices.length ? <table className="wb-native-table recon-bills" aria-label="本月机械付款通知书">
          <thead><tr><th scope="col">单号 / 日期</th><th scope="col">收款单位</th><th scope="col">统计结算</th></tr></thead>
          <tbody>{row.notices.map(n => <tr key={n.id}>
            <td>{n.bill_no || `#${n.id}`}<small>{n.doc_date}</small></td><td>{n.payee || '—'}</td>
            <td><Amount value={n.stat_settle}/></td>
          </tr>)}</tbody>
        </table> : <p className="muted">本月没有纳入核对的通知书。</p>}
      </div>
    </div>
    {(related.length > 0 || clearings.length > 0) && <div className="recon-elimination-note">
      <strong>本月挂项与销账</strong>
      <ul>
        {related.map(item => <li key={item.id}>
          {item.note} {item.kind !== 'clue' && <Amount value={item.remaining_amount} gap/>}
        </li>)}
        {clearings.map(({clearing, item}) => <li key={clearing.id}>
          {clearing.undone_at ? '已撤销销账' : '销账'} · {item.origin_month} → {clearing.target_month} · {clearing.note}{' '}
          <Amount value={clearing.amount} gap/>
        </li>)}
      </ul>
    </div>}
  </>;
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
  const report = mode === 'report', notice = mode === 'notice';
  const rows = notice ? data.notice_months : data.months;
  const difference = (row: MonthComparison | NoticeMonthComparison) => monthGap(row, mode);
  const diffRows = rows.filter(row=>row.ym === editingMonth || ('diff' in row ? Number(row.diff) !== 0
    : report ? row.has_diff : row.has_internal_diff));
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
  function month(row: MonthComparison | NoticeMonthComparison) {
    const gap = difference(row);
    const left = 'left' in row ? row.left : report ? row.report.total : row.i8.usage;
    const right = 'right' in row ? row.right : report ? row.i8.usage : row.i8.settlement_plus_approval;
    const count = counts.get(row.ym) ?? 0;
    const elimination = monthElimination(row, items, mode);
    const eliminated = elimination !== null;
    return <Fragment key={row.ym}><tr className={'recon-month-row' + (eliminated ? ' recon-month-eliminated' : '')} data-month={row.ym} onClick={()=>disclose(row.ym)}>
      <th scope="row"><div className="recon-month-label">{toggleButton(row.ym,row.ym)}
        {elimination ? <span className="status-tag status-neutral">{elimination.reason}</span>
          : count > 0 && <span className="status-tag status-info">已挂 {count} 项</span>}
        {!eliminated && hasDraft(row.ym) && <span className="status-tag status-neutral">草稿</span>}</div>
        {'has_recent_change' in row && row.has_recent_change && <small>本次抓取变动</small>}
      </th>
      <td><Amount value={left} eliminated={eliminated}/></td>
      <td><Amount value={right} eliminated={eliminated}/></td>
      <td><Amount value={gap} gap eliminated={eliminated}/></td>
      <td>{!eliminated && gap != null && gapClass(gap) !== 'recon-gap-neutral' &&
        <Button size="small" disabled={disabled} aria-expanded={editingMonth === row.ym}
          onClick={e=>{e.stopPropagation();create(row.ym,gap);}}>挂项</Button>}</td>
    </tr>{showing(row.ym) && <tr><td className="recon-inset" colSpan={5}>
      {!notice && elimination && <div className="recon-elimination-note">
        <strong>{elimination.reason}依据</strong>
        <ul>
          {elimination.assigned.map(item => <li key={item.id}>{item.note} <Amount value={item.amount} gap/></li>)}
          {elimination.clearings.map(c => <li key={c.id}>{c.itemNote}，{c.from} → {c.to}，{c.note} <Amount value={c.amount} gap/></li>)}
        </ul>
      </div>}
      {'notices' in row ? <NoticeMonthDetail row={row} items={items}/> : <MonthDetail row={row} diff={diff} mode={mode}/>}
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
    {notice && rows.length === 0 && <tr><td colSpan={5} className="muted">暂无外租报表或通知书结算。</td></tr>}
    {balanced.length>0 && group('balanced','其余 '+balanced.length+' 个已对平月份',balanced.map(month),'0.00')}
    {unknown.length>0 && group('unknown','金额待补月份（'+unknown.length+'）',unknown.map(month))}
    {!notice && group('history','i6 历史期（截至 '+history.cutoff_month+'）',<>
      <tr><td colSpan={5} className="recon-inset"><div className="recon-inline">报表期初 <Amount value={history.opening_remainder}/>　历史报表 <Amount value={history.report_total}/>　固定 i6 <Amount value={history.i6}/>
        {history.i8_usage != null && <>　历史 i8 使用 <Amount value={history.i8_usage}/></>}</div>
        {history.bills && <BillList bills={history.bills} diff={diff} mode={mode}/>}</td></tr>
      {history.months.map(m=><Fragment key={m.ym}><tr className="recon-month-row" onClick={()=>disclose(m.ym)}><th scope="row">{toggleButton(m.ym,m.ym)}</th><td>{!report && <small>历史报表</small>}<Amount value={m.total}/></td><td>—</td><td>—</td><td/></tr>
        {showing(m.ym)&&<tr><td colSpan={5} className="recon-inset"><ReportParts parts={m}/></td></tr>}</Fragment>)}
    </>,report ? history.diff : undefined)}
    {!notice && hasUnmapped && group('unmapped','待核月旧单',<tr><td colSpan={5} className="recon-inset">
      <BillList bills={unmapped} diff={diff} mode={mode} map={(kind,id)=><MapBill disabled={disabled} onSave={(ym,after)=>write('i8-period-map',{revision,bills:{[warehouse+':'+kind+':'+id]:ym}},'已指定单据归属月份。',after)}/>}/>
      {sourceKinds.map(k=>unmapped.undetailed_totals[k] != null && <p key={k}>{kinds[k]}未附单据余额 <Amount value={unmapped.undetailed_totals[k] ?? null}/></p>)}
    </td></tr>)}
  </tbody></table></section>;
}
