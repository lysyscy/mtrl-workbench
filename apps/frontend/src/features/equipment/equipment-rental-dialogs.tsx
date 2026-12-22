import { useEffect, useMemo, useRef, useState } from 'react';
import type { ComponentRef } from 'react';
import Button from 'antd/es/button';
import Dropdown from 'antd/es/dropdown';
import Input from 'antd/es/input';
import { equipmentApi as api } from './equipment-api';
import type { RentGroup, RentPatch, RentalLine, RentalProjectAdjustment } from './equipment-api';
import {
  canEditRentalQuantity, previewDiscountedSubtotal, projectAdjustmentSummary, standardRentalPrice,
  validateDiscountRate, validateRentalDraft,
} from './equipment-rental-model';
import type { RentalProject } from './equipment-rental-model';
import { decimalInput, formatMoney, LedgerModal, useAccess, useLedgerAction } from './equipment-ui';
import { DialogPresence } from '@/shared/ui/workspace-motion';

type ProjectAdjustment = { kind: 'skip_month' | 'set_discount'; group: RentGroup; month: string };
export type RentalAdjustment = { kind: 'line'; line: RentalLine } | ProjectAdjustment;

function projectAdjustmentTarget(month: string, { project_id, project_name }: RentGroup) {
  return { month, project_id, project_name };
}

export function ProjectAdjustmentMenu({ project, month, disabled, edit, save }: {
  project: RentalProject;
  month: string;
  disabled: boolean;
  edit: (adjustment: ProjectAdjustment) => void;
  save: (request: RentalProjectAdjustment) => void;
}) {
  const { group } = project;
  const { normalCount, skippedCount, activeDiscount } = useMemo(() => projectAdjustmentSummary(group.lines), [group.lines]);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);
  const trigger = useRef<ComponentRef<typeof Button>>(null);
  const target = projectAdjustmentTarget(month, group);
  function openDialog(kind: ProjectAdjustment['kind']) {
    trigger.current?.focus({ preventScroll: true });
    edit({ kind, group, month });
  }
  return <Dropdown trigger={['click']} autoFocus disabled={disabled} open={open && !disabled} onOpenChange={setOpen}
    menu={{ items: [
      { key: 'skip', label: '本月不计租', disabled: normalCount === 0,
        onClick: () => openDialog('skip_month') },
      ...(skippedCount ? [{ key: 'restore-billing', label: '恢复本月计租',
        onClick: () => save({ ...target, action: 'restore_billing' }) }] : []),
      { key: 'discount', label: '本月按比例打折', onClick: () => openDialog('set_discount') },
      ...(activeDiscount !== null ? [{ key: 'restore-price', label: '恢复原价',
        onClick: () => save({ ...target, action: 'set_discount', discount_rate: null }) }] : []),
    ] }}>
    <Button ref={trigger} size="small" disabled={disabled} aria-haspopup="menu" aria-expanded={open && !disabled}>本月调整</Button>
  </Dropdown>;
}

