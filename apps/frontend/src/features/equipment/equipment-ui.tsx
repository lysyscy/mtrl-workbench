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
import type { SyncStatus } from './equipment-api';
import { uncertainWrite } from '@/shared/api/api';
import { valueFilterColumn } from '@/shared/grid/grid-value-filter';
import type { FilterValue, ValueFilterKind } from '@/shared/grid/grid-value-filter-model';

export const EquipmentAccess = createContext({ enabled: false, writable: false });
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
export const issue = (status: SyncStatus) => ['pending', 'conflict', 'failed'].includes(status);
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
  value,
  onChange,
  month = false,
  clearable = true,
  label,
}: {
  value?: string | null;
  onChange?: (v: string | null) => void;
  month?: boolean;
  clearable?: boolean;
  label: string;
}) {
  const format = month ? 'YYYY-MM' : 'YYYY-MM-DD';
  return (
    <DatePicker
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
  footer?: ReactNode;
  children: ReactNode;
}) {
  const closing = useDialogClose({ busy, dirty, close });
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
