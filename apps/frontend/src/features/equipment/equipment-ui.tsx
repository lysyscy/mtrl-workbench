import { issue } from './equipment-distribution-model';
import type { Identity } from '@/shared/api/api';
import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { createContext, useContext, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { QueryClient } from '@tanstack/react-query';
import Button from 'antd/es/button';
import DatePicker from 'antd/es/date-picker';
import dayjs from 'dayjs';
import Decimal from 'decimal.js';
import type { ColDef } from 'ag-grid-community';
import { BusinessModal } from '@/shared/ui/business-modal';
import type { BusinessModalLayout } from '@/shared/ui/business-modal';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { I8ReceiptSummary } from '@/shared/i8/i8-receipt-summary';
import type { equipmentApi as api, SyncResults, SyncStatus } from './equipment-api';
import { uncertainWrite } from '@/shared/api/api';
import { valueFilterColumn } from '@/shared/grid/grid-value-filter';
import type { FilterValue, ValueFilterKind } from '@/shared/grid/grid-value-filter-model';

export const EquipmentAccess = createContext({ me: null as Identity | null, enabled: false, writable: false });
export const useAccess = () => useContext(EquipmentAccess);
export const scopeLabels = { current_asset: '流动资产', fixed_asset: '固定资产', off_book: '不在账' };
export const flagLabels = { yes: '是', no: '否', pending: '待核' };
export const statusLabels = { in_use: '在用', damaged: '损坏', pending_scrap: '待报废', scrapped: '已报废' };
export const syncLabels = {
  pending: '待同步',
  synced: '已同步',
  failed: '同步失败',
  conflict: '同步冲突',
  not_applicable: '无需同步',
};
export const options = (labels: Record<string, string>) =>
  Object.entries(labels).map(([value, label]) => ({ value, label }));
export const rowId = (row: { id: number }) => String(row.id);
export { issue };
export function SyncTag({ status, showNormal = false }: { status: SyncStatus; showNormal?: boolean }) {
  if (!showNormal && !issue(status)) return null;
  const tone = status === 'pending' ? 'status-pending' : issue(status) ? 'status-negative' : 'status-neutral';
  return <span className={'status-tag ' + tone}>{syncLabels[status]}</span>;
}

export function decimalInput(value: string) {
  return value.includes('.') ? value.replace(/0+$/, '').replace(/\.$/, '') : value;
}

export function formatNum(value: FilterValue) {
  if (value == null || value === '') return '—';
  const [whole, fraction] = decimalInput(String(value)).split('.');
  const grouped = groupDigits(whole!);
  return fraction ? grouped + '.' + fraction : grouped;
}

function groupDigits(whole: string) {
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

export function formatMoney(value: FilterValue) {
  if (value == null || value === '') return '—';
  const fixed = new Decimal(String(value)).toFixed(2, Decimal.ROUND_HALF_UP);
  return groupDigits(fixed);
}

export const decimalField = {
  formatter: (value: string | undefined, info: { userTyping: boolean; input: string }) =>
    info.userTyping ? info.input : value == null || value === '' ? '' : formatNum(value),
  parser: (value?: string) => value?.replaceAll(',', '') ?? '',
};

export const moneyField = {
  ...decimalField,
  formatter: (value: string | undefined, info: { userTyping: boolean; input: string }) =>
    info.userTyping ? info.input : value == null || value === '' ? '' : formatMoney(value),
  inputMode: 'decimal' as const,
  precision: 2,
};

export function ledgerColumn<T>(
  column: ColDef<T>,
  value: (row: T) => FilterValue,
  kind: ValueFilterKind = 'text',
  format = formatNum,
) {
  return valueFilterColumn<T>({
    ...column,
    sortable: true,
    valueGetter: layoutCallback(({ data }) => data ? value(data) : null),
    ...(kind === 'number' ? { valueFormatter: ({ value }) => format(value) } : {}),
  }, { kind, value, ...(kind === 'number' ? { format } : {}) });
}

export function projectTitle(disp: string | null, custom: string | null, display: string) {
  return disp && custom && disp !== custom ? '归属系统项目：' + disp : display;
}
export function syncReceipt(results: { status: SyncStatus }[]) {
  return options(syncLabels)
    .map(({ value, label }) => ({ label, n: results.filter((r) => r.status === value).length }))
    .filter((x) => x.n)
    .map((x) => x.label + ' ' + x.n + ' 项')
    .join('、');
}
export type RetryScope = Awaited<ReturnType<typeof api.issues>>;
export type RetryReceipt = {
  scope: RetryScope;
  result: Awaited<ReturnType<typeof api.retry>>;
  duration: number;
};

export function retryTargets({ equipment, transfers }: RetryScope) {
  const linked = new Set(transfers.map(row => row.equipment_id));
  const equipment_ids = equipment.filter(row => !linked.has(row.id)).map(row => row.id);
  const transfer_ids = transfers.map(row => row.id);
  const total = equipment_ids.length + transfer_ids.length;
  return { ids: { equipment_ids, transfer_ids }, total,
    label: `设备 ${equipment_ids.length} 台、调拨记录 ${transfer_ids.length} 条，共 ${total} 项` };
}

export function RetrySummary({ scope, result, duration }: RetryReceipt) {
  const equipment = new Map(scope.equipment.map(row => [row.id, row]));
  const transfers = new Map(scope.transfers.map(row => [row.id, row]));
  const rows = [...result.equipment, ...result.transfers];
  const counts = (['synced', 'pending', 'failed', 'conflict', 'not_applicable'] as const).map(status => ({
    label: syncLabels[status], value: rows.filter(row => row.status === status).length,
    unit: '项', attention: status === 'failed' || status === 'conflict',
  }));
  const problems = rows.filter(row => issue(row.status));
  const status = !rows.length ? 'empty' : !problems.length ? 'success'
    : rows.every(row => row.status === 'failed' || row.status === 'conflict') ? 'failed' : 'partial';
  const labels = { empty: '无可补同步项', success: '补同步完成', failed: '补同步失败', partial: '部分未同步' };
  function item(key: string, label: string, row: SyncResults[number]) {
    return issue(row.status) && <li key={key}>
      <strong>{label}</strong> <SyncTag status={row.status} />
      {row.message && <p>{row.message}</p>}
    </li>;
  }
  return <>
    <I8ReceiptSummary status={status} statusLabel={labels[status]} startedAt="" duration={duration}
      scope={retryTargets(scope).label} groups={[{ counts }]} />
    {problems.length > 0 && <section className="i8-receipt-section">
      <h3>未同步明细</h3>
      <ul className="i8-receipt-list">
        {result.equipment.map(row => {
          const eq = equipment.get(row.id);
          return item('equipment-' + row.id, eq ? `${eq.code} ${eq.name}` : `设备 #${row.id}`, row);
        })}
        {result.transfers.map(row => {
          const t = transfers.get(row.id);
          return item('transfer-' + row.id, t
            ? `调拨 #${row.id} · ${t.transfer_date ?? '日期未登记'} ${t.from_project} → ${t.to_project}`
            : `调拨 #${row.id}`, row);
        })}
      </ul>
    </section>}
  </>;
}

export function retrySyncFeedback(
  results: readonly { status: SyncStatus; message?: string | null }[],
  prefix = '',
): { text: string; alert: boolean } {
  if (!results.length) {
    return { text: `${prefix}没有可补同步的记录（可能已同步或不适用 i8 同步）。`, alert: false };
  }
  const summary = syncReceipt([...results]);
  const reasons = [...new Set(
    results
      .filter((row) => row.status !== 'synced' && row.message?.trim())
      .map((row) => row.message!.trim()),
  )];
  const detail = reasons.length
    ? `（${reasons.slice(0, 2).join('；')}${reasons.length > 2 ? ` 等 ${reasons.length} 条说明` : ''}）`
    : '';
  const alert = results.some((row) => row.status === 'failed' || row.status === 'conflict');
  return { text: `${prefix}${summary || '已完成核对'}${detail}`, alert };
}
export function useLedgerQuery<T>(key: readonly unknown[], load: () => Promise<T>, active = true) {
  const { enabled } = useAccess();
  return useQuery({ queryKey: ['equipment-ledger', ...key], queryFn: load, enabled: enabled && active });
}
export async function invalidateRentalConsumers(client: QueryClient) {
  await Promise.all(['mechanical-state', 'process'].map(async (key) => {
    const queryKey = [key];
    await client.cancelQueries({ queryKey });
    await client.invalidateQueries({ queryKey });
  }));
}

export function useLedgerAction() {
  const client = useQueryClient(),
    lock = useRef(false);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  async function refresh() {
    await Promise.all([
      client.invalidateQueries({ queryKey: ['equipment-ledger'] }),
      invalidateRentalConsumers(client),
    ]);
  }
  async function run(fn: () => Promise<void>, refreshAfter = true) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      await fn();
      if (refreshAfter) await refresh();
    } catch (e) {
      setError(
        (e instanceof Error ? e.message : '操作失败。') +
          (refreshAfter && uncertainWrite(e) ? ' 请重读台账核对结果后再操作。' : '')
      );
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  return { run, refresh, busy, error };
}
export function LoadState({
  query,
}: {
  query: { isPending: boolean; error: Error | null; refetch: () => unknown };
}) {
  if (query.error)
    return (
      <p role="alert">
        {query.error.message} <Button onClick={() => void query.refetch()}>重新读取</Button>
      </p>
    );
  return query.isPending ? <p role="status">正在读取…</p> : null;
}
export function DateField({
  id,
  value,
  onChange,
  month = false,
  clearable = true,
  label,
}: {
  id?: string;
  value?: string | null;
  onChange?: (v: string | null) => void;
  month?: boolean;
  clearable?: boolean;
  label: string;
}) {
  const format = month ? 'YYYY-MM' : 'YYYY-MM-DD';
  return (
    <DatePicker
      {...(id ? { id } : {})}
      aria-label={label}
      picker={month ? 'month' : 'date'}
      format={format}
      allowClear={clearable}
      value={value ? dayjs(value) : null}
      onChange={(v) => onChange?.(v ? v.format(format) : null)}
    />
  );
}
export function LedgerModal({
  title,
  busy = false,
  dirty = false,
  compact = false,
  className = '',
  layout = 'compact',
  close,
  beforeRequestClose,
  footer,
  children,
}: {
  title: string;
  busy?: boolean;
  dirty?: boolean;
  compact?: boolean;
  className?: string;
  layout?: BusinessModalLayout;
  close: () => void;
  beforeRequestClose?: () => void;
  footer?: ReactNode;
  children: ReactNode;
}) {
  const closing = useDialogClose({ busy, dirty, close, ...(beforeRequestClose && { beforeRequestClose }) });
  return (
    <BusinessModal
      open
      titleId="equipment-dialog"
      className={['equipment-dialog', compact ? 'equipment-dialog-compact' : '', className].filter(Boolean).join(' ')}
      requestClose={closing.requestClose}
      layout={layout}
    >
      <DialogContents titleId="equipment-dialog" title={title} closing={closing} footer={footer}>
        {children}
      </DialogContents>
    </BusinessModal>
  );
}
