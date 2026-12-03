import { useEffect, useId, useRef, useState } from 'react';
import { Button, Input, Select } from 'antd';
import Decimal from 'decimal.js';
import { nextMonth, previewUnexplained, validAmount } from './mechanical-api';
import type { ReconcilingItem, ReconciliationMode } from './mechanical-api';
import { Amount, signedMoney } from './mechanical-months';
import type { WorkWrite } from './mechanical-months';

type Kind = ReconcilingItem['kind'];
const KIND_META: Record<Kind, {
  label: string;
  effectTag: string;
  description: string;
  originLabel: string;
  originRequired: boolean;
  noteLabel: string;
  notePlaceholder: string;
  saveLabel: string;
}> = {
  timing: {
    label: '待补平',
    effectTag: '抵扣差额',
    description: '跨月入账或延迟补报，以后平账后销账',
    originLabel: '发生月份',
    originRequired: true,
    noteLabel: '原因 / 说明',
    notePlaceholder: '例如：8月吊车费项目漏报，约定下月补录',
    saveLabel: '保存待补平项',
  },
  permanent: {
    label: '不再补平',
    effectTag: '抵扣差额',
    description: '历史遗留或口径不同，登记后不再跟踪',
    originLabel: '发生月份',
    originRequired: false,
    noteLabel: '不再补平的原因',
    notePlaceholder: '例如：历史口径差异，已核对确认不再补报',
    saveLabel: '保存不再补平项',
  },
  clue: {
    label: '待核实事项',
    effectTag: '不抵扣',
    description: '原因或金额未定，先挂提醒，查清再定',
    originLabel: '相关月份',
    originRequired: false,
    noteLabel: '待查内容',
    notePlaceholder: '例如：联系项目核实8月班组单据是否少走审批',
    saveLabel: '保存待核实事项',
  },
};
const kinds: Kind[] = ['timing', 'permanent', 'clue'];
const modes = {retrospective:'回改原月', prospective:'后续月补报'};
type ClearMode = keyof typeof modes;
type Draft = {
  kind: Kind;
  origin: string;
  expected: string;
  amount: string;
  note: string;
  item?: ReconcilingItem;
  sourceMonth?: string;
  sourceAmount?: string;
};
export function newItem(origin = '', amount = '', fromMonth = false): Draft {
  const draft: Draft = { kind: 'timing', origin, amount, expected: '', note: '' };
  return fromMonth ? { ...draft, sourceMonth: origin, sourceAmount: amount } : draft;
}

