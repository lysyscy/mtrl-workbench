import { useEffect, useId, useRef, useState } from 'react';
import { Button, Input, Popconfirm, Select } from 'antd';
import Decimal from 'decimal.js';
import { nextMonth, noticeStartMonth, parseSignedAmount, previewUnexplained } from './mechanical-api';
import type { ReconcilingItem, ReconciliationMode } from './mechanical-api';
import { Amount } from './mechanical-months';
import type { WorkWrite } from './mechanical-months';
import { MonthPicker, ReconField, RequiredMark, signedAmountError, useReconValidation, validMonth } from './mechanical-fields';
import { clearingMonthError, isDraftModified, reconciliationLabels, signedMoney } from './mechanical-work-model';
import type { ItemDraftFields } from './mechanical-work-model';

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
const noticeKinds: Kind[] = ['permanent', 'clue'];
const noticeItemText = {
  permanent: { description: '已核实无需走付款通知书，抵扣累计差额', placeholder: '例如：10月霍永走个人报销，不走付款通知书' },
  clue: { description: '保留待查线索，差额照常跟进', placeholder: '例如：请核实11月建春通知书是否重复计入' },
};
const modes = {retrospective:'回改原月', prospective:'后续月补报'};
type ClearMode = keyof typeof modes;
type TimingItem = Extract<ReconcilingItem, {kind:'timing'}>;
type Draft = ItemDraftFields & {
  item?: ReconcilingItem;
  sourceMonth?: string;
  sourceAmount?: string;
};
export type ItemSelection = { kind: 'edit'; draft: Draft } | { kind: 'clear'; item: TimingItem } | { kind: 'withdraw'; item: ReconcilingItem };

export function newItem(origin: string, amount: string): ItemDraftFields {
  return { kind: 'timing', origin, amount, expected: '', note: '' };
}

