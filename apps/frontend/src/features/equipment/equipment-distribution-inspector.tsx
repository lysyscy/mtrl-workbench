import { useEffect, useId, useState } from 'react';
import type { ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { equipmentApi as api } from './equipment-api';
import type { EquipmentItem, TransferRow } from './equipment-api';
import { hasProject, ProjectDualField } from './equipment-dialogs';
import type { DialogState } from './equipment-dialogs';
import { buildEquipmentPatch, purchaseProject } from './equipment-distribution-model';
import type { EditableFields } from './equipment-distribution-model';
import { DateField, formatMoney, issue, flagLabels, options, scopeLabels, statusLabels, SyncTag, useAccess, invalidateRentalConsumers } from './equipment-ui';

type Field = keyof EditableFields;
type EquipmentFieldDraft = {
  id: number;
  field: Field;
  label: string;
  value: EditableFields[Field];
  revision: number;
  error: string;
};
const fieldKey = (id: number, field: Field) => `${id}:${field}`;
type List = Awaited<ReturnType<typeof api.list>>;
const listKey = ['equipment-ledger', 'list'];

export function useEquipmentEdits() {
  const { enabled, writable } = useAccess();
  const client = useQueryClient();
  function latest(id: number) {
    const current = client.getQueryData<List>(listKey)?.items.find(row => row.id === id);
    if (!current) throw new Error('未找到设备，请刷新台账。');
    return current;
  }
  return useCellSaveQueue<EquipmentFieldDraft, void>({
    enabled,
    canWrite: writable,
    validate({ id, field, value }) {
      try {
        const current = latest(id);
        if (current.status === 'scrapped') return '设备已报废，无法修改';
        if (field === 'purchase' && typeof value === 'object' && !hasProject(value ?? undefined) && hasProject(purchaseProject(current))) {
          return '请选择系统项目或非系统项目';
        }
        buildEquipmentPatch(current, field, value);
        return '';
      } catch (error) {
        return error instanceof Error ? error.message : '保存失败';
      }
    },
    async write({ id, field, value }, signal) {
      const patch = buildEquipmentPatch(latest(id), field, value);
      if (!patch) return false;
      const updated = await api.update(id, patch, signal);
      await client.cancelQueries({ queryKey: listKey });
      client.setQueryData<List>(listKey, list => list && {
        ...list, items: list.items.map(row => row.id === updated.id ? updated : row),
      });
    },
    async read() {
      await Promise.all([
        client.invalidateQueries({ queryKey: ['equipment-ledger'] }, { throwOnError: true }),
        invalidateRentalConsumers(client),
      ]);
    },
    acknowledge: (current, submitted) => current.revision === submitted.revision ? undefined : current,
    saved: () => '',
    describe: draft => `${draft.label}：`,
    recoverInterrupted: true,
  });
}

export function DistributionInspector({ item, edits, transfers, transferState, openDialog, rental, history, close }: {
  item: EquipmentItem;
  edits: ReturnType<typeof useEquipmentEdits>;
  transfers: TransferRow[] | undefined;
  transferState: ReactNode;
  openDialog: (state: DialogState) => void;
  rental: () => void;
  history: () => void;
  close: () => void;
}) {
  const { writable } = useAccess();
  const disabled = !writable || item.status === 'scrapped' || edits.uncertain;
  const prefix = useId();
  const fieldId = (field: Field) => prefix + '-' + field;
  const [editingPrice, setEditingPrice] = useState(false);
  const [copy, setCopy] = useState('复制编号');
  useEffect(() => {
    if (copy === '复制编号') return;
    const timer = window.setTimeout(() => setCopy('复制编号'), 1600);
    return () => window.clearTimeout(timer);
  }, [copy]);
  const key = (field: Field) => fieldKey(item.id, field);
  const draftFor = (field: Field) => edits.drafts[key(field)];
  const failed = Object.values(edits.drafts).some(draft => draft.id === item.id && draft.error);
  const status = edits.uncertain ? '保存结果待核实' : failed ? '保存失败'
    : edits.activeKey?.startsWith(`${item.id}:`) ? '保存中…' : '';
  function change(field: Field, label: string, value: EditableFields[Field], commit = false) {
    if (disabled) return;
    const id = key(field);
    edits.update(current => ({
      ...current,
      [id]: { id: item.id, field, label, value, revision: (current[id]?.revision ?? 0) + 1, error: '' },
    }));
    if (commit) edits.save(id);
  }
  function cancel(field: Field) {
    if (edits.uncertain || edits.activeKey === key(field)) return;
    edits.update(current => {
      const next = { ...current };
      delete next[key(field)];
      return next;
    });
  }
  function control(field: Field, label: string, element: ReactNode) {
    const draft = draftFor(field);
    return <div className={'equipment-dist-field equipment-dist-' + field}>
      <label htmlFor={fieldId(field)}>{label}</label>
      {element}
      {draft?.error && <div role="alert">{draft.error}
        {!edits.uncertain && <Button htmlType="button" size="small" disabled={disabled} onClick={() => edits.save(key(field), true)}>重试</Button>}
        <Button htmlType="button" size="small" disabled={edits.busy || edits.uncertain} onClick={() => cancel(field)}>取消修改</Button>
      </div>}
    </div>;
  }
  function text(field: 'name' | 'spec' | 'unit' | 'purchase_price' | 'remark', label: string) {
    const draft = draftFor(field);
    const price = field === 'purchase_price';
    const raw = String(draft ? draft.value ?? '' : item[field] ?? '');
    const props = {
      id: fieldId(field), 'aria-label': label, disabled,
      value: price && !editingPrice && !draft && raw ? formatMoney(raw) : raw,
      onFocus: () => { if (price) setEditingPrice(true); },
      onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
        change(field, label, event.target.value),
      onBlur: () => {
        if (price) setEditingPrice(false);
        if (!draft || draft.error) return;
        let unchanged = false;
        try {
          unchanged = !buildEquipmentPatch(item, field, draft.value);
        } catch {
          unchanged = false;
        }
        if (unchanged && edits.activeKey !== key(field)) {
          cancel(field);
          return;
        }
        edits.save(key(field));
      },
      onKeyDown: (event: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
        if (event.nativeEvent.isComposing) return;
        if (event.key === 'Escape') {
          event.stopPropagation();
          cancel(field);
        }
        if (event.key === 'Enter' && field !== 'remark') event.currentTarget.blur();
      },
    };
    return control(field, label, field === 'remark' ? <Input.TextArea {...props} rows={2} />
      : <Input {...props} inputMode={field === 'purchase_price' ? 'decimal' : 'text'} />);
  }
  function select(field: 'status' | 'asset_scope' | 'in_rental', label: string, labels: Record<string, string>) {
    return control(field, label, <Select id={fieldId(field)} aria-label={label} disabled={disabled}
      value={String(draftFor(field)?.value ?? item[field])}
      options={options(labels).filter(option => option.value !== 'scrapped' || disabled)}
      onChange={value => change(field, label, value, true)} />);
  }
  const project = draftFor('purchase')?.value;
  const purchaseDate = draftFor('purchase_date');
  const timeline = transfers?.filter(row => row.equipment_id === item.id)
    .sort((a, b) => (a.transfer_date ?? '').localeCompare(b.transfer_date ?? '') || a.id - b.id);
  return <>
    <header>
      <div className="equipment-actions">
        <strong>{item.name}</strong>
        {status && <span role="status">{status}</span>}
        <Button htmlType="button" size="small" className="equipment-dist-close" aria-label="关闭设备详情" onClick={close}>关闭</Button>
      </div>
      <div className="equipment-dist-code-row">
        <code>{item.code}</code>
        <Button htmlType="button" type="text" size="small" onClick={() => {
          if (!navigator.clipboard) { setCopy('复制失败'); return; }
          void navigator.clipboard.writeText(item.code).then(() => setCopy('已复制'), () => setCopy('复制失败'));
        }}>{copy}</Button>
      </div>
      <div className="equipment-actions">
        <Button htmlType="button" size="small" disabled={disabled} onClick={() => openDialog({ kind: 'transfer', items: [item] })}>调拨</Button>
        <Button htmlType="button" size="small" onClick={rental}>去租赁表</Button>
        <Button htmlType="button" size="small" onClick={() => openDialog({ kind: 'sync', id: item.id })}>i8 同步与来源</Button>
      </div>
    </header>
    {edits.uncertain && <div role="alert" className="equipment-actions">
      {edits.error || edits.feedback}
      <Button onClick={() => void edits.reread()}>重读核对</Button>
      <Button disabled={!edits.verified} onClick={() => edits.confirm()}>确认已核对</Button>
    </div>}
    <section className="equipment-dist-fields">
      {text('name', '名称')}
      {text('spec', '规格型号')}
      {text('unit', '单位')}
      {text('purchase_price', '购买价格（元）')}
      {control('purchase_date', '购买日期', disabled ? <output id={fieldId('purchase_date')}>{item.purchase_date ?? item.purchase_date_text ?? '—'}</output>
        : <DateField id={fieldId('purchase_date')} label="购买日期" value={purchaseDate ? String(purchaseDate.value ?? '') : item.purchase_date}
          onChange={value => change('purchase_date', '购买日期', value, true)} />)}
      {select('asset_scope', '资产归属', scopeLabels)}
      <p className="equipment-dist-hint">修改列租赁表、当前状态或购买项目将即时同步盘点与开放草稿租赁月。</p>
      {control('purchase', '购买项目', <ProjectDualField showSubLabels id={fieldId('purchase')} label="购买项目" busy={disabled}
        value={project && typeof project === 'object' ? project : purchaseProject(item)}
        onChange={value => change('purchase', '购买项目', value, true)} />)}
      {select('in_rental', '列租赁表', flagLabels)}
      {select('status', '当前状态', statusLabels)}
      {text('remark', '备注')}
    </section>
    <section>
      <div className="equipment-actions"><strong>调拨轨迹</strong>
        <Button htmlType="button" size="small" type="text" onClick={history}>调拨记录</Button>
      </div>
      {transferState}
      {timeline?.length === 0 && <p>暂无调拨记录</p>}
      {timeline?.map(row => <p key={row.id} className="equipment-dist-event">
        <span className="equipment-dist-tl-date">{row.transfer_date ?? '日期未登记'}</span>{row.from_project} → {row.to_project}</p>)}
    </section>
    <section>
      <div className="equipment-actions">
        <strong>i8 同步</strong><SyncTag status={item.i8_sync_status} showNormal />
        {issue(item.i8_sync_status) && <Button htmlType="button" type="text" size="small"
          onClick={() => openDialog({ kind: 'sync', id: item.id })}>查看同步与来源</Button>}
      </div>
      {item.i8_sync_message && <p>{item.i8_sync_message}</p>}
    </section>
    <footer><Button htmlType="button" danger disabled={disabled} onClick={() => openDialog({ kind: 'scrap', item })}>登记报废</Button></footer>
  </>;
}
