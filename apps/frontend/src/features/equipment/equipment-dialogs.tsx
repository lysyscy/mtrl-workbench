import { I8BindingStatus, useI8Binding } from '@/shared/i8/i8-fetch';
import type { RetryScope, RetryReceipt } from './equipment-ui';
import { useEffect, useRef, useState } from 'react';
import { ReadGrid } from '@/shared/grid/business-grid';
import Button from 'antd/es/button';
import Form from 'antd/es/form';
import Input from 'antd/es/input';
import InputNumber from 'antd/es/input-number';
import Select from 'antd/es/select';
import Segmented from 'antd/es/segmented';
import dayjs from 'dayjs';
import Decimal from 'decimal.js';
import { ApiError, uncertainWrite } from '@/shared/api/api';
import type { Project } from '@/shared/api/api';
import { ProjectPicker } from '@/shared/ui/ledger-controls';
import { equipmentApi as api } from './equipment-api';
import type { Create, EquipmentItem, EquipmentLocation, EquipmentPatch, ItemCategory, LocationValues, SyncResults, TransferRow } from './equipment-api';
import { I8ConnectionWaitStatus, useI8ActionWait, useI8Session } from '@/shared/i8/i8-session';
import {
  DateField,
  decimalField,
  formatNum,
  moneyField,
  flagLabels,
  issue,
  LedgerModal,
  LoadState,
  options,
  RetrySummary,
  retryTargets,
  scopeLabels,
  statusLabels,
  SyncTag,
  syncReceipt,
  useAccess,
  useLedgerAction,
  useLedgerQuery,
} from './equipment-ui';

export type DialogState =
  | { kind: 'create'; category: ItemCategory }
  | { kind: 'transfer'; items: EquipmentItem[] }
  | { kind: 'edit' | 'scrap'; item: EquipmentItem }
  | { kind: 'delete-transfer'; transfer: TransferRow }
  | { kind: 'retry-sync' }
  | { kind: 'locations' }
  | { kind: 'sync'; id: number };
type Props = {
  state: DialogState;
  close: () => void;
  done: (receipt: string) => void;
};
const required = [{ required: true, message: '请填写此项' }];
const today = () => dayjs().format('YYYY-MM-DD');

type ProjectValue = { id: number | null; custom: string | null };
const emptyProject: ProjectValue = { id: null, custom: null };
const hasProject = (value?: ProjectValue) => value?.id != null || !!value?.custom?.trim();
const projectRequired = {
  validator: (_rule: unknown, value?: ProjectValue) =>
    hasProject(value) ? Promise.resolve() : Promise.reject(new Error('请选择系统项目或非系统项目')),
};

function SystemProjectField({
  label, value, onChange, projects, disabled, emptyLabel = '选择系统项目',
}: {
  label: string;
  value?: number | null;
  onChange?: (value: number | null) => void;
  projects: Project[];
  disabled: boolean;
  emptyLabel?: string;
}) {
  return <ProjectPicker projects={projects} selected={value == null ? [] : [value]}
    label={label} emptyLabel={emptyLabel} allowClear disabled={disabled}
    pick={ids => onChange?.(ids[0] ?? null)} />;
}