function LineAdjustmentDialog({ line, close }: { line: RentalLine; close: () => void }) {
  const { writable } = useAccess();
  const action = useLedgerAction();
  const oldQuantity = decimalInput(line.quantity);
  const oldPrice = decimalInput(line.custom_unit_price ?? '');
  const [quantity, setQuantity] = useState(oldQuantity);
  const [price, setPrice] = useState(oldPrice);
  const [submitted, setSubmitted] = useState(false);
  const quantityEditable = canEditRentalQuantity(line);
  const quantityError = quantityEditable ? validateRentalDraft('quantity', quantity.trim()) : null;
  const priceError = validateRentalDraft('custom_unit_price', price.trim());
  const normalize = (draft: string) => decimalInput(draft.trim()).replace(/^0+(?=\d)/, '');
  const quantityChanged = quantityEditable && (quantityError ? quantity : normalize(quantity)) !== oldQuantity;
  const priceChanged = (priceError ? price : normalize(price)) !== oldPrice;
  const dirty = quantityChanged || priceChanged;
  const error = (submitted && (quantityError || priceError)) || action.error;
  const disabled = !writable || action.busy;

  function save() {
    setSubmitted(true);
    if (quantityError || priceError || disabled || !dirty) return;
    const patch: RentPatch = {};
    if (quantityChanged) patch.quantity = normalize(quantity);
    if (priceChanged) patch.custom_unit_price = normalize(price) || null;
    void action.run(async () => { await api.patchLine(line.id, patch); close(); });
  }

  return <LedgerModal title={quantityEditable ? '调整单行数量与单价' : '调整单行单价'} compact dirty={dirty} busy={action.busy} close={close}>
    <form className="dialog-form" onSubmit={event => { event.preventDefault(); save(); }}>
      <div className="dialog-body equipment-adjustment-body">
        <strong>{line.name}</strong>
        <div className="equipment-actions equipment-adjustment-reference">
          <span>原值 {formatMoney(line.original_value)}</span>
          <span>原值 × 5% {formatMoney(standardRentalPrice(line.original_value))}</span>
        </div>
        <div className="equipment-fields">
          <label>数量<Input autoFocus={quantityEditable} inputMode="decimal" value={quantity} disabled={disabled}
            readOnly={!quantityEditable} title={quantityEditable ? undefined : '数量按关联的分布设备台数计算'}
            aria-invalid={submitted && !!quantityError} onChange={event => setQuantity(event.target.value)} /></label>
          <label>自定长期单价<Input autoFocus={!quantityEditable} inputMode="decimal" value={price} disabled={disabled}
            aria-invalid={submitted && !!priceError} onChange={event => setPrice(event.target.value)} /></label>
        </div>
        <p className="equipment-adjustment-reference">
          清空自定单价后按原值 5% 计价。{quantityEditable ? '数量与' : ''}自定单价会顺延至后续月份。
        </p>
        {error && <p role="alert">{error}</p>}
      </div>
      <div className="dialog-footer">
        <Button type="primary" htmlType="submit" loading={action.busy} disabled={disabled || !dirty}>保存</Button>
      </div>
    </form>
  </LedgerModal>;
}

function ProjectAdjustmentDialog({ adjustment, close }: { adjustment: ProjectAdjustment; close: () => void }) {
  const { writable } = useAccess();
  const action = useLedgerAction();
  const { group, month, kind } = adjustment;
  const { normalCount, activeDiscount } = projectAdjustmentSummary(group.lines);
  const target = projectAdjustmentTarget(month, group);
  const title = kind === 'skip_month' ? '本项目本月不计租' : '本项目本月按比例打折';
  const initial = activeDiscount && activeDiscount !== 'mixed' ? decimalInput(activeDiscount) : '';
  const [draft, setDraft] = useState(initial);
  const [submitted, setSubmitted] = useState(false);
  const rate = draft.trim();
  const validation = validateDiscountRate(rate);
  const canDiscount = !validation && (activeDiscount !== 'mixed' || rate !== '');
  const adjusted = kind === 'set_discount' && canDiscount ? previewDiscountedSubtotal(group.lines, rate || null) : null;
  const error = (submitted && validation) || action.error;
  const disabled = !writable || action.busy;

  function save(request: RentalProjectAdjustment) {
    if (disabled) return;
    void action.run(async () => { await api.adjustProject(request); close(); });
  }

  if (kind === 'skip_month') return <LedgerModal title={title} compact busy={action.busy} close={close}
    footer={<>
      <Button autoFocus disabled={action.busy} onClick={close}>返回</Button>
      <Button type="primary" loading={action.busy} disabled={disabled || normalCount === 0}
        onClick={() => save({ ...target, action: kind })}>确认本月不计租</Button>
    </>}>
    <p>{group.project_name} · {month}</p>
    <p>将 {normalCount} 条正常计租明细改为「本月不计租」，次月自动恢复正常计租。</p>
    {action.error && <p role="alert">{action.error}</p>}
  </LedgerModal>;

  return <LedgerModal title={title} compact dirty={draft !== initial} busy={action.busy} close={close}>
    <form className="dialog-form" onSubmit={event => {
      event.preventDefault();
      setSubmitted(true);
      if (canDiscount) save({ ...target, action: kind, discount_rate: rate || null });
    }}>
      <div className="dialog-body equipment-adjustment-body">
        <strong>{group.project_name} · {month}</strong>
        <label>折扣比例<Input autoFocus aria-label="折扣比例" inputMode="decimal" value={draft}
          placeholder="如 0.8 表示 8 折" disabled={disabled} aria-invalid={submitted && !!validation}
          onChange={event => setDraft(event.target.value)} /></label>
        <div className="equipment-actions">
          {Object.entries({ '0.9': '9折', '0.8': '8折', '0.5': '5折' }).map(([value, label]) =>
            <Button size="small" key={value} disabled={disabled} onClick={() => setDraft(value)}>{label}</Button>)}
          {activeDiscount !== null && activeDiscount !== 'mixed' &&
            <Button size="small" disabled={disabled} onClick={() => setDraft('')}>恢复原价</Button>}
        </div>
        {activeDiscount === 'mixed' && <p className="equipment-adjustment-reference">
          各行折扣不同。恢复原价请使用「本月调整」中的「恢复原价」。
        </p>}
        <div className="equipment-actions">
          <span>当前小计 {formatMoney(group.subtotal)}</span>
          <span>调整后预估小计 <strong>{formatMoney(adjusted)}</strong></span>
        </div>
        <p className="equipment-adjustment-reference">仅作用于本月，每行单价与金额直接按比例折算，次月自动恢复原价。</p>
        {error && <p role="alert">{error}</p>}
      </div>
      <div className="dialog-footer">
        <Button type="primary" htmlType="submit" loading={action.busy} disabled={disabled || !canDiscount}>保存</Button>
      </div>
    </form>
  </LedgerModal>;
}

