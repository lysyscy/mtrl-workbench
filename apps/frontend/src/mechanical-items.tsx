import { useState } from 'react';
import { Button, Input, Popconfirm } from 'antd';
import { noticeStartMonth, parseSignedAmount, previewUnexplained } from './mechanical-api';
import type { NoticeTarget, ReconcilingItem, ReconciliationMode } from './mechanical-api';
import type { WorkWrite } from './mechanical-months';
import { Amount, MonthPicker, ReconField, signedAmountError, useReconValidation, validMonth } from './mechanical-fields';
import { reconciliationLabels, signedMoney } from './mechanical-work-model';

const itemLabels = { timing: '历史待补平', permanent: '不再补平', clue: '待核实事项' };
const reasons = ['个人报销', '小数尾差', '历史口径差异'];

type EditableItem = Exclude<ReconcilingItem, {kind: 'timing'}>;
type Kind = EditableItem['kind'];
type Draft = { kind: Kind; origin: string; amount: string; note: string; item?: EditableItem };
export type ItemSelection = { kind: 'edit'; draft: Draft } | { kind: 'withdraw'; item: ReconcilingItem };

type SaveContext = {
  warehouse: string; mode: ReconciliationMode; disabled: boolean; write: WorkWrite;
  cancel: () => void; saved: () => void;
};

export function PermanentReasonForm({warehouse, mode, origin, amount, note, setNote, disabled, write, cancel, saved, target}: SaveContext & {
  origin: string; amount: string; note: string; setNote: (note: string) => void; target?: NoticeTarget;
}) {
  function finish(reason: string) {
    if (!disabled && reason.trim()) write('reconciling-item-save', {
      revision: 0, warehouse, relation: mode, kind: 'permanent', origin_month: origin, original_amount: amount,
      note: reason.trim(), quick: true,
      ...(target && { notice_target: target }),
    }, '已登记不再补平。', saved);
  }
  const label = origin || '该笔通知书';
  return <form className="recon-editor recon-inline recon-reason-form" aria-label={label + ' 不再补平'}
    onSubmit={event => { event.preventDefault(); finish(note); }}>
    <strong>{label} <Amount value={amount} gap/> 元</strong>
    <div className="recon-inline" role="group" aria-label="常用原因">
      {reasons.map(reason => <Button key={reason} size="small" disabled={disabled} onClick={() => finish(reason)}>{reason}</Button>)}
    </div>
    <Input aria-label="自定义原因" placeholder="自定义原因" value={note} disabled={disabled}
      onChange={event => setNote(event.target.value)}/>
    <Button type="primary" htmlType="submit" disabled={disabled || !note.trim()}>确认不再补平</Button>
    <Button disabled={disabled} onClick={cancel}>取消</Button>
  </form>;
}