function ProjectDualField({
  id, label, value = emptyProject, onChange, busy,
}: {
  id?: string;
  label: string;
  value?: ProjectValue;
  onChange?: (value: ProjectValue) => void;
  busy: boolean;
}) {
  const projects = useLedgerQuery(['project-options'], api.projectOptions);
  const locations = useLedgerQuery(['locations', false], () => api.locations());
  const available = locations.data?.items ?? [];
  const choices = available.map(location => ({ value: location.name, label: location.name, disabled: false }));
  if (value.custom && !available.some(location => location.name === value.custom)) {
    choices.push({ value: value.custom, label: value.custom, disabled: true });
  }
  return (
    <>
      <div className="equipment-project-field">
        <SystemProjectField label={label + '系统项目'} value={value.id}
          projects={projects.data?.items ?? []} disabled={busy || projects.isPending}
          onChange={projectId => onChange?.({ ...value, id: projectId })} />
        <Select
          {...(id ? { id } : {})}
          aria-label={label + '非系统项目'}
          value={value.custom || undefined}
          options={choices}
          allowClear
          showSearch={{ optionFilterProp: 'label' }}
          loading={locations.isPending}
          disabled={busy || locations.isPending}
          placeholder="选择非系统项目"
          popupMatchSelectWidth={false}
          onChange={custom => {
            const location = available.find(option => option.name === custom);
            onChange?.({ id: value.id ?? location?.default_project_id ?? null, custom: custom ?? null });
          }}
        />
      </div>
      {projects.error && <LoadState query={projects} />}
      {locations.error && <LoadState query={locations} />}
    </>
  );
}

const newLocation: LocationValues = { name: '', default_project_id: null, is_active: true };
const defaultProjectLabel = '默认归属系统项目';