function EditItem({ initial, restored, mode, unexplained, disabled, save, cancel, onDirty, onChange }: {
  initial: Draft;
  restored?: ItemDraftFields | undefined;
  mode: ReconciliationMode;
  unexplained: string | null;
  disabled: boolean;
  save: (draft: Draft) => void;
  cancel: () => void;
  onDirty?: ((dirty: boolean) => void) | undefined;
  onChange?: ((draft: ItemDraftFields) => void) | undefined;
}) {
  const [draft, setDraft] = useState<Draft>(() => ({ ...initial, ...restored }));
  const root = useRef<HTMLFormElement>(null);
  const fieldId = useId();
  useEffect(() => {
    root.current?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus({ preventScroll: true });
    root.current?.querySelector('h4')?.scrollIntoView({ block: 'nearest' });
  }, []);

  function change(next: Draft) {
    setDraft(next);
    onChange?.(next);
  }
  const field = (key: 'origin' | 'expected' | 'amount' | 'note', value: string) => change({ ...draft, [key]: value });
  const meta = KIND_META[draft.kind];
  const notice = mode === 'notice';
  const notePlaceholder = notice && draft.kind !== 'timing' ? noticeItemText[draft.kind].placeholder : meta.notePlaceholder;
  const fixedKind = draft.item?.kind === 'timing' && draft.item.clearings.some(c => !c.undone_at);
  const preview = previewUnexplained(unexplained, draft.kind, draft.amount, draft.item);
  const dirty = isDraftModified(draft, initial);
  useEffect(() => { onDirty?.(dirty); }, [dirty, onDirty]);
  const amount = parseSignedAmount(draft.amount);
  const originConflicts = draft.item?.kind === 'timing' && draft.origin !== draft.item.origin_month
    && draft.item.clearings.some(c => !c.undone_at && clearingMonthError(c.mode, draft.origin, c.target_month));
  const validation = useReconValidation({
    origin: (meta.originRequired || draft.origin) && !validMonth(draft.origin) ? '请选择发生月份'
      : mode === 'notice' && draft.origin && draft.origin < noticeStartMonth ? `请选择 ${noticeStartMonth} 或以后的月份`
      : originConflicts ? '发生月份与已登记的销账冲突，请先撤销对应销账' : undefined,
    expected: draft.kind === 'timing' && draft.expected && !validMonth(draft.expected) ? '请选择预计补平月份' : undefined,
    amount: draft.kind !== 'clue' && amount === null ? signedAmountError : undefined,
    note: !draft.note.trim() ? '请填写说明' : undefined,
  });
  const originField = validation.field('origin'), expectedField = validation.field('expected');
  const amountField = validation.field('amount'), noteField = validation.field('note');
  const expected = nextMonth(draft.origin);
  const warning = preview.kind === 'valid' && preview.signReversed;
  const after = preview.kind === 'valid' ? preview.after : preview.kind === 'clue' ? preview.unchanged : null;
  const restoresDeduction = draft.item && draft.item.kind !== 'clue';

  return <form ref={root} noValidate className="recon-editor recon-item-editor" aria-labelledby={fieldId + '-title'}
    onSubmit={e => { e.preventDefault(); if (!disabled && validation.validate()) save({ ...draft, amount: amount ?? '' }); }}>
    <div className="recon-inline">
      <h4 id={fieldId + '-title'}>{initial.item ? '编辑挂项' : '挂项'}</h4>
      {initial.sourceMonth && initial.sourceAmount !== undefined &&
        <span className="recon-ctx-tag">来源：{initial.sourceMonth} 差额 <span className="recon-money">{signedMoney(initial.sourceAmount)}</span></span>}
    </div>
    <div className={notice ? 'recon-kind-grid recon-kind-grid-notice' : 'recon-kind-grid'} role="radiogroup" aria-label="处理方式" onKeyDown={e => {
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
      {(notice ? noticeKinds : kinds).map(kind => {
        const option = KIND_META[kind];
        const selected = draft.kind === kind;
        const locked = fixedKind && kind !== 'timing';
        return <button key={kind} type="button" role="radio" className="recon-kind-card" aria-checked={selected}
          tabIndex={selected ? 0 : -1} disabled={disabled || locked} title={locked ? '请先撤销有效销账' : undefined}
          onClick={() => change({ ...draft, kind })}>
          <span className="recon-kind-top">
            <span className="recon-kind-radio" aria-hidden="true"/>
            <strong>{option.label}</strong><small className="recon-kind-pill">{option.effectTag}</small>
          </span>
          <span className="recon-kind-desc">{notice && kind !== 'timing' ? noticeItemText[kind].description : option.description}</span>
        </button>;
      })}
    </div>
    <div className="recon-fields">
      <ReconField label={meta.originLabel} field={originField} required={meta.originRequired} hint={!meta.originRequired && '选填'}>
        <MonthPicker {...originField.input} label={meta.originLabel} aria-required={meta.originRequired} value={draft.origin} disabled={disabled} onChange={value => field('origin', value)}/>
      </ReconField>
      {draft.kind === 'timing' && <ReconField label="预计补平月" field={expectedField} hint={`留空默认${expected === '次月' ? expected : ` ${expected}`}`}>
        <MonthPicker {...expectedField.input} label="预计补平月" value={draft.expected} disabled={disabled} onChange={value => field('expected', value)}/>
      </ReconField>}
      {draft.kind !== 'clue' && <ReconField label="差异金额（元）" field={amountField} required
        hint={reconciliationLabels[mode].amountHint}
        action={initial.item && unexplained !== null && Number(unexplained) !== 0 && <Button size="small" disabled={disabled} onClick={() => field('amount', unexplained)}>填入当前{notice ? '待跟进' : '未解释'}差额</Button>}>
        <Input {...amountField.input} required inputMode="decimal" value={draft.amount} disabled={disabled} onChange={e => field('amount', e.target.value)}/>
      </ReconField>}
      <ReconField label={meta.noteLabel} field={noteField} required className="recon-note">
        <Input {...noteField.input} required placeholder={notePlaceholder} value={draft.note} disabled={disabled} onChange={e => field('note', e.target.value)}/>
      </ReconField>
    </div>
    <div className={warning ? 'recon-preview recon-preview-warn' : 'recon-preview'} role="status">
      <strong>{notice ? '待跟进差额' : '未解释差额'}</strong>
      {preview.kind === 'invalid' ? <span>填写有效差异金额后可预览</span> :
        after === null ? <span>{preview.kind === 'clue' && !restoresDeduction ? '不影响差额' : '原始差额待确认'}</span> :
        preview.kind === 'clue' && !restoresDeduction ?
          <span><span className="recon-money">{signedMoney(after)}</span> 保持不变</span> :
          <span className="recon-preview-values">
            <span className="recon-money">{signedMoney(unexplained)}</span> → <span className="recon-money">{signedMoney(after)}</span>
          </span>}
      {warning && <span>挂项后剩余差额可能偏大，请核对金额和方向。</span>}
    </div>
    <div className="recon-inline">
      <Button htmlType="submit" type="primary" disabled={disabled}>{meta.saveLabel}</Button>
      <Button disabled={disabled} onClick={cancel}>取消</Button>
    </div>
  </form>;
}
export function ClearingForm({item, disabled, write, cancel, saved, onDirty}: {
  item: TimingItem; disabled: boolean; write: WorkWrite; cancel: () => void; saved: () => void; onDirty: (dirty: boolean) => void;
}) {
  const initialAmount = item.remaining_amount.replace(/^-/, '');
  const [amount, setAmount] = useState(initialAmount);
  const [mode, setMode] = useState<ClearMode>('retrospective');
  const [target, setTarget] = useState(item.origin_month), [note, setNote] = useState('');
  const modeId = useId();
  const dirty = amount !== initialAmount || mode !== 'retrospective' || target !== item.origin_month || note !== '';
  useEffect(() => { onDirty(dirty); }, [dirty, onDirty]);
  const parsed = parseSignedAmount(amount);
  const validation = useReconValidation({
    amount: parsed === null || new Decimal(parsed).lte(0) ? '请输入大于 0 的销账金额，最多两位小数'
      : new Decimal(parsed).gt(initialAmount) ? `不能超过当前待销账余额（${initialAmount}）` : undefined,
    target: !validMonth(target) ? '请选择入账月份' : clearingMonthError(mode, item.origin_month, target),
    note: !note.trim() ? '请填写说明' : undefined,
  });
  const amountField = validation.field('amount'), targetField = validation.field('target'), noteField = validation.field('note');
  return <form className="recon-editor" noValidate aria-label="销账表单" onSubmit={e => {
    e.preventDefault();
    if (!disabled && validation.validate() && parsed !== null) write('reconciling-item-clear', {
      id: item.id, revision: item.revision, amount: parsed, mode, target_month: target, note: note.trim(),
    }, '已登记销账。', saved);
  }}>
    <div className="recon-fields">
      <ReconField label="销账金额" field={amountField} required>
        <Input {...amountField.input} required inputMode="decimal" value={amount} disabled={disabled} onChange={e => setAmount(e.target.value)}/>
      </ReconField>
      <div className="recon-field">
        <label htmlFor={modeId}>补平方式<RequiredMark/></label>
        <Select id={modeId} aria-required="true" value={mode} disabled={disabled} options={Object.entries(modes).map(([value, label]) => ({ value, label }))}
          onChange={(next: ClearMode) => { setMode(next); setTarget(next === 'retrospective' ? item.origin_month : item.expected_month); }}/>
        <small className="recon-field-hint">{mode === 'retrospective' ? '直接修正原发生月份的报表或单据金额' : '原月不变，在后续月份补录或冲抵差额'}</small>
      </div>
      <ReconField label="入账月份" field={targetField} required>
        <MonthPicker {...targetField.input} label="入账月份" aria-required value={target} disabled={disabled} onChange={setTarget}/>
      </ReconField>
      <ReconField label="销账说明" field={noteField} className="recon-note" required>
        <Input {...noteField.input} required value={note} disabled={disabled} onChange={e => setNote(e.target.value)}/>
      </ReconField>
    </div>
    <div className="recon-inline"><Button type="primary" htmlType="submit" disabled={disabled}>确认销账</Button><Button disabled={disabled} onClick={cancel}>取消</Button></div>
  </form>;
}

export function ItemEditor({warehouse, mode, draft, restored, unexplained, disabled, write, cancel, saved, onDirty, onChange}: {
  warehouse: string; mode: ReconciliationMode; draft: Draft; unexplained: string | null; disabled: boolean;
  write: WorkWrite; cancel: () => void; saved: () => void; onDirty?: (dirty: boolean) => void;
  restored?: ItemDraftFields | undefined; onChange?: (draft: ItemDraftFields) => void;
}) {
  return <EditItem initial={draft} restored={restored} mode={mode} unexplained={unexplained} disabled={disabled} cancel={cancel} onDirty={onDirty} onChange={onChange}
    save={d => write('reconciling-item-save', { id: d.item?.id, revision: d.item?.revision ?? 0, warehouse, relation: mode, kind: d.kind,
      origin_month: d.origin, expected_month: d.expected, original_amount: d.kind === 'clue' ? null : d.amount, note: d.note.trim() }, '已保存。', saved)}/>;
}

const kindStatus = { timing: 'status-pending', permanent: 'status-neutral', clue: 'status-info' };

export function ItemLedger({mode, items, selection, edit, editor, write, disabled, cancel, saved}: {
  mode: ReconciliationMode; items: ReconcilingItem[]; selection: ItemSelection | null; edit: (selection: ItemSelection) => void;
  editor: React.ReactNode; write: WorkWrite; disabled: boolean; cancel: () => void; saved: () => void;
}) {
  const archived = items.filter(i=>i.status==='cleared'), completed = items.filter(i=>i.status==='completed');
  const active = items.filter(i=>i.status!=='cleared'&&i.status!=='completed');
  const notice = mode === 'notice';
  function begin(item:ReconcilingItem, kind:Kind=item.kind) {
    edit({kind:'edit', draft:{item,kind,origin:item.origin_month,expected:item.kind==='timing'?item.expected_month:'',amount:item.original_amount??'',note:item.note}});
  }
  function entry(item:ReconcilingItem) {
    const used = item.kind==='timing' && item.clearings.some(c=>!c.undone_at);
    return <div className="recon-entry" key={item.id}><div className="recon-entry-line"><div className="recon-entry-body">
      <div className="recon-entry-meta">
        <span className={`status-tag ${kindStatus[item.kind]}`}>{KIND_META[item.kind].label}</span>
        {item.origin_month && <small>{item.origin_month}</small>}
        {item.kind === 'timing' && <>
          <small>预计 {item.expected_month} 补平</small>
          {item.status === 'open' && <small>已挂 {item.aging_months} 个月</small>}
          {item.overdue && <span className="status-tag status-negative">已超期</span>}
        </>}
      </div>
      <strong>{item.note}</strong>{item.metadata && Object.entries({due:'约定月份',amount:'约定金额',evidence:'依据',flow:'核查进度',reply:'项目回复',mode:'处理方式',status:'历史状态',origin:'关联月份'}).map(([key,label])=>item.metadata?.[key] ? <small key={key}>{label} {String(item.metadata[key])}</small> : null)}
    </div>{item.kind!=='clue' && <div className="recon-balance"><span className="recon-money">{signedMoney(item.remaining_amount)}</span>{item.kind==='timing'&&<small>原额 {signedMoney(item.original_amount)}</small>}</div>}
    <div className="recon-actions">
      {item.kind==='timing'&&item.status==='open'&&<><Button size="small" disabled={disabled} onClick={()=>edit({kind:'clear',item})}>销账</Button>
        <Button size="small" disabled={disabled||used} title={used?'请先撤销有效销账':undefined} onClick={()=>begin(item,'permanent')}>改为不再补平</Button></>}
      {item.kind==='clue'&&<><Button size="small" disabled={disabled} onClick={()=>begin(item,notice ? 'permanent' : 'timing')}>{notice ? '转为不再补平' : '转为差异项'}</Button>
        <Button size="small" disabled={disabled} onClick={()=>write('reconciling-item-save',{id:item.id,revision:item.revision,kind:'clue',completed:!item.completed},'已更新事项状态。')}>{item.completed?'重新打开':'标记完成'}</Button></>}
      {item.status!=='cleared'&& (!notice || item.kind !== 'timing') && <Button size="small" disabled={disabled} onClick={()=>begin(item)}>编辑</Button>}
      {item.status!=='cleared'&&<Button size="small" danger disabled={disabled||used} title={used?'请先撤销有效销账':undefined} onClick={()=>edit({kind:'withdraw',item})}>撤回</Button>}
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
      {!c.undone_at && <Popconfirm title="确认撤销这笔销账？" okText="确认撤销" cancelText="取消" okButtonProps={{ danger: true }} disabled={disabled}
        onConfirm={()=>write('reconciling-item-unclear',{id:item.id,revision:item.revision,clearing_id:c.id},'已撤销这笔销账。')}>
        <Button size="small" disabled={disabled}>撤销销账</Button>
      </Popconfirm>}</div>)}
    {selection?.kind==='clear'&&selection.item.id===item.id&&editor}
    {selection?.kind==='withdraw'&&selection.item.id===item.id&&<div className="recon-inline">撤回这条记录？<Button size="small" danger disabled={disabled} onClick={()=>write('reconciling-item-delete',{id:item.id,revision:selection.item.revision},'已撤回。',saved)}>确认撤回</Button><Button size="small" disabled={disabled} onClick={cancel}>取消</Button></div>}
    </div>;
  }
  const title = notice ? '不再补平与待核实事项' : '已挂差异与待查';
  return <section className="recon-section" aria-label={title}>
    {notice ? <div className="recon-notice-ledger-head"><h3>{title}</h3>
      <Button size="small" disabled={disabled} onClick={() => edit({kind:'edit', draft:{...newItem('', ''), kind:'permanent'}})}>登记事项</Button>
    </div> : <h3>{title}</h3>}
    {selection?.kind==='edit'&&editor}
    {active.map(entry)}{!active.length && <p className="recon-empty">{notice ? '暂无不再补平项或待核实事项。' : '暂无待补平项、不再补平项或待核实事项。'}</p>}
    {archived.length>0&&<details><summary>已销账（{archived.length}）</summary>{archived.map(entry)}</details>}
    {completed.length>0&&<details><summary>已完成事项（{completed.length}）</summary>{completed.map(entry)}</details>}
  </section>;
}