export function ItemEditor({warehouse, mode, draft: initial, unexplained, disabled, write, cancel, saved, onDirty}: SaveContext & {
  draft: Draft; unexplained: string | null; onDirty: (dirty: boolean) => void;
}) {
  const [draft, setDraft] = useState(initial);
  const field = (key: 'origin' | 'amount' | 'note', value: string) => {
    const next = { ...draft, [key]: value };
    setDraft(next);
    onDirty(next.origin !== initial.origin || next.amount !== initial.amount || next.note !== initial.note);
  };
  const isClue = draft.kind === 'clue';
  const bound = draft.item?.kind === 'permanent' && Boolean(draft.item.notice_target);
  const amount = parseSignedAmount(draft.amount);
  const validation = useReconValidation({
    origin: draft.origin && !validMonth(draft.origin) ? '请选择有效月份'
      : mode === 'notice' && draft.origin && draft.origin < noticeStartMonth ? `请选择 ${noticeStartMonth} 或以后的月份` : undefined,
    amount: !isClue && amount === null ? signedAmountError : undefined,
    note: !draft.note.trim() ? '请填写说明' : undefined,
  });
  const originField = validation.field('origin'), amountField = validation.field('amount'), noteField = validation.field('note');
  const originLabel = isClue ? '相关月份' : '发生月份';
  const preview = previewUnexplained(unexplained, draft.kind, draft.amount, draft.item);
  const title = draft.item ? '编辑' + itemLabels[draft.kind] : itemLabels[draft.kind];
  return <form className="recon-editor recon-item-editor" aria-label={title} noValidate onSubmit={event => {
    event.preventDefault();
    if (!disabled && validation.validate()) write('reconciling-item-save', {
      id: draft.item?.id, revision: draft.item?.revision ?? 0, warehouse, relation: mode, kind: draft.kind,
      origin_month: draft.origin, original_amount: isClue ? null : amount, note: draft.note.trim(),
    }, '已保存。', saved);
  }}>
    <h4>{title}</h4>
    <div className="recon-fields">
      <ReconField label={originLabel} field={originField} hint={bound ? '按原明细带入' : '选填'}>
        <MonthPicker {...originField.input} label={originLabel} value={draft.origin} disabled={disabled || bound} onChange={value => field('origin', value)}/>
      </ReconField>
      {!isClue && <ReconField label="差异金额（元）" field={amountField} required hint={reconciliationLabels[mode].amountHint}>
        <Input {...amountField.input} required inputMode="decimal" value={draft.amount} disabled={disabled}
          onChange={e => field('amount', e.target.value)}/>
      </ReconField>}
      <ReconField label={isClue ? '待查内容' : '不再补平的原因'} field={noteField} required className="recon-note">
        <Input {...noteField.input} required value={draft.note} disabled={disabled} onChange={e => field('note', e.target.value)}/>
      </ReconField>
    </div>
    {preview.kind === 'valid' && <div className={preview.signReversed ? 'recon-preview recon-preview-warn' : 'recon-preview'} role="status">
      未解释差额 <Amount value={unexplained} gap/> → <Amount value={preview.after} gap/>
    </div>}
    <div className="recon-inline">
      <Button htmlType="submit" type="primary" disabled={disabled}>{isClue ? '保存待核实事项' : '保存不再补平项'}</Button>
      <Button disabled={disabled} onClick={cancel}>取消</Button>
    </div>
  </form>;
}

const kindStatus = { timing: 'status-pending', permanent: 'status-neutral', clue: 'status-info' };

