import { Fragment, useState } from 'react';
import type { ReactNode } from 'react';
import { Button, Input } from 'antd';
import { mechanicalMoney } from './mechanical-api';
import type { MonthComparison, MonthlyBreakdown, ReconciliationMode, ReconciliationState } from './mechanical-api';

export type WorkWrite = (action: string, payload: Record<string,unknown>, message: string, after?: () => void) => void;
const kinds = {usage:'班组使用', project:'项目结算', team:'班组审批'} as const;
const categories = {zero:'零租', monthly:'包月', internal:'内租'} as const;
const sourceKinds = ['usage','project','team'] as const;
type BillSet = MonthComparison['bills'];
type Diff = ReconciliationState['i8_diffs'][string];
export function signedMoney(value: string | null) {
  return (value != null && Number(value) > 0 ? '+' : '') + mechanicalMoney(value);
}
export function Amount({value, gap = false}: {value: string | null; gap?: boolean}) {
  return <span className={'recon-money' + (gap && value != null && Number(value) !== 0 ? ' recon-gap' : '')}>{gap ? signedMoney(value) : mechanicalMoney(value)}</span>;
}
function BillList({bills, diff, map}: {bills: BillSet; diff: Diff | undefined; map?: (kind: keyof BillSet, id: string) => ReactNode}) {
  const rows = sourceKinds.flatMap(kind => bills[kind].map(bill => ({kind,bill})));
  if (!rows.length) return <p className="muted">没有已采用的 i8 单据。</p>;
  return <table className="wb-native-table recon-bills" aria-label="i8 单据"><thead><tr>
    <th scope="col">单号 / 类型</th><th scope="col">标题</th><th scope="col">金额</th>
  </tr></thead><tbody>{rows.map(({kind,bill}) => <tr key={kind+bill.id}>
    <td>{bill.bill || bill.id}<small>{kinds[kind]}</small></td>
    <td>{bill.title || '未填标题'}{bill.cross_month_hint && <small className="recon-hint">{bill.cross_month_hint}</small>}
      {diff && [...diff.added,...diff.changed].some(d => d.kind === kind && d.id === bill.id) && <small>本次抓取变动</small>}{map?.(kind,bill.id)}</td>
    <td><Amount value={(kind === 'team' ? bill.approval : bill.amount) ?? null}/></td>
  </tr>)}</tbody></table>;
}
function ReportParts({parts}: {parts: Pick<MonthComparison['report'],'zero'|'monthly'|'internal'>}) {
  return <dl className="recon-parts">{(['zero','monthly','internal'] as const).map(k => <div key={k}><dt>{categories[k]}</dt><dd><Amount value={parts[k]}/></dd></div>)}</dl>;
}
function MonthDetail({row, diff}: {row: MonthComparison; diff: Diff | undefined}) {
  const changedAway = diff?.changed.filter(d => d.before_month === row.ym && d.month !== row.ym) ?? [];
  const removed = diff?.removed.filter(d => d.month === row.ym) ?? [];
  return <div className="recon-breakdown"><div><h4>报表分项</h4><ReportParts parts={row.report}/>
    {(['zero','monthly'] as const).map(k => <details key={k}><summary>{categories[k]}原始明细（{row.report.detail_counts[k]}）</summary>
      {row.report_details[k].map(r => <div className="recon-detail-line" key={r.id}><span>{String(r.device ?? '未填设备')} {String(r.date ?? '')}</span>{mechanicalMoney(r.amount)}</div>)}</details>)}
  </div><div><h4>i8 单据</h4><BillList bills={row.bills} diff={diff}/>
    {changedAway.map(d => <small key={d.kind+d.id}>本次抓取变动 · {d.bill || d.id} 转入 {d.month}</small>)}
    {removed.map(d => <small key={d.kind+d.id}>本次抓取变动 · 已移除 {d.bill || d.id}（{kinds[d.kind]}）</small>)}
  </div></div>;
}
function MapBill({onSave, disabled}: {onSave: (ym: string, after: () => void) => void; disabled: boolean}) {
  const [open,setOpen] = useState(false), [ym,setYm] = useState('');
  return open ? <div className="recon-inline"><Input aria-label="指定归属月份" type="month" value={ym} disabled={disabled} onChange={e=>setYm(e.target.value)}/>
    <Button size="small" disabled={!ym || disabled} onClick={()=>onSave(ym,()=>setOpen(false))}>保存归月</Button><Button size="small" type="text" disabled={disabled} onClick={()=>setOpen(false)}>取消</Button></div>
    : <Button type="link" size="small" disabled={disabled} onClick={()=>setOpen(true)}>指定月份</Button>;
}
export function MonthlyComparison({warehouse, data, diff, mode, revision, disabled, create, write}: {
  warehouse:string; data:MonthlyBreakdown; diff:Diff | undefined; mode:ReconciliationMode; revision:number; disabled:boolean;
  create:(ym:string, amount:string)=>void; write:WorkWrite;
}) {
  const [expanded,setExpanded] = useState<Set<string>>(()=>new Set());
  function toggle(key:string) {
    setExpanded(prev=>{const next=new Set(prev); if(next.has(key)) next.delete(key); else next.add(key); return next;});
  }
  const report = mode === 'report', difference = (row:MonthComparison) => report ? row.report_diff : row.internal_diff;
  const diffRows = data.months.filter(row=>report ? row.has_diff : row.has_internal_diff);
  const balanced = data.months.filter(row=>difference(row) != null && Number(difference(row)) === 0);
  const unknown = data.months.filter(row=>difference(row) === null);
  const history = data.i6_history, unmapped = data.unmapped_bills;
  const hasUnmapped = sourceKinds.some(k=>unmapped[k].length>0) || Object.keys(unmapped.undetailed_totals).length>0;
  function toggleButton(key:string, label:string) {
    return <Button type="text" className="recon-disclose" aria-expanded={expanded.has(key)} onClick={e=>{e.stopPropagation();toggle(key);}}>{label}</Button>;
  }
  function month(row:MonthComparison) {
    const gap = difference(row);
    return <Fragment key={row.ym}><tr className="recon-month-row" data-month={row.ym} onClick={()=>toggle(row.ym)}>
      <th scope="row">{toggleButton(row.ym,row.ym)}{row.has_recent_change&&<small>本次抓取变动</small>}</th><td><Amount value={report ? row.report.total : row.i8.usage}/></td>
      <td><Amount value={report ? row.i8.usage : row.i8.settlement_plus_approval}/></td>
      <td><div className="recon-difference"><Amount value={gap} gap/>{gap != null && Number(gap) !== 0 &&
        <Button size="small" disabled={disabled} onClick={e=>{e.stopPropagation();create(row.ym,gap);}}>挂项</Button>}</div></td>
    </tr>{expanded.has(row.ym) && <tr><td className="recon-inset" colSpan={4}><MonthDetail row={row} diff={diff}/></td></tr>}</Fragment>;
  }
  function group(key:string, title:string, content:ReactNode, value?: string | null) {
    return <><tr className="recon-month-group" onClick={()=>toggle(key)}><th colSpan={3} scope="row">{toggleButton(key,title)}</th><td>{value !== undefined && <Amount value={value} gap/>}</td></tr>
      {expanded.has(key) && content}</>;
  }
  return <section className="recon-section"><h3>月度对账</h3><table className="wb-native-table recon-months" aria-label="月度对账"><thead><tr>
    <th scope="col">月份</th><th scope="col">{report?'报表金额':'班组使用'}</th><th scope="col">{report?'i8 班组使用':'结算＋审批'}</th><th scope="col">差额</th>
  </tr></thead><tbody>{diffRows.map(month)}
    {balanced.length>0 && group('balanced','其余 '+balanced.length+' 个已对平月份',balanced.map(month),'0.00')}
    {unknown.length>0 && group('unknown','金额待补月份（'+unknown.length+'）',unknown.map(month))}
    {group('history','i6 历史期（截至 '+history.cutoff_month+'）',<>
      <tr><td colSpan={4} className="recon-inset"><div className="recon-inline">报表期初 <Amount value={history.opening_remainder}/>　历史报表 <Amount value={history.report_total}/>　固定 i6 <Amount value={history.i6}/>
        {history.i8_usage != null && <>　历史 i8 使用 <Amount value={history.i8_usage}/></>}</div>
        {history.bills && <BillList bills={history.bills} diff={diff}/>}</td></tr>
      {history.months.map(m=><Fragment key={m.ym}><tr className="recon-month-row" onClick={()=>toggle(m.ym)}><th>{toggleButton(m.ym,m.ym)}</th><td colSpan={3}>历史报表 <Amount value={m.total}/></td></tr>
        {expanded.has(m.ym)&&<tr><td colSpan={4} className="recon-inset"><ReportParts parts={m}/></td></tr>}</Fragment>)}
    </>,report ? history.diff : undefined)}
    {hasUnmapped && group('unmapped','待核月旧单',<tr><td colSpan={4} className="recon-inset">
      <BillList bills={unmapped} diff={diff} map={(kind,id)=><MapBill disabled={disabled} onSave={(ym,after)=>write('i8-period-map',{revision,bills:{[warehouse+':'+kind+':'+id]:ym}},'已指定单据归属月份。',after)}/>}/>
      {sourceKinds.map(k=>unmapped.undetailed_totals[k] != null && <p key={k}>{kinds[k]}未附单据余额 <Amount value={unmapped.undetailed_totals[k] ?? null}/></p>)}
    </td></tr>)}
  </tbody></table></section>;
}
