import { useEffect, useRef, useState } from 'react';
import { Button, Input, Select } from 'antd';
import Decimal from 'decimal.js';
import type { ReconcilingItem, ReconciliationMode } from './mechanical-api';
import { Amount } from './mechanical-months';
import type { WorkWrite } from './mechanical-months';

type Kind = ReconcilingItem['kind'];
const names = {timing:'时间性差异', permanent:'永久性差异', clue:'待查线索'};
const modes = {retrospective:'回改原月', prospective:'后续月追补'};
type ClearMode = keyof typeof modes;
type Draft = {kind:Kind; origin:string; expected:string; amount:string; note:string; item?:ReconcilingItem};
export const newItem = (origin='',amount=''):Draft => ({kind:'timing',origin,amount,expected:'',note:''});
const validAmount = (s:string) => /^-?\d+(\.\d{1,2})?$/.test(s) && !new Decimal(s).isZero();

function EditItem({initial, disabled, save, cancel}: {initial:Draft; disabled:boolean; save:(draft:Draft)=>void; cancel:()=>void}) {
  const [draft,setDraft] = useState(initial);
  const root = useRef<HTMLFormElement>(null);
  useEffect(()=>{root.current?.querySelector<HTMLElement>('input,textarea')?.focus({preventScroll:true});root.current?.scrollIntoView({block:'nearest'});},[]);
  const field = (key: 'origin'|'expected'|'amount'|'note', value:string) => setDraft(old=>({...old,[key]:value}));
  const valid = draft.note.trim() && (draft.kind==='clue' || validAmount(draft.amount)) && (draft.kind!=='timing' || draft.origin);
  return <form ref={root} className="recon-editor" aria-label="调节项表单" onSubmit={e=>{e.preventDefault();if(valid&&!disabled) save(draft);}}>
    <h4>{initial.item?'编辑调节项或线索':'挂调节项或线索'}</h4>
    <div className="recon-fields"><label>类型<Select aria-label="类型" disabled={disabled} value={draft.kind} options={Object.entries(names).map(([value,label])=>({value,label}))}
      onChange={(kind:Kind)=>setDraft({...draft,kind})}/></label>
      <label>起因月份<Input type="month" value={draft.origin} disabled={disabled} onChange={e=>field('origin',e.target.value)}/></label>
      {draft.kind==='timing' && <label>预计核销月<Input type="month" value={draft.expected} disabled={disabled} onChange={e=>field('expected',e.target.value)}/></label>}
      {draft.kind!=='clue' && <label>调节金额<Input inputMode="decimal" value={draft.amount} disabled={disabled} onChange={e=>field('amount',e.target.value)}/></label>}
      <label className="recon-note">处理说明<Input value={draft.note} disabled={disabled} onChange={e=>field('note',e.target.value)}/></label>
    </div><div className="recon-inline"><Button htmlType="submit" type="primary" disabled={disabled||!valid}>保存{draft.kind==='clue'?'线索':'调节项'}</Button><Button disabled={disabled} onClick={cancel}>取消</Button></div>
  </form>;
}
function ClearingForm({item,disabled,write,cancel}: {item:Extract<ReconcilingItem,{kind:'timing'}>; disabled:boolean; write:WorkWrite; cancel:()=>void}) {
  const [amount,setAmount] = useState(item.remaining_amount.replace(/^-/,''));
  const [mode,setMode] = useState<ClearMode>('retrospective'), [target,setTarget] = useState(item.origin_month), [note,setNote] = useState('');
  const valid = validAmount(amount) && new Decimal(amount).isPositive() && new Decimal(amount).lte(new Decimal(item.remaining_amount).abs()) && target && note.trim();
  return <form className="recon-editor" aria-label="核销表单" onSubmit={e=>{e.preventDefault();if(valid&&!disabled) write('reconciling-item-clear',{id:item.id,revision:item.revision,amount,mode,target_month:target,note:note.trim()},'已登记核销。',cancel);}}>
    <div className="recon-fields"><label>核销金额<Input inputMode="decimal" value={amount} disabled={disabled} onChange={e=>setAmount(e.target.value)}/></label>
      <label>处理方式<Select aria-label="处理方式" value={mode} disabled={disabled} options={Object.entries(modes).map(([value,label])=>({value,label}))}
        onChange={(next:ClearMode)=>{setMode(next);setTarget(next==='retrospective'?item.origin_month:item.expected_month);}}/></label>
      <label>入账月份<Input type="month" value={target} disabled={disabled} onChange={e=>setTarget(e.target.value)}/></label>
      <label className="recon-note">核销说明<Input value={note} disabled={disabled} onChange={e=>setNote(e.target.value)}/></label>
    </div><div className="recon-inline"><Button type="primary" htmlType="submit" disabled={disabled||!valid}>确认核销</Button><Button disabled={disabled} onClick={cancel}>取消</Button></div>
  </form>;
}
export function ItemLedger({warehouse, mode, items, draft, edit, write, disabled}: {
  warehouse:string; mode:ReconciliationMode; items:ReconcilingItem[]; draft:Draft|null; edit:(draft:Draft|null)=>void; write:WorkWrite; disabled:boolean;
}) {
  const [clearing,setClearing] = useState<Extract<ReconcilingItem,{kind:'timing'}>|null>(null);
  const [withdraw,setWithdraw] = useState<ReconcilingItem|null>(null);
  const archived = items.filter(i=>i.status==='cleared'), completed = items.filter(i=>i.status==='completed');
  const active = items.filter(i=>i.status!=='cleared'&&i.status!=='completed');
  function begin(item:ReconcilingItem, kind:Kind=item.kind) {
    setClearing(null);setWithdraw(null);
    edit({item,kind,origin:item.origin_month,expected:item.kind==='timing'?item.expected_month:'',amount:item.original_amount??'',note:item.note});
  }
  function save(d:Draft) {
    write('reconciling-item-save',{id:d.item?.id,revision:d.item?.revision??0,warehouse,relation:mode,kind:d.kind,
      origin_month:d.origin,expected_month:d.expected,original_amount:d.kind==='clue'?null:d.amount,note:d.note.trim()},'已保存。',()=>edit(null));
  }
  function entry(item:ReconcilingItem) {
    const used = item.kind==='timing' && item.clearings.some(c=>!c.undone_at);
    return <div className="recon-entry" key={item.id}><div className="recon-entry-line"><div className="recon-entry-body">
      <small>{names[item.kind]}{item.origin_month && ' · '+item.origin_month}
        {item.kind==='timing' && ' · 预计 '+item.expected_month+' · 账龄 '+item.aging_months+' 月'+(item.overdue?' · 超期':'')}</small>
      <strong>{item.note}</strong>{item.metadata && Object.entries({due:'约定月份',amount:'约定金额',evidence:'依据',flow:'核查进度',reply:'项目回复',mode:'处理方式',status:'历史状态',origin:'关联月份'}).map(([key,label])=>item.metadata?.[key] ? <small key={key}>{label} {String(item.metadata[key])}</small> : null)}
    </div>{item.kind!=='clue' && <div className="recon-balance"><Amount value={item.remaining_amount}/>{item.kind==='timing'&&<small>原额 {item.original_amount}</small>}</div>}
    <div className="recon-actions">
      {item.kind==='timing'&&item.status==='open'&&<><Button type="link" disabled={disabled} onClick={()=>{edit(null);setWithdraw(null);setClearing(item);}}>核销</Button>
        <Button type="link" disabled={disabled||used} title={used?'请先撤销有效核销':undefined} onClick={()=>begin(item,'permanent')}>转为永久差异</Button></>}
      {item.kind==='clue'&&<><Button type="link" disabled={disabled} onClick={()=>begin(item,'timing')}>转为调节项</Button>
        <Button type="link" disabled={disabled} onClick={()=>write('reconciling-item-save',{id:item.id,revision:item.revision,kind:'clue',completed:!item.completed},'已更新线索状态。')}>{item.completed?'重新打开':'标记完成'}</Button></>}
      {item.status!=='cleared'&&<Button type="link" disabled={disabled} onClick={()=>begin(item)}>编辑</Button>}
      {item.status!=='cleared'&&<Button type="text" disabled={disabled||used} title={used?'请先撤销有效核销':undefined} onClick={()=>{edit(null);setClearing(null);setWithdraw(item);}}>撤回</Button>}
    </div></div>
    {item.kind==='timing' && item.clearings.map(c=><div className="recon-clearing" key={c.id}><span>{c.undone_at?'已撤销核销':'已核销'} · {modes[c.mode]} · {c.target_month} · <Amount value={c.amount}/> · {c.note}</span>
      <small>{c.operator} {c.created_at.slice(0,10)}{c.undone_at && ' · '+c.undone_by+' '+c.undone_at.slice(0,10)}</small>
      {!c.undone_at && <Button type="link" disabled={disabled} onClick={()=>write('reconciling-item-unclear',{id:item.id,revision:item.revision,clearing_id:c.id},'已撤销这笔核销。')}>撤销核销</Button>}</div>)}
    {clearing?.id===item.id&&!draft&&<ClearingForm item={clearing} disabled={disabled} write={write} cancel={()=>setClearing(null)}/>}
    {withdraw?.id===item.id&&!draft&&<div className="recon-inline">撤回这条记录？<Button disabled={disabled} onClick={()=>write('reconciling-item-delete',{id:item.id,revision:withdraw.revision},'已撤回。',()=>setWithdraw(null))}>确认撤回</Button><Button disabled={disabled} onClick={()=>setWithdraw(null)}>取消</Button></div>}
    </div>;
  }
  return <section className="recon-section" aria-label="调节项与线索"><h3>调节项与线索</h3>
    {draft&&<EditItem key={[draft.item?.id,draft.kind,draft.origin,draft.amount].join('|')} initial={draft} disabled={disabled} save={save} cancel={()=>edit(null)}/>}
    {active.map(entry)}{!active.length && <p className="recon-empty">暂无在途调节项、永久差异或待查线索。</p>}
    {archived.length>0&&<details><summary>已核销（{archived.length}）</summary>{archived.map(entry)}</details>}
    {completed.length>0&&<details><summary>已完成线索（{completed.length}）</summary>{completed.map(entry)}</details>}
  </section>;
}
