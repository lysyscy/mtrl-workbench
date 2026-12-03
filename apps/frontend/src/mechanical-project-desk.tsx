import { useState } from 'react';
import { Button } from 'antd';
import type { ReconciliationState, ReconciliationMode } from './mechanical-api';
import { mechanicalMoney as money } from './mechanical-api';
import { MonthlyComparison, Amount, signedMoney } from './mechanical-months';
import type { WorkWrite } from './mechanical-months';
import { ItemLedger, newItem } from './mechanical-items';

type Project = ReconciliationState['projects'][number];
const tiers = ['有未解释差额','超期或待核实','待补平未超期','已对平及其他'];

export function ProjectQueue({data, projects, mode, current, choose, disabled}: {
  data:ReconciliationState; projects:Project[]; mode:ReconciliationMode; current:string; choose:(wh:string)=>void; disabled:boolean;
}) {
  const [folded,setFolded] = useState<number[]>([4]);
  return <div className="recon-queue"><div className="recon-queue-head"><h3>项目</h3><small>未解释差额</small></div>
    {tiers.map((name,index)=>{
      const tier=index+1, list=projects.filter(p=>p.tier===tier);
      if(!list.length) return null;
      return <section key={tier}><Button type="text" className="recon-tier recon-disclose" aria-expanded={!folded.includes(tier)}
        onClick={()=>setFolded(prev=>prev.includes(tier)?prev.filter(n=>n!==tier):[...prev,tier])}>{name}<span>{list.length}</span></Button>
        {!folded.includes(tier) && list.map(p=>{
          const rel=data.relations.find(r=>r.warehouse===p.warehouse&&r.relation===mode)!;
          const other=data.relations.find(r=>r.warehouse===p.warehouse&&r.relation!==mode)!;
          const items=data.reconciling_items.filter(i=>i.warehouse===p.warehouse&&i.relation===mode);
          const clues=items.filter(i=>i.kind==='clue'&&!i.completed).length;
          const months=data.monthly[p.warehouse]!.months.filter(m=>mode==='report'?m.has_diff:m.has_internal_diff).length;
          const docs=data.billDifferences.filter(d=>d.warehouse===p.warehouse&&!d.ignored).length;
          const parts=[rel.needs_clearing_review&&'待确认销账',items.some(i=>i.overdue)&&'待补平已超期',
            rel.i8_source_status==='no-records'&&'本次i8来源无记录',rel.missing_reasons[0],months&&months+'个月有差',clues&&clues+' 条待核实',
            other.unexplained!=null&&Number(other.unexplained)!==0&&(mode==='report'?'i8内部 ':'报表 ')+signedMoney(other.unexplained),docs&&docs+'笔单据两额不同'].filter(Boolean);
          const summary=[...new Set(parts)].slice(0,2).join('，') || (p.tier===3?'待补平跟踪中':p.has_data?'已对平':'尚未录入');
          return <Button type="text" key={p.warehouse} className="recon-project" aria-current={current===p.warehouse} disabled={disabled} onClick={()=>choose(p.warehouse)}>
            <span className="recon-project-line"><strong title={p.name}>{p.name}</strong><Amount gap value={rel.unexplained}/></span>
            <small title={summary}>{summary}</small></Button>;
        })}</section>;
    })}{!projects.length&&<p className="muted">没有匹配的项目。</p>}
  </div>;
}

export function ProjectDesk({data, project, mode, disabled, write, initialize, fetch, fetchBlocked}: {
  data:ReconciliationState; project:Project; mode:ReconciliationMode; disabled:boolean; write:WorkWrite;
  initialize:()=>void; fetch:()=>void; fetchBlocked:boolean;
}) {
  const [draft,setDraft] = useState<Parameters<typeof ItemLedger>[0]['draft']>(null);
  const wh=project.warehouse, report=mode==='report';
  const r=data.relations.find(row=>row.warehouse===wh&&row.relation===mode)!;
  const items=data.reconciling_items.filter(i=>i.warehouse===wh&&i.relation===mode);
  const docs=data.billDifferences.filter(d=>d.warehouse===wh);
  const term=(name:string,value:string|null,gap=false)=><span className="recon-term">{name} <Amount value={value} gap={gap}/></span>;
  return <div className="recon-desk"><header className="recon-header"><h2>{project.name}</h2>
    <div className="recon-equation" aria-label="累计核对等式">{term(report?'报表':'班组使用',r.left)} − {term(report?'i6与i8':'结算＋审批',r.right)} = {term('原始差额',r.raw,true)}
      <span className="recon-allocation">{term('待补平',r.open_timing_total)}{term('不再补平',r.permanent_total)}{term('未解释',r.unexplained,true)}</span></div>
    <div className="recon-actions"><Button type="primary" disabled={disabled} onClick={()=>setDraft(newItem())}>＋ 挂项</Button>
      <Button type="link" disabled={fetchBlocked} onClick={fetch}>更新i8</Button>
      {data.history_bases.some(b=>b.warehouse===wh&&b.can_initialize)&&<Button type="link" disabled={disabled} onClick={initialize}>补齐累计起点</Button>}</div>
  </header>
  {!!r.missing_reasons.length&&<div className="recon-missing">{r.missing_reasons.map(reason=><span key={reason}>{reason}</span>)}
    {report && r.left===null && r.recorded_total!==null && <span>已录入报表 {money(r.recorded_total)}（{r.recorded_months.join('、')}）</span>}
    {report && r.right===null && r.i8_usage!==null && <span>已采用i8 {money(r.i8_usage)}</span>}</div>}
  {r.needs_clearing_review&&<p role="status" className="recon-warning">原始差额已变化，仍有待补平项未销账。请核实入账月份并逐笔确认销账。</p>}
  <MonthlyComparison warehouse={wh} mode={mode} data={data.monthly[wh]!} diff={data.i8_diffs[wh]} revision={data.cycle_map.revision} disabled={disabled} write={write} create={(ym,amount)=>setDraft(newItem(ym,amount,true))}/>
  <ItemLedger warehouse={wh} mode={mode} items={items} unexplained={r.unexplained} draft={draft} edit={setDraft} write={write} disabled={disabled}/>
  {!!docs.length&&<section className="recon-section"><h3>单据两额不同</h3>{docs.map(d=><div key={d.fact} className="recon-entry-line recon-document"><div><strong>{d.bill||d.id}</strong><small>{d.periodName||d.periodKey}</small></div>
    {term('结算',d.settlement)}{term('审批',d.approval)}{term('差额',d.difference,true)}<Button type="link" disabled={disabled}
      onClick={()=>write('document-ignore',{warehouse:wh,document_id:d.document_id,fact:d.fact,revision:d.revision,undo:d.ignored},d.ignored?'已恢复该单提醒。':'已忽略该单差额。')}>{d.ignored?'撤销忽略':'忽略此单差额'}</Button></div>)}</section>}
  </div>;
}