export function ItemLedger({mode, items, selection, edit, editor, write, disabled, cancel, saved}: {
  mode: ReconciliationMode; items: ReconcilingItem[]; selection: ItemSelection | null; edit: (selection: ItemSelection) => void;
  editor: React.ReactNode; write: WorkWrite; disabled: boolean; cancel: () => void; saved: () => void;
}) {
  const archived = items.filter(i=>i.status==='cleared'), completed = items.filter(i=>i.status==='completed');
  const active = items.filter(i=>i.status!=='cleared'&&i.status!=='completed');
  const notice = mode === 'notice';
  function begin(item: Exclude<ReconcilingItem, {kind: 'timing'}>, kind: Kind = item.kind) {
    edit({ kind: 'edit', draft: { item, kind, origin: item.origin_month, amount: item.original_amount ?? '', note: item.note } });
  }
  function entry(item:ReconcilingItem) {
    const used = item.kind==='timing' && item.clearings.some(c=>!c.undone_at);
    return <div className="recon-entry" key={item.id}><div className="recon-entry-line"><div className="recon-entry-body">
      <div className="recon-entry-meta">
        <span className={`status-tag ${kindStatus[item.kind]}`}>{itemLabels[item.kind]}</span>
        {item.origin_month && <small>{item.origin_month}</small>}
        {item.kind === 'permanent' && item.notice_target && <small>
          {item.notice_target.kind === 'report' ? '外租报表' : '机械通知书'}
        </small>}
        {item.kind === 'timing' && <>
          <small>预计 {item.expected_month} 补平</small>
          {item.status === 'open' && <small>已挂 {item.aging_months} 个月</small>}
          {item.overdue && <span className="status-tag status-negative">已超期</span>}
        </>}
      </div>
      <strong>{item.note}</strong>{item.metadata && Object.entries({due:'约定月份',amount:'约定金额',evidence:'依据',flow:'核查进度',reply:'项目回复',mode:'处理方式',status:'历史状态',origin:'关联月份'}).map(([key,label])=>item.metadata?.[key] ? <small key={key}>{label} {String(item.metadata[key])}</small> : null)}
    </div>{item.kind!=='clue' && <div className="recon-balance"><span className="recon-money">{signedMoney(item.remaining_amount)}</span>
      {item.kind==='timing'&&<small>原额 {signedMoney(item.original_amount)}</small>}
      {item.kind==='permanent' && item.applied_amount !== undefined && item.applied_amount !== item.original_amount &&
        <small>原明细已变动，实际抵扣 {signedMoney(item.applied_amount)}</small>}
    </div>}
    <div className="recon-actions">
      {item.kind === 'clue' && <>
        <Button size="small" disabled={disabled} onClick={() => begin(item, 'permanent')}>转为不再补平</Button>
        <Button size="small" disabled={disabled} onClick={() => write('reconciling-item-save',
          { id: item.id, revision: item.revision, kind: 'clue', completed: !item.completed }, '已更新事项状态。')}>
          {item.completed ? '重新打开' : '标记完成'}
        </Button>
      </>}
      {item.kind !== 'timing' && <Button size="small" disabled={disabled} onClick={() => begin(item)}>编辑</Button>}
      {!used && <Button size="small" danger disabled={disabled} onClick={() => edit({ kind: 'withdraw', item })}>撤回</Button>}
    </div></div>
    {item.kind==='timing' && item.clearings.map(c=><div className="recon-clearing" key={c.id}>
      <div className="recon-entry-meta">
        <span>{c.undone_at ? '已撤销销账' : '已销账'}</span><span>{c.mode === 'retrospective' ? '回改原月' : '后续月补报'}</span><span>{c.target_month}</span>
        <Amount value={c.amount} gap/><span>{c.note}</span>
      </div>
      <div className="recon-entry-meta">
        <small>{c.operator} {c.created_at.slice(0,10)}</small>
        {c.undone_at && <small>{c.undone_by} {c.undone_at.slice(0,10)}</small>}
      </div>
      {!c.undone_at && <Popconfirm title="确认撤销这笔销账？" okText="确认撤销" cancelText="取消" okButtonProps={{ danger: true }} disabled={disabled}
        onConfirm={()=>write('reconciling-item-unclear',{id:item.id,revision:item.revision,clearing_id:c.id},'已撤销这笔销账。')}>
        <Button size="small" disabled={disabled}>撤销销账</Button>
      </Popconfirm>}</div>)}
    {selection?.kind==='withdraw'&&selection.item.id===item.id&&<div className="recon-inline">撤回这条记录？<Button size="small" danger disabled={disabled} onClick={()=>write('reconciling-item-delete',{id:item.id,revision:selection.item.revision},'已撤回。',saved)}>确认撤回</Button><Button size="small" disabled={disabled} onClick={cancel}>取消</Button></div>}
    </div>;
  }
  const title = notice ? '不再补平与待核实事项' : '已挂差异与待查';
  const addingClue = selection?.kind === 'edit' && !selection.draft.item && selection.draft.kind === 'clue';
  return <section className="recon-section" aria-label={title}>
    <div className="recon-ledger-head">
      <h3>{title}</h3>
      <Button size="small" disabled={disabled} aria-expanded={addingClue}
        onClick={() => addingClue ? cancel() : edit({ kind: 'edit', draft: { kind: 'clue', origin: '', amount: '', note: '' } })}>
        记一条待核实
      </Button>
    </div>
    {selection?.kind==='edit'&&editor}
    {active.map(entry)}{!notice && !active.length && <p className="recon-empty">暂无处理记录。</p>}
    {archived.length>0&&<details><summary>已销账的历史记录（{archived.length}）</summary>{archived.map(entry)}</details>}
    {completed.length>0&&<details><summary>已完成事项（{completed.length}）</summary>{completed.map(entry)}</details>}
  </section>;
}
