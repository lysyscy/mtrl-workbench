import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import { uncertainWrite } from '@/shared/api/api';
import { equipmentApi as api } from './equipment-api';
import type { EquipmentItem, TransferRow } from './equipment-api';
import { hasProject, ProjectDualField } from './equipment-dialogs';
import type { DialogState } from './equipment-dialogs';
import { buildEquipmentPatch, purchaseProject } from './equipment-distribution-model';
import type { EditableFields } from './equipment-distribution-model';
import { DateField, formatMoney, issue, flagLabels, options, scopeLabels, statusLabels, SyncTag, useAccess, useLedgerAction } from './equipment-ui';

type Field = keyof EditableFields;
type Draft = { value: EditableFields[Field]; saving?: boolean; error?: string };
type Drafts = Partial<Record<Field, Draft>>;
type List = Awaited<ReturnType<typeof api.list>>;
const listKey = ['equipment-ledger', 'list'];

export function useEquipmentEdits() {
  const { writable } = useAccess();
  const client = useQueryClient();
  const { refresh } = useLedgerAction();
  const queue = useRef(Promise.resolve());
  const [drafts, setDrafts] = useState<Record<number, Drafts>>({});

  function change(id: number, field: Field, draft?: Draft, expected?: Draft) {
    setDrafts(previous => {
      if (expected && previous[id]?.[field] !== expected) return previous;
      const fields = { ...previous[id] };
      if (draft) fields[field] = draft;
      else delete fields[field];
      return { ...previous, [id]: fields };
    });
  }

  function commit(item: EquipmentItem, field: Field, value: EditableFields[Field]) {
    if (!writable || item.status === 'scrapped') return;
    const pending = { value, saving: true };
    change(item.id, field, pending);
    queue.current = queue.current.then(async () => {
      let submitted = false;
      try {
        const current = client.getQueryData<List>(listKey)?.items.find(row => row.id === item.id) ?? item;
        if (current.status === 'scrapped') throw new Error('设备已报废，无法修改');
        if (field === 'purchase' && typeof value === 'object' && !hasProject(value ?? undefined) && hasProject(purchaseProject(current))) {
          throw new Error('请选择系统项目或非系统项目');
        }
        const patch = buildEquipmentPatch(current, field, value);
        if (patch) {
          submitted = true;
          const updated = await api.update(item.id, patch);
          await client.cancelQueries({ queryKey: listKey });
          client.setQueryData<List>(listKey, list => list && {
            ...list, items: list.items.map(row => row.id === updated.id ? updated : row),
          });
          await refresh();
        }
        change(item.id, field, undefined, pending);
      } catch (error) {
        const message = error instanceof Error ? error.message : '保存失败';
        const uncertain = submitted && uncertainWrite(error);
        if (uncertain) await client.invalidateQueries({ queryKey: listKey });
        change(item.id, field, { value, error: message + (uncertain ? ' 请先重读台账核对结果。' : '') }, pending);
      }
    });
  }
  return { drafts, change, commit };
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
  const disabled = !writable || item.status === 'scrapped';
  const prefix = useId();
  const fieldId = (field: Field) => prefix + '-' + field;
  const [editingPrice, setEditingPrice] = useState(false);
  const [copy, setCopy] = useState('复制编号');
  useEffect(() => {
    if (copy === '复制编号') return;
    const timer = window.setTimeout(() => setCopy('复制编号'), 1600);
    return () => window.clearTimeout(timer);
  }, [copy]);
  const fields = edits.drafts[item.id] ?? {};
  const values = Object.values(fields);
  const status = values.some(draft => draft.error) ? '保存失败' : values.some(draft => draft.saving) ? '保存中…' : '';
  function control(field: Field, label: string, element: ReactNode) {
    const draft = fields[field];
    return <div className={'equipment-dist-field equipment-dist-' + field}>
      <label htmlFor={fieldId(field)}>{label}</label>
      {element}
      {draft?.error && <div role="alert">{draft.error}
        <Button htmlType="button" size="small" disabled={disabled} onClick={() => edits.commit(item, field, draft.value)}>重试</Button>
        <Button htmlType="button" size="small" onClick={() => edits.change(item.id, field)}>取消修改</Button>
      </div>}
    </div>;
  }
  function text(field: 'name' | 'spec' | 'unit' | 'purchase_price' | 'remark', label: string) {
    const draft = fields[field];
    const price = field === 'purchase_price';
    const raw = String(draft ? draft.value ?? '' : item[field] ?? '');
    const props = {
      id: fieldId(field), 'aria-label': label, disabled,
      value: price && !editingPrice && !draft && raw ? formatMoney(raw) : raw,
      onFocus: () => { if (price) setEditingPrice(true); },
      onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
        edits.change(item.id, field, { value: event.target.value }),
      onBlur: () => {
        if (price) setEditingPrice(false);
        if (draft && !draft.saving && !draft.error) edits.commit(item, field, draft.value);
      },
      onKeyDown: (event: React.KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
        if (event.nativeEvent.isComposing) return;
        if (event.key === 'Escape') {
          event.stopPropagation();
          if (!draft?.saving) edits.change(item.id, field);
        }
        if (event.key === 'Enter' && field !== 'remark') event.currentTarget.blur();
      },
    };
    return control(field, label, field === 'remark' ? <Input.TextArea {...props} rows={2} />
      : <Input {...props} inputMode={field === 'purchase_price' ? 'decimal' : 'text'} />);
  }
  function select(field: 'status' | 'asset_scope' | 'in_rental', label: string, labels: Record<string, string>) {
    return control(field, label, <Select id={fieldId(field)} aria-label={label} disabled={disabled}
      value={String(fields[field]?.value ?? item[field])}
      options={options(labels).filter(option => option.value !== 'scrapped' || disabled)}
      onChange={value => edits.commit(item, field, value)} />);
  }
  const project = fields.purchase?.value;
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
    <section className="equipment-dist-fields">
      {text('name', '名称')}
      {text('spec', '规格型号')}
      {text('unit', '单位')}
      {text('purchase_price', '购买价格（元）')}
      {control('purchase_date', '购买日期', disabled ? <output id={fieldId('purchase_date')}>{item.purchase_date ?? item.purchase_date_text ?? '—'}</output>
        : <DateField id={fieldId('purchase_date')} label="购买日期" value={fields.purchase_date ? String(fields.purchase_date.value ?? '') : item.purchase_date}
          onChange={value => edits.commit(item, 'purchase_date', value)} />)}
      {select('asset_scope', '资产归属', scopeLabels)}
      <p className="equipment-dist-hint">修改列租赁表、当前状态或购买项目将即时同步盘点与开放草稿租赁月。</p>
      {control('purchase', '购买项目', <ProjectDualField showSubLabels id={fieldId('purchase')} label="购买项目" busy={disabled}
        value={project && typeof project === 'object' ? project : purchaseProject(item)}
        onChange={value => edits.commit(item, 'purchase', value)} />)}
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