function EditItem({ initial, unexplained, disabled, save, cancel }: {
  initial: Draft;
  unexplained: string | null;
  disabled: boolean;
  save: (draft: Draft) => void;
  cancel: () => void;
}) {
  const [draft, setDraft] = useState(initial);
  const root = useRef<HTMLFormElement>(null);
  const fieldId = useId();
  useEffect(() => {
    root.current?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus({ preventScroll: true });
    root.current?.scrollIntoView({ block: 'nearest' });
  }, []);

  const field = (key: 'origin' | 'expected' | 'amount' | 'note', value: string) => setDraft(old => ({ ...old, [key]: value }));
  const meta = KIND_META[draft.kind];
  const fixedKind = draft.item?.kind === 'timing' && draft.item.clearings.some(c => !c.undone_at);
  const preview = previewUnexplained(unexplained, draft.kind, draft.amount, draft.item);
  const valid = !!draft.note.trim() && preview.kind !== 'invalid' && (!meta.originRequired || !!draft.origin);
  const expected = nextMonth(draft.origin);
  const warning = preview.kind === 'valid' && preview.signReversed;
  const after = preview.kind === 'valid' ? preview.after : preview.kind === 'clue' ? preview.unchanged : null;
  const restoresDeduction = draft.item && draft.item.kind !== 'clue';

  return <form ref={root} className="recon-editor recon-item-editor" aria-labelledby={fieldId + '-title'}
    onSubmit={e => { e.preventDefault(); if (valid && !disabled) save(draft); }}>
    <div className="recon-inline">
      <h4 id={fieldId + '-title'}>{initial.item ? '编辑挂项' : '挂项'}</h4>
      {initial.sourceMonth && initial.sourceAmount !== undefined &&
        <span className="recon-ctx-tag">来源：{initial.sourceMonth} 差额 <span className="recon-money">{signedMoney(initial.sourceAmount)}</span></span>}
    </div>
    <div className="recon-kind-grid" role="radiogroup" aria-label="处理方式" onKeyDown={e => {
      const step = ['ArrowRight', 'ArrowDown'].includes(e.key) ? 1 : ['ArrowLeft', 'ArrowUp'].includes(e.key) ? -1 : 0;
      if (!step) return;
      const radios = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('button[role="radio"]:enabled'));
      const current = radios.findIndex(radio => radio === e.target);
      if (current < 0) return;
      e.preventDefault();
      const next = radios[(current + step + radios.length) % radios.length];
      next?.focus();
      next?.click();
    }}>
      {kinds.map(kind => {
        const option = KIND_META[kind];
        const selected = draft.kind === kind;
        const locked = fixedKind && kind !== 'timing';
        return <button key={kind} type="button" role="radio" className="recon-kind-card" aria-checked={selected}
          tabIndex={selected ? 0 : -1} disabled={disabled || locked} title={locked ? '请先撤销有效销账' : undefined}
          onClick={() => setDraft(old => ({ ...old, kind }))}>
          <span className="recon-kind-top">
            <span className="recon-kind-radio" aria-hidden="true"/>
            <strong>{option.label}</strong><small className="recon-kind-pill">{option.effectTag}</small>
          </span>
          <span className="recon-kind-desc">{option.description}</span>
        </button>;
      })}
    </div>
    <div className="recon-fields">
      <label>
        <span className="recon-field-head">{meta.originLabel}{!meta.originRequired && <small className="recon-field-hint">选填</small>}</span>
        <Input type="month" required={meta.originRequired} value={draft.origin} disabled={disabled} onChange={e => field('origin', e.target.value)}/>
      </label>
      {draft.kind === 'timing' && <label>
        <span className="recon-field-head">预计补平月<small className="recon-field-hint">{expected === '次月' ? '留空默认次月' : `留空默认 ${expected}`}</small></span>
        <Input type="month" value={draft.expected} disabled={disabled} onChange={e => field('expected', e.target.value)}/>
      </label>}
      {draft.kind !== 'clue' && <label>
        <span className="recon-field-head">差异金额（元）<small className="recon-field-hint">同原始差额方向</small></span>
        <Input inputMode="decimal" value={draft.amount} disabled={disabled} onChange={e => field('amount', e.target.value)}/>
      </label>}
      <label className="recon-note">{meta.noteLabel}
        <Input placeholder={meta.notePlaceholder} value={draft.note} disabled={disabled} onChange={e => field('note', e.target.value)}/>
      </label>
    </div>
    <div className={warning ? 'recon-preview recon-preview-warn' : 'recon-preview'} role="status">
      <strong>未解释差额</strong>
      {preview.kind === 'invalid' ? <span>填写有效差异金额后可预览</span> :
        after === null ? <span>{preview.kind === 'clue' && !restoresDeduction ? '不影响差额' : '原始差额待确认'}</span> :
        preview.kind === 'clue' && !restoresDeduction ?
          <span><span className="recon-money">{signedMoney(after)}</span> 保持不变</span> :
          <span className="recon-preview-values">
            <span className="recon-money">{signedMoney(unexplained)}</span> → <span className="recon-money">{signedMoney(after)}</span>
          </span>}
      {warning && <span>挂项后剩余差额可能偏大，请核对金额和方向</span>}
    </div>
    <div className="recon-inline">
      <Button htmlType="submit" type="primary" disabled={disabled || !valid}>{meta.saveLabel}</Button>
      <Button disabled={disabled} onClick={cancel}>取消</Button>
    </div>
  </form>;
}
function ClearingForm({item,disabled,write,cancel}: {item:Extract<ReconcilingItem,{kind:'timing'}>; disabled:boolean; write:WorkWrite; cancel:()=>void}) {
  const [amount,setAmount] = useState(item.remaining_amount.replace(/^-/,''));
  const [mode,setMode] = useState<ClearMode>('retrospective'), [target,setTarget] = useState(item.origin_month), [note,setNote] = useState('');
  const valid = validAmount(amount) && new Decimal(amount).isPositive() && new Decimal(amount).lte(new Decimal(item.remaining_amount).abs()) && target && note.trim();
  return <form className="recon-editor" aria-label="销账表单" onSubmit={e=>{e.preventDefault();if(valid&&!disabled) write('reconciling-item-clear',{id:item.id,revision:item.revision,amount,mode,target_month:target,note:note.trim()},'已登记销账。',cancel);}}>
    <div className="recon-fields"><label>销账金额<Input inputMode="decimal" value={amount} disabled={disabled} onChange={e=>setAmount(e.target.value)}/></label>
      <label>补平方式<Select aria-label="补平方式" value={mode} disabled={disabled} options={Object.entries(modes).map(([value,label])=>({value,label}))}
        onChange={(next:ClearMode)=>{setMode(next);setTarget(next==='retrospective'?item.origin_month:item.expected_month);}}/></label>
      <label>入账月份<Input type="month" value={target} disabled={disabled} onChange={e=>setTarget(e.target.value)}/></label>
      <label className="recon-note">销账说明<Input value={note} disabled={disabled} onChange={e=>setNote(e.target.value)}/></label>
    </div><div className="recon-inline"><Button type="primary" htmlType="submit" disabled={disabled||!valid}>确认销账</Button><Button disabled={disabled} onClick={cancel}>取消</Button></div>
  </form>;
}
export function ItemLedger({warehouse, mode, items, unexplained, draft, edit, write, disabled}: {
  warehouse:string; mode:ReconciliationMode; items:ReconcilingItem[]; unexplained:string|null; draft:Draft|null; edit:(draft:Draft|null)=>void; write:WorkWrite; disabled:boolean;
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
      <div className="recon-entry-meta">
        <small>{KIND_META[item.kind].label}</small>
        {item.origin_month && <small>{item.origin_month}</small>}
        {item.kind === 'timing' && <>
          <small>预计 {item.expected_month} 补平</small>
          {item.status === 'open' && <small>已挂 {item.aging_months} 个月</small>}
          {item.overdue && <small className="recon-hint">已超期</small>}
        </>}
      </div>
      <strong>{item.note}</strong>{item.metadata && Object.entries({due:'约定月份',amount:'约定金额',evidence:'依据',flow:'核查进度',reply:'项目回复',mode:'处理方式',status:'历史状态',origin:'关联月份'}).map(([key,label])=>item.metadata?.[key] ? <small key={key}>{label} {String(item.metadata[key])}</small> : null)}
    </div>{item.kind!=='clue' && <div className="recon-balance"><Amount value={item.remaining_amount}/>{item.kind==='timing'&&<small>原额 {item.original_amount}</small>}</div>}
    <div className="recon-actions">
      {item.kind==='timing'&&item.status==='open'&&<><Button type="link" disabled={disabled} onClick={()=>{edit(null);setWithdraw(null);setClearing(item);}}>销账</Button>
        <Button type="link" disabled={disabled||used} title={used?'请先撤销有效销账':undefined} onClick={()=>begin(item,'permanent')}>改为不再补平</Button></>}
      {item.kind==='clue'&&<><Button type="link" disabled={disabled} onClick={()=>begin(item,'timing')}>转为差异项</Button>
        <Button type="link" disabled={disabled} onClick={()=>write('reconciling-item-save',{id:item.id,revision:item.revision,kind:'clue',completed:!item.completed},'已更新事项状态。')}>{item.completed?'重新打开':'标记完成'}</Button></>}
      {item.status!=='cleared'&&<Button type="link" disabled={disabled} onClick={()=>begin(item)}>编辑</Button>}
      {item.status!=='cleared'&&<Button type="text" disabled={disabled||used} title={used?'请先撤销有效销账':undefined} onClick={()=>{edit(null);setClearing(null);setWithdraw(item);}}>撤回</Button>}
    </div></div>
    {item.kind==='timing' && item.clearings.map(c=><div className="recon-clearing" key={c.id}>
      <div className="recon-entry-meta">
        <span>{c.undone_at ? '已撤销销账' : '已销账'}</span><span>{modes[c.mode]}</span><span>{c.target_month}</span>
        <Amount value={c.amount}/><span>{c.note}</span>
      </div>
      <div className="recon-entry-meta">
        <small>{c.operator} {c.created_at.slice(0,10)}</small>
        {c.undone_at && <small>{c.undone_by} {c.undone_at.slice(0,10)}</small>}
      </div>
      {!c.undone_at && <Button type="link" disabled={disabled} onClick={()=>write('reconciling-item-unclear',{id:item.id,revision:item.revision,clearing_id:c.id},'已撤销这笔销账。')}>撤销销账</Button>}</div>)}
    {clearing?.id===item.id&&!draft&&<ClearingForm item={clearing} disabled={disabled} write={write} cancel={()=>setClearing(null)}/>}
    {withdraw?.id===item.id&&!draft&&<div className="recon-inline">撤回这条记录？<Button disabled={disabled} onClick={()=>write('reconciling-item-delete',{id:item.id,revision:withdraw.revision},'已撤回。',()=>setWithdraw(null))}>确认撤回</Button><Button disabled={disabled} onClick={()=>setWithdraw(null)}>取消</Button></div>}
    </div>;
  }
  return <section className="recon-section" aria-label="已挂差异与待查"><h3>已挂差异与待查</h3>
    {draft&&<EditItem key={[draft.item?.id,draft.kind,draft.origin,draft.amount,draft.sourceMonth].join('|')}
      initial={draft} unexplained={unexplained} disabled={disabled} save={save} cancel={()=>edit(null)}/>}
    {active.map(entry)}{!active.length && <p className="recon-empty">暂无待补平项、不再补平项或待核实事项。</p>}
    {archived.length>0&&<details><summary>已销账（{archived.length}）</summary>{archived.map(entry)}</details>}
    {completed.length>0&&<details><summary>已完成事项（{completed.length}）</summary>{completed.map(entry)}</details>}
  </section>;
}