export function RentalAdjustmentDialogs({ adjustment, close }: {
  adjustment: RentalAdjustment | null;
  close: () => void;
}) {
  return <DialogPresence>
    {adjustment?.kind === 'line' ? <LineAdjustmentDialog line={adjustment.line} close={close} />
      : adjustment && <ProjectAdjustmentDialog adjustment={adjustment} close={close} />}
  </DialogPresence>;
}

export function RentalConfirmationDialog({ confirmation, data, busy, canConfirm, error, close, confirm }: {
  confirmation: 'confirm' | 'unconfirm';
  data: Awaited<ReturnType<typeof api.rental>>;
  busy: boolean;
  canConfirm: boolean;
  error: string;
  close: () => void;
  confirm: () => void;
}) {
  return <LedgerModal title={confirmation === 'confirm' ? '确认本月租赁费' : '取消本月租赁费确认'}
    layout="scroll-body" busy={busy} close={close}
    footer={<>
      <Button autoFocus disabled={busy} onClick={close}>返回</Button>
      <Button type="primary" loading={busy} disabled={!canConfirm} onClick={confirm}>
        {confirmation === 'confirm' ? '确认并计入报表' : '取消确认'}
      </Button>
    </>}>
    <p>租赁月份 {data.month}</p>
    {confirmation === 'confirm' ? <>
      <p>本月合计 {data.grand_total === null ? '留空' : formatMoney(data.grand_total) + ' 元'}</p>
      <p>已关联 {data.linked_project_count} 个项目，待确认 {data.pending_count} 条。</p>
      {(data.pending_count > 0 || data.unlinked_positive.length > 0) && <div className="equipment-receipt" role="alert">
        请核对待确认条目和未建档位置。仍可确认，报表只计入已建档项目的金额。
      </div>}
      {data.unlinked_positive.length > 0 && <>
        <p>未建档且小计为正的位置</p>
        <ul>{data.unlinked_positive.map(({ name, amount, line_count }) =>
          <li key={name}>{name} · {formatMoney(amount)} 元 · {line_count} 条</li>
        )}</ul>
      </>}
    </> : <p>取消确认后，本月将解锁为草稿态以便修改；修改期间过程资料和机械费报表的本月租赁费会留空，重新确认后恢复计入。</p>}
    {error && <p role="alert">{error}</p>}
  </LedgerModal>;
}