function LocationDialog({ close }: { close: () => void }) {
  const locations = useLedgerQuery(['locations', true], () => api.locations(true));
  const projects = useLedgerQuery(['project-options'], api.projectOptions);
  const action = useLedgerAction();
  const { writable } = useAccess();
  const [add, setAdd] = useState(newLocation);
  const [filter, setFilter] = useState<'在用' | '全部'>('在用');
  const [edit, setEdit] = useState<{
    original: EquipmentLocation;
    name: string;
    defaultProjectId: number | null;
  } | null>(null);
  const disabled = !writable || action.busy;
  const editDirty = edit !== null && (edit.name !== edit.original.name ||
    edit.defaultProjectId !== edit.original.default_project_id);
  const visible = locations.data?.items.filter(location => filter === '全部' || location.is_active);
  return (
    <LedgerModal title="非系统项目维护" layout="pane" className="equipment-location-dialog" busy={action.busy}
      dirty={editDirty || !!add.name.trim() || add.default_project_id !== null} close={close}>
      <div className="equipment-location-toolbar">
        <form className="equipment-location-add" onSubmit={event => {
          event.preventDefault();
          const name = add.name.trim();
          if (disabled || !name) return;
          void action.run(async () => {
            await api.createLocation({ ...add, name });
            setAdd(newLocation);
          });
        }}>
          <Input aria-label="新增非系统项目名称" placeholder="非系统项目名称" disabled={disabled}
            value={add.name} onChange={event => setAdd({ ...add, name: event.target.value })} />
          <SystemProjectField label={defaultProjectLabel} emptyLabel={defaultProjectLabel + '（可选）'}
            value={add.default_project_id} projects={projects.data?.items ?? []}
            disabled={disabled || projects.isPending}
            onChange={id => setAdd({ ...add, default_project_id: id })} />
          <Button type="primary" htmlType="submit" aria-label="新增非系统项目"
            disabled={disabled || !add.name.trim()}>新增</Button>
        </form>
        <Segmented size="small" aria-label="筛选非系统项目" options={['在用', '全部']}
          value={filter} onChange={setFilter} disabled={edit !== null || action.busy} />
      </div>
      <LoadState query={locations} />
      {projects.error && <LoadState query={projects} />}
      {action.error && <p role="alert">{action.error}</p>}
      {visible && (
        <div className="wb-native-table-scroll equipment-location-scroll" tabIndex={0} role="region" aria-label="非系统项目列表">
          <table className="wb-native-table equipment-location-table">
            <thead><tr>
              <th scope="col">非系统项目名称</th>
              <th scope="col">{defaultProjectLabel}</th>
              <th scope="col">状态</th>
              <th scope="col">操作</th>
            </tr></thead>
            <tbody>
              {visible.length === 0 && <tr><td colSpan={4}>暂无{filter === '在用' ? '在用' : ''}非系统项目。</td></tr>}
              {visible.map(location => {
                const draft = edit?.original.id === location.id ? edit : null;
                return (
                  <tr key={location.id}>
                    <th scope="row">{draft
                      ? <Input size="small" autoFocus aria-label={'非系统项目名称 ' + location.name}
                          value={draft.name} disabled={disabled}
                          onChange={event => setEdit({ ...draft, name: event.target.value })} />
                      : location.name}</th>
                    <td>{draft
                      ? <SystemProjectField label={defaultProjectLabel + ' ' + location.name}
                          value={draft.defaultProjectId} projects={projects.data?.items ?? []}
                          disabled={disabled || projects.isPending}
                          onChange={id => setEdit({ ...draft, defaultProjectId: id })} />
                      : location.default_project_disp ?? '—'}</td>
                    <td><span className={'status-tag ' + (location.is_active ? 'status-positive' : 'status-neutral')}>
                      {location.is_active ? '在用' : '已停用'}
                    </span></td>
                    <td>
                      <div className="equipment-actions">
                        {draft ? <>
                          <Button size="small" type="primary" disabled={disabled || !editDirty || !draft.name.trim()}
                            onClick={() => void action.run(async () => {
                              await api.updateLocation(location.id, {
                                name: draft.name.trim(), default_project_id: draft.defaultProjectId,
                              });
                              setEdit(null);
                            })}>保存</Button>
                          <Button size="small" disabled={action.busy} onClick={() => setEdit(null)}>取消</Button>
                        </> : <>
                          <Button size="small" disabled={disabled || edit !== null}
                            onClick={() => setEdit({
                              original: location, name: location.name, defaultProjectId: location.default_project_id,
                            })}>编辑</Button>
                          <Button size="small" disabled={disabled || edit !== null}
                            onClick={() => void action.run(async () => {
                              await api.updateLocation(location.id, { is_active: !location.is_active });
                            })}>{location.is_active ? '停用' : '启用'}</Button>
                        </>}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="equipment-location-note">改名会同步更新已有设备、调拨和租赁记录中的非系统项目名称。</p>
    </LedgerModal>
  );
}

type EquipmentFormValues = Omit<Create, 'expected_codes' | 'item_category'> & {
  purchase: ProjectValue;
};

function EquipmentSyncWait({ cancel, saved = false }: { cancel: () => void; saved?: boolean }) {
  return <>
    {saved && <p role="status">本地已保存，等待同步 i8。</p>}
    <I8ConnectionWaitStatus />
    <Button onClick={cancel}>取消等待</Button>
  </>;
}

function useSavedEquipmentSync(kind: 'equipment' | 'transfers') {
  const { waiting, cancelWaiting, runWhenReady } = useI8ActionWait(kind);
  async function receipt(saved: { i8_sync: SyncResults; i8_sync_enabled: boolean }) {
    const ids = saved.i8_sync.filter(row => issue(row.status)).map(row => row.id);
    if (!saved.i8_sync_enabled || !ids.length) return syncReceipt(saved.i8_sync);
    try {
      const result = await runWhenReady(choice => api.retry({
        equipment_ids: kind === 'equipment' ? ids : [],
        transfer_ids: kind === 'transfers' ? ids : [],
      }, choice));
      if (result) {
        const fresh = new Map(result[kind].map(row => [row.id, row]));
        return syncReceipt(saved.i8_sync.map(row => fresh.get(row.id) ?? row));
      }
    } catch (error) {
      if (error instanceof ApiError && error.code === 'extension-outdated') return error.message;
      return '同步结果待核对，可在台账查看或补同步';
    }
    return syncReceipt(saved.i8_sync);
  }
  return { waiting, cancelWaiting, receipt };
}

function EquipmentForm({ state, close, done }: Props) {
  const item = state.kind === 'edit' ? state.item : null,
    category = state.kind === 'create' ? state.category : item!.item_category;
  const [form] = Form.useForm<EquipmentFormValues>();
  const initial = {
    name: item?.name,
    spec: item?.spec,
    unit: item ? item.unit : '台',
    quantity: '1',
    purchase_date: item ? item.purchase_date : today(),
    purchase: item ? {
      id: item.purchase_project_id,
      custom: item.purchase_project_custom ?? (item.purchase_project_id === null ? item.purchase_project : null),
    } : emptyProject,
    purchase_price: item?.purchase_price,
    asset_scope: item?.asset_scope ?? 'current_asset',
    in_rental: item?.in_rental ?? 'yes',
    status: item?.status ?? 'in_use',
    remark: item?.remark,
  };
  const [dirty, setDirty] = useState(false),
    action = useLedgerAction(),
    { writable } = useAccess();
  const currentMonth = today().slice(0, 7);
  const rentalMeta = useLedgerQuery(['rental-meta', currentMonth], () => api.rental(currentMonth), !item);
  const draftMonths = rentalMeta.data?.draft_months ?? [];
  const name = Form.useWatch('name', form),
    date = Form.useWatch('purchase_date', form),
    qty = Form.useWatch('quantity', form),
    inRental = Form.useWatch('in_rental', form),
    targetMonth = Form.useWatch('target_month', form);
  useEffect(() => {
    const fallback = rentalMeta.data?.open_draft_month;
    if (!item && fallback && !form.getFieldValue('target_month')) {
      form.setFieldValue('target_month', fallback);
    }
  }, [form, item, rentalMeta.data?.open_draft_month]);
  const preview = { name: name?.trim(), purchase_date: date, quantity: String(qty), item_category: category };
  const validPreview = !item && !!preview.name && !!date && Number(qty) > 0;
  const codes = useLedgerQuery(['codes', preview], () => api.preview(preview), validPreview);
  const [unknownCodes, setUnknownCodes] = useState<string[] | null>(null);
  const sync = useSavedEquipmentSync('equipment');
  async function save({ purchase, target_month, ...values }: EquipmentFormValues) {
    if (!writable) return;
    if (item) {
      const changes: EquipmentPatch = {};
      for (const [k, v] of Object.entries(values))
        if (v !== initial[k as keyof typeof initial]) Object.assign(changes, { [k]: v ?? null });
      if (purchase.id !== initial.purchase.id || purchase.custom?.trim() !== initial.purchase.custom?.trim()) {
        changes.purchase_project_id = purchase.id;
        changes.purchase_project_custom = purchase.custom?.trim() || null;
      }
      if (Object.keys(changes).length) await api.update(item.id, changes);
      done('设备资料已保存。');
    } else if (validPreview && codes.data && !unknownCodes) {
      try {
        const effectiveTarget = values.in_rental === 'yes' ? target_month : undefined;
        const result = await api.create({
          ...values,
          ...(effectiveTarget ? { target_month: effectiveTarget } : {}),
          purchase_project_id: purchase.id,
          purchase_project_custom: purchase.custom?.trim() || null,
          item_category: category,
          expected_codes: codes.data.codes,
        });
        await action.refresh();
        const directStart = Boolean(effectiveTarget && values.purchase_date && values.purchase_date.slice(0, 7) < effectiveTarget);
        done(
          '分布新增 ' +
            result.equipment.length +
            ' 条：' +
            result.codes.join('、') +
            '。盘点账面' +
            (result.inventory_item ? '已生成' : '未生成') +
            '；' +
            (directStart ? '租赁已直接计租 ' : '租赁带入待定 ') +
            result.rental_line_ids.length +
            ' 条；i8 ' +
            await sync.receipt(result) +
            '。'
        );
      } catch (e) {
        if (e instanceof ApiError && e.status === 409 && e.detail === 'expected_codes') {
          await codes.refetch();
        } else if (uncertainWrite(e)) {
          setUnknownCodes(codes.data.codes);
          throw new Error(
            '未收到完整的新增回执。请关闭窗口，刷新分布台账并按本批编号核对是否已创建，再决定是否重新新增。'
          );
        }
        throw e;
      }
    }
  }
  return (
    <LedgerModal
      layout="scroll-body"
      title={item ? '编辑设备资料' : category === 'equipment' ? '新增设备' : '新增周转材料'}
      busy={action.busy}
      dirty={dirty}
      close={close}
    >
      {sync.waiting && <EquipmentSyncWait cancel={sync.cancelWaiting} saved />}
      <Form
        className="dialog-form"
        layout="vertical"
        form={form}
        initialValues={initial}
        disabled={!writable || action.busy}
        onValuesChange={() => setDirty(true)}
        onFinish={(v) => void action.run(() => save(v))}
      >
        <div className="dialog-body">
          <div className="equipment-fields">
            <Form.Item name="name" label="名称" rules={required}>
              <Input />
            </Form.Item>
            <Form.Item name="spec" label="规格型号">
              <Input />
            </Form.Item>
            <Form.Item name="unit" label="单位">
              <Input />
            </Form.Item>
            {!item && (
              <Form.Item name="quantity" label="数量" rules={required}>
                <InputNumber
                  stringMode
                  {...decimalField}
                  min={category === 'equipment' ? '1' : '0.0001'}
                  precision={category === 'equipment' ? 0 : 4}
                />
              </Form.Item>
            )}
            <Form.Item name="purchase_date" label="购买日期" rules={item ? [] : required}>
              <DateField label="购买日期" />
            </Form.Item>
            <Form.Item className="equipment-project-form-item" name="purchase" label="购买项目"
              rules={!item || hasProject(initial.purchase) ? [projectRequired] : []}>
              <ProjectDualField label="购买项目" busy={!writable || action.busy} />
            </Form.Item>
            <Form.Item name="purchase_price" label="购买价格">
              <InputNumber stringMode {...moneyField} min="0" />
            </Form.Item>
            <Form.Item name="asset_scope" label="资产归属">
              <Select options={options(scopeLabels)} />
            </Form.Item>
            <Form.Item name="in_rental" label="列租赁表">
              <Select options={options(flagLabels)} />
            </Form.Item>
            {!item && inRental === 'yes' && (
              <Form.Item
                name="target_month"
                label="起租月份"
                rules={required}
                extra={
                  rentalMeta.data && draftMonths.length === 0
                    ? '当前无开放的草稿租赁月，请先在租赁表开启或取消确认对应月份。'
                    : date && targetMonth && date.slice(0, 7) < targetMonth
                      ? '购买日期早于起租月，将直接从所选起租月按正常计租生效，不回溯历史月。'
                      : undefined
                }
              >
                <Select
                  loading={rentalMeta.isPending}
                  placeholder={draftMonths.length ? '选择开放的草稿月份' : '暂无开放草稿月份'}
                  options={draftMonths.map(ym => ({ value: ym, label: ym }))}
                />
              </Form.Item>
            )}
            <Form.Item name="status" label="当前状态">
              <Select options={options(statusLabels).filter((x) => x.value !== 'scrapped')} />
            </Form.Item>
            <Form.Item name="remark" label="备注">
              <Input.TextArea />
            </Form.Item>
          </div>
          {validPreview && (
            <div aria-live="polite" className="equipment-preview">
              <strong>编号预览</strong>
              <LoadState query={codes} />
              {(unknownCodes ?? codes.data?.codes)?.join('、')}
            </div>
          )}
          {action.error && <p role="alert">{action.error}</p>}
        </div>
        <div className="dialog-actions">
          <Button
            type="primary"
            htmlType="submit"
            loading={action.busy}
            disabled={
              !writable ||
              !!unknownCodes ||
              (item ? !dirty : !validPreview || !codes.data || codes.isFetching || codes.isError)
            }
          >
            保存
          </Button>
        </div>
      </Form>
    </LedgerModal>
  );
}

function MovementForm({ state, close, done }: Props) {
  const transfer = state.kind === 'transfer',
    items = transfer ? state.items : state.kind === 'scrap' ? [state.item] : [];
  const [dirty, setDirty] = useState(false),
    action = useLedgerAction(),
    { writable } = useAccess();
  const sync = useSavedEquipmentSync('transfers');
  async function save(values: { project: ProjectValue; date: string; note: string }) {
    if (!writable) return;
    const ids = items.map((x) => x.id);
    if (transfer) {
      const r = await api.transfer({
        equipment_ids: ids,
        expected_from_projects: Object.fromEntries(items.map((item) => [item.id, item.current_project])),
        to_project_id: values.project.id,
        to_project_custom: values.project.custom?.trim() || null,
        transfer_date: values.date,
        remark: values.note,
      });
      await action.refresh();
      done(
        '分布更新 ' +
          r.equipment_ids.length +
          ' 条，已写入调拨记录 ' +
          r.transfers.length +
          ' 条。租赁归属待定 ' +
          r.rental_line_ids.length +
          ' 条；i8 ' +
          await sync.receipt(r) +
          '。'
      );
    } else {
      const r = await api.scrap({ equipment_ids: ids, scrap_date: values.date, reason: values.note });
      done('已登记报废 ' + r.scraps.length + ' 条，待确认停租 ' + r.rental_line_ids.length + ' 条。');
    }
  }
  return (
    <LedgerModal
      layout="scroll-body"
      title={transfer ? (items.length > 1 ? '批量调拨' : '设备调拨') : '登记报废'}
      busy={action.busy}
      dirty={dirty}
      close={close}
    >
      {sync.waiting && <EquipmentSyncWait cancel={sync.cancelWaiting} saved />}
      <Form
        className="dialog-form"
        layout="vertical"
        initialValues={{ date: today() }}
        disabled={!writable || action.busy}
        onValuesChange={() => setDirty(true)}
        onFinish={(v) => void action.run(() => save(v))}
      >
        <div className="dialog-body">
          <div className="equipment-selection" tabIndex={0} role="region" aria-label="已选设备">
            <ReadGrid<EquipmentItem>
              table="equipment-movement"
              label={transfer ? '调出设备' : '报废设备'}
              rows={items}
              columns={[
                { field: 'code', headerName: '编号' },
                { field: 'name', headerName: '名称' },
                { field: 'spec', headerName: '规格型号' },
                { field: 'current_project', headerName: transfer ? '调出项目' : '所在项目' },
              ]}
              rowId={(row) => String(row.id)}
              domLayout="normal"
              style={{ height: Math.min(15, 4 + items.length * 2.4) + 'em' }}
            />
          </div>
          {!transfer && items[0] && <ScrapImpact item={items[0]} />}
          {transfer && (
            <Form.Item name="project" label="调入项目" rules={[projectRequired]}>
              <ProjectDualField label="调入项目" busy={!writable || action.busy} />
            </Form.Item>
          )}
          <Form.Item name="date" label={transfer ? '调拨日期' : '报废日期'} rules={required}>
            <DateField label={transfer ? '调拨日期' : '报废日期'} />
          </Form.Item>
          <Form.Item name="note" label={transfer ? '调拨备注' : '报废原因'}>
            <Input.TextArea />
          </Form.Item>
          {action.error && <p role="alert">{action.error}</p>}
        </div>
        <div className="dialog-actions">
          <Button type="primary" htmlType="submit" danger={!transfer} loading={action.busy}>
            {transfer ? '确认调拨' : '确认报废'}
          </Button>
        </div>
      </Form>
    </LedgerModal>
  );
}

function ScrapImpact({ item }: { item: EquipmentItem }) {
  if (!item.inventory_name || item.inventory_book_qty === null || item.inventory_count_qty === null) return null;
  const Amount = Decimal.clone({ precision: 40 });
  const bookLeft = new Amount(item.inventory_book_qty).minus(item.quantity);
  const countLeft = new Amount(item.inventory_count_qty).minus(item.quantity);
  const removed = bookLeft.isZero() && countLeft.lte(0);
  return (
    <p className="equipment-receipt">
      将同步从盘点表《{item.inventory_name}》扣减 {formatNum(item.quantity)} {item.unit ?? '台'}
      （{removed ? '扣完后该行将从盘点表移出' : '扣后账面剩 ' + formatNum(bookLeft.toFixed()) + ' ' + (item.unit ?? '台')}）。
    </p>
  );
}

function useEquipmentRetry(key: string) {
  const action = useLedgerAction();
  const { readNotice, mode } = useI8Session();
  const { waiting, cancelWaiting, runWhenReady } = useI8ActionWait(key);
  const cancelled = useRef(false);
  const [stopped, setStopped] = useState<{ cancelled: boolean; message: string } | null>(null);
  const [receipt, setReceipt] = useState<RetryReceipt | null>(null);
  const [sending, setSending] = useState(0);
  function cancel() {
    if (!waiting) return;
    cancelled.current = true;
    cancelWaiting();
  }
  function run(scope: RetryScope) {
    void action.run(async () => {
      cancelled.current = false;
      setStopped(null);
      setReceipt(null);
      const { ids, total } = retryTargets(scope);
      setSending(total);
      const start = performance.now();
      try {
        const result = await runWhenReady(choice => api.retry(ids, choice));
        if (result) setReceipt({ scope, result, duration: (performance.now() - start) / 1000 });
        else setStopped({ cancelled: cancelled.current, message: cancelled.current ? '已取消本次 i8 补同步等待。'
          : readNotice() || 'i8 连接未就绪，本次补同步未执行，请检查 i8 连接状态后重试。' });
      } finally {
        setSending(0);
      }
    });
  }
  const feedback = <>
    {waiting ? <I8ConnectionWaitStatus /> : sending > 0 &&
      <p role="status">正在向 i8 补同步 {sending} 项，请稍候…</p>}
    {stopped && (stopped.cancelled ? <p role="status">{stopped.message}</p>
      : <p className="notice" role="alert">{stopped.message}</p>)}
    {action.error && <p className="notice" role="alert">{action.error}</p>}
    {receipt && <RetrySummary {...receipt} />}
  </>;
  return { run, cancel, waiting, feedback, mode, complete: !!receipt, retrying: action.busy && !waiting };
}

function EquipmentRetrySyncDialog({ close }: { close: () => void }) {
  const { writable, me, enabled } = useAccess();
  const query = useLedgerQuery(['sync-issues'], api.issues);
  const pending = query.data;
  const target = pending && retryTargets(pending);
  const config = useI8Binding(me, enabled);
  const { run, waiting, cancel, retrying, complete, mode, feedback } = useEquipmentRetry('retry-sync');
  const unavailable = config.isFetching || config.isError || !config.data?.ready || config.data.account !== me?.account;
  return <LedgerModal title="一键补同步 i8" layout="scroll-body" compact busy={retrying}
    close={close} beforeRequestClose={cancel} footer={<div className="dialog-actions">
      {waiting ? <Button onClick={cancel}>取消等待</Button>
        : complete ? <Button disabled={retrying} onClick={close}>关闭</Button> : <>
          <Button disabled={retrying} onClick={close}>取消</Button>
          <Button type="primary" loading={retrying}
            disabled={!writable || retrying || !target?.total || unavailable || query.isError}
            onClick={() => pending && run(pending)}>确认补同步</Button>
        </>}
    </div>}>
    {!complete && <>
      <LoadState query={query} />
      {target && <p>{target.total ? '待补同步' + target.label : '当前没有需要补同步的设备或调拨记录。'}</p>}
      <I8BindingStatus config={config} me={me} busy={retrying || waiting} mode={mode} />
    </>}
    {feedback}
  </LedgerModal>;
}

function SyncDetails({ id, close }: { id: number; close: () => void }) {
  const query = useLedgerQuery(['detail', id], () => api.detail(id));
  const { writable } = useAccess();
  const { run, waiting, cancel, retrying, feedback } = useEquipmentRetry(String(id));
  const detail = query.data;
  const transfers = detail?.transfers.filter(row => issue(row.i8_sync_status)) ?? [];
  return (
    <LedgerModal title="i8 同步与来源" layout="scroll-body" compact busy={retrying} beforeRequestClose={cancel} close={close}>
      <div className="dialog-body">
        <LoadState query={query} />
        {detail && <>
          <p><SyncTag status={detail.i8_sync.status} showNormal /></p>
          {issue(detail.i8_sync.status) && <>
            {detail.i8_sync.message && <p>{detail.i8_sync.message}</p>}
            {detail.i8_sync.snapshot_json && (
              <details><summary>i8 设备快照</summary><pre>{detail.i8_sync.snapshot_json}</pre></details>
            )}
            {transfers.map(row => row.i8_conflict_json && (
              <details key={row.id}>
                <summary>{row.transfer_date ?? '日期未登记'} 调拨冲突快照</summary>
                {row.i8_sync_message && <p>{row.i8_sync_message}</p>}
                <pre>{row.i8_conflict_json}</pre>
              </details>
            ))}
            <Button loading={retrying || waiting} disabled={!writable || retrying || waiting}
              onClick={() => run({ equipment: [detail.equipment], transfers })}>补同步 i8</Button>
          </>}
          <details className="equipment-history-source">
            <summary>历史接续来源</summary>
            <dl>
              <dt>分布来源</dt><dd>{detail.equipment.source_info ?? '—'}</dd>
              <dt>盘点底稿行</dt><dd>{detail.equipment.inventory_source_row ?? '—'}</dd>
              <dt>租赁底稿行</dt><dd>{detail.equipment.rental_source_row ?? '—'}</dd>
            </dl>
          </details>
        </>}
        {feedback}
        {waiting && <Button onClick={cancel}>取消等待</Button>}
      </div>
    </LedgerModal>
  );
}

function DeleteTransferDialog({ transfer, close, done }: { transfer: TransferRow } & Pick<Props, 'close' | 'done'>) {
  const { writable } = useAccess();
  const action = useLedgerAction();
  return (
    <LedgerModal layout="compact" compact title="删除调拨记录" busy={action.busy} close={close}>
      <p>{transfer.code} · {transfer.transfer_date ?? '日期未登记'} · {transfer.from_project} → {transfer.to_project}</p>
      <p>删除后，设备将回到上一次调入的项目；没有更早的调拨记录时，回到购买项目。系统会同时清理这笔调拨的草稿租赁归属。</p>
      {action.error && <p role="alert">{action.error}</p>}
      <div className="dialog-actions">
        <Button disabled={action.busy} onClick={close}>取消</Button>
        <Button type="primary" danger loading={action.busy} disabled={!writable} onClick={() => void action.run(async () => {
          const result = await api.deleteTransfer(transfer.id);
          done(`已删除调拨记录 #${result.deleted_transfer_id}，设备 ${transfer.code} 已回到 ${result.reverted_project}。`);
        })}>删除调拨记录</Button>
      </div>
    </LedgerModal>
  );
}

export function EquipmentDialog(props: Props) {
  const state = props.state;
  if (state.kind === 'retry-sync') return <EquipmentRetrySyncDialog close={props.close} />;
  if (state.kind === 'locations') return <LocationDialog close={props.close} />;
  if (state.kind === 'sync') return <SyncDetails id={state.id} close={props.close} />;
  if (state.kind === 'delete-transfer') return <DeleteTransferDialog {...props} transfer={state.transfer} />;
  if (state.kind === 'edit' || state.kind === 'create') return <EquipmentForm {...props} />;
  return <MovementForm {...props} />;
}
