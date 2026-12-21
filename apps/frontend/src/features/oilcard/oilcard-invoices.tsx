import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import Button from 'antd/es/button';
import Dropdown from 'antd/es/dropdown';
import Select from 'antd/es/select';
import { createContext, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { useQueryClient } from '@tanstack/react-query';
import type { UseQueryResult } from '@tanstack/react-query';
import type { ColDef, FilterChangedEvent, GridApi, ICellRendererParams, IHeaderParams } from 'ag-grid-community';
import { ApiError, cents, decimal, money, projectLabel, requestFile, requestJson, saveBlob } from '@/shared/api/api';
import type { Identity, Project } from '@/shared/api/api';
import { BusinessGrid } from '@/shared/grid/business-grid';
import { contentWidth, fixedWidth } from '@/shared/grid/grid';
import { completeColumnWidth } from '@/shared/grid/grid-text';
import { valueFilterColumn } from '@/shared/grid/grid-value-filter';
import type { ValueFilterOptions } from '@/shared/grid/grid-value-filter';
import { valueFilterPasses } from '@/shared/grid/grid-value-filter-model';
import type { ValueFilterModel } from '@/shared/grid/grid-value-filter-model';
import { readHistory } from '@/shared/history/history';
import type { OilArchives } from './oilcard-api';
import { getOilReconciliation } from './oilcard-ledger-api';
import { getOilArchives } from './oilcard-api';
import { changeOilInvoice, confirmOilInvoiceAttribution, getOilInvoices, readOilReceipt, receiveOilInvoice, saveOilInvoiceRemark } from './oilcard-invoice-api';
import type { OilInvoice, OilInvoices } from './oilcard-invoice-api';
import { OilInvoiceDialog } from './oilcard-invoice-dialogs';
import type { InvoiceAction } from './oilcard-invoice-dialogs';
import { OilManualRegistration } from './oilcard-manual-registration';
import type { OilManualRegistrationForm } from './oilcard-manual-registration';
import { OilReceiveDialog } from './oilcard-receive';
import { OilOriginalPreview } from './oilcard-original-preview';
import type { OilAccount } from './oilcard-api';
import { OilPdfReceiveDialog } from './oilcard-receive-detail';
import type { OilPdfUpload } from './oilcard-receive-detail';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { FirstReadRegion, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';
import { OilPopupCell } from './oilcard-cell-editor';
import { ReadModeTextCell } from '@/shared/grid/read-mode-cell';
import type { OilScopeFilter } from './oilcard-scope-types';

type Row = OilInvoice & { project: string; account: string; total?: boolean };
type Draft = { id: number; field: 'remark' | 'allocation'; original: string; value: string; project_id: number; account_id: number; error: string };
type AttributionOption = { value: number; label: string };
type AccountOption = AttributionOption & { projectId: number };
const InvoiceCells = createContext<{ drafts: Record<string, Draft>; disabled: boolean; structuralDisabled: boolean; projectOptions: AttributionOption[]; accountOptions: ReadonlyMap<number, AttributionOption[]>; accountOptionById: ReadonlyMap<number, AccountOption>; exportIds: ReadonlySet<number>; exportable: number; change: (row: Row, field: 'remark' | 'project_id' | 'account_id', value: string) => void; save: (key: string) => void; act: (mode: 'edit' | 'delete', row: Row) => void; preview: (row: Row, id: number) => void } | null>(null);
function InvoiceSelection({ data: row, node }: ICellRendererParams<Row>) {
  const { exportIds } = useContext(InvoiceCells)!;
  if (!row?.originals.length || node.rowPinned) return null;
  return <button type="button" className="oilcard-export-check" role="checkbox" aria-label={`选中发票 ${row.invoice_no || row.id} 的原件`}
    aria-checked={exportIds.has(row.id)} onClick={event => { event.stopPropagation(); node.setSelected(!node.isSelected()); }} />;
}
function InvoiceSelectAll({ api }: IHeaderParams<Row>) {
  const { exportIds, exportable } = useContext(InvoiceCells)!;
  const checked = exportIds.size > 0 && exportIds.size === exportable;
  return <button type="button" className="oilcard-export-check" role="checkbox" aria-label="选中筛选结果中的全部发票原件"
    aria-checked={checked || (exportIds.size > 0 ? 'mixed' : false)} disabled={!exportable}
    onClick={() => checked ? api.deselectAll('filtered') : api.selectAll('filtered')} />;
}
function InvoiceActions({ data: row, node }: ICellRendererParams<Row>) {
  const { structuralDisabled, act, preview } = useContext(InvoiceCells)!;
  if (!row || node.rowPinned) return null;
  return <div className="oilcard-row-actions">
    {row.originals[0] && <Button size="small" onClick={event => { event.stopPropagation(); preview(row, row.originals[0]!.id); }}>查看原件</Button>}
    <Button size="small" disabled={structuralDisabled || row.status === 'voided'} onClick={() => act('edit', row)}>修改</Button>
    <Button size="small" danger disabled={structuralDisabled} onClick={() => act('delete', row)}>删除</Button>
  </div>;
}
function RemarkCell({ data: row, node }: ICellRendererParams<Row>) {
  const state = useContext(InvoiceCells)!;
  if (!row || node.rowPinned) return '';
  const key = `remark:${row.id}`, draft = state.drafts[key];
  const label = `发票备注：${row.invoice_no || `待核 #${row.id}`}`, value = draft?.value ?? row.remark;
  return <ReadModeTextCell key={key} label={label} value={value} shown={value} disabled={state.disabled} invalid={Boolean(draft?.error)}
    change={value => state.change(row, 'remark', value)} save={() => state.save(key)} />;
}

function canAssignInvoice(row: OilInvoice) {
  return row.status !== 'voided' && (row.manual_request_id || row.invoice_no && row.invoice_date) && row.amount !== null && (row.kind === 'credit' || cents(row.amount) > 0n);
}

function AttributionCell({ data: row, node, colDef }: ICellRendererParams<Row>) {
  const state = useContext(InvoiceCells)!;
  if (!row || node.rowPinned) return '';
  const field = colDef?.field === 'project' ? 'project_id' : 'account_id', saved = row.allocations[0];
  if (row.allocations.length > 1) {
    const shown = row[field === 'project_id' ? 'project' : 'account'];
    return <span className="oilcard-cell-value" title={shown}>{shown}</span>;
  }
  const draft = state.drafts[`allocation:${row.id}`], project = draft?.project_id ?? saved?.project_id ?? 0, account = draft?.account_id ?? saved?.account_id ?? 0;
  const canAssign = canAssignInvoice(row);
  const group = state.accountOptions.get(project) ?? [];
  const selectedAccount = state.accountOptionById.get(account);
  const options = field === 'project_id' ? state.projectOptions : selectedAccount && selectedAccount.projectId !== project
    ? Array.from(state.accountOptionById.values()).filter(option => option.projectId === project || option === selectedAccount)
    : group;
  const value = (field === 'project_id' ? project : account) || null;
  const shown = options.find(option => option.value === value)?.label ?? (value ? row[field === 'project_id' ? 'project' : 'account'] : canAssign ? '待确认' : '先核对票面');
  const label = `${field === 'project_id' ? '发票项目' : '发票账户'}：${row.invoice_no || `待核 #${row.id}`}`;
  return <OilPopupCell key={`${row.id}:${field}`} label={label} value={shown} disabled={state.disabled || !canAssign} invalid={Boolean(draft?.error)} popupOnActivate>
    {popupChanged => <Select aria-label={label} value={value} autoFocus defaultOpen placeholder="请选择" options={options}
      onOpenChange={popupChanged} classNames={{ popup: { root: 'oilcard-cell-popup' } }} showSearch={{ optionFilterProp: 'label' }}
      status={draft?.error ? 'error' : ''} onChange={next => state.change(row, field, String(next))} />}
  </OilPopupCell>;
}
const pairKey = (row: OilInvoice) => row.allocations.length === 1 ? `${row.allocations[0]!.project_id}:${row.allocations[0]!.account_id}` : '';
const dateLabel = (row: OilInvoice) => row.invoice_date || row.manual_date_text;
const numberLabel = (row: OilInvoice) => row.invoice_no || (row.manual_request_id ? '手工登记' : null);

function sameAttributionValue(a: Row | undefined, b: Row | undefined, field: 'project' | 'account') {
  if (!a || !b) return a === b;
  return a[field] === b[field] && a.status === b.status && a.kind === b.kind &&
    a.invoice_no === b.invoice_no && a.invoice_date === b.invoice_date && a.amount === b.amount &&
    a.allocations.length === b.allocations.length && pairKey(a) === pairKey(b);
}

export function OilInvoiceSheet({ me, archives, projects, active, visible, blocked, scale, locked, onWriteLock, onUncertain, query, scope, pendingCount, actions }: {
  me: Identity | null; archives: OilArchives; projects: Project[]; active: boolean; visible: boolean; blocked: boolean; scale: number; locked: boolean;
  query: UseQueryResult<OilInvoices>; scope: OilScopeFilter; pendingCount: number; actions: HTMLDivElement | null;
  onWriteLock: (value: boolean) => void; onUncertain: (value: boolean) => void;
}) {
  const client = useQueryClient();
  const [selected, setSelected] = useState(0), [originalId, setOriginalId] = useState(0), [preparing, setPreparing] = useState(false);
  const [{ exportIds, exportable }, setExportSelection] = useState<{ exportIds: ReadonlySet<number>; exportable: number }>({ exportIds: new Set(), exportable: 0 });
  const [preview, setPreview] = useState<{ invoice: OilInvoice; originalId: number } | null>(null);
  const [uploads, setUploads] = useState<OilPdfUpload[]>([]);
  const [filters, setFilters] = useState<Record<string, ValueFilterModel>>({}), [result, setResult] = useState('');
  const [downloadError, setDownloadError] = useState(''), [downloading, setDownloading] = useState(false);
  const [dialog, setDialog] = useState<{ mode: InvoiceAction; row: OilInvoice; sourceId: number | null } | { mode: 'manual'; form: OilManualRegistrationForm } | null>(null);
  const [manual] = useState(() => new OilManualRegistration());
  const manualPhase = useSyncExternalStore(manual.subscribe, manual.getPhase);
  const [receiveOpen, setReceiveOpen] = useState(false), [batchLocked, setBatchLocked] = useState(false), [batchUncertain, setBatchUncertain] = useState(false);
  const [pdfOpen, setPdfOpen] = useState<'pdf' | 'pending' | null>(null);
  const downloadRequest = useRef<AbortController | null>(null), alive = useRef(true), upload = useRef<{ index: number; digest: string; message?: string } | null>(null);
  useEffect(() => { alive.current = true; return () => { alive.current = false; downloadRequest.current?.abort(); }; }, []);
  useEffect(() => { if (!active || blocked) downloadRequest.current?.abort(); }, [active, blocked]);
  const current = useRef(query.data); current.current = query.data;
  const saves = useCellSaveQueue<Draft, OilInvoices>({
    enabled: active && !blocked && Boolean(me), canWrite: Boolean(query.data && !query.isError && !locked),
    read: async submitted => {
      const data = !submitted && pdfOpen && !upload.current ? await reloadAttribution() : await reload(submitted?.field !== 'remark');
      if (!submitted) {
        const readback = manual.readBack(data.invoices);
        if (readback) {
          if ('id' in readback) { setSelected(readback.id); setOriginalId(0); }
          if (readback.message) setResult(readback.message);
        }
      }
      return data;
    },
    write: async (draft, signal) => {
      const row = current.current?.invoices.find(r => r.id === draft.id);
      if (!row || (draft.field === 'remark' ? row.remark : pairKey(row)) !== draft.original) throw new ApiError('发票字段已变化，请重读核对保留输入。', 409);
      if (draft.field === 'remark') await saveOilInvoiceRemark(row, draft.value, signal);
      else await changeOilInvoice(row, 'allocations', { allocations: [{ project_id: draft.project_id, account_id: draft.account_id, amount: row.amount }] }, signal);
    },
    acknowledge: (present, submitted) => present.value === submitted.value && present.project_id === submitted.project_id && present.account_id === submitted.account_id ? undefined : { ...present, original: submitted.field === 'remark' ? submitted.value : `${submitted.project_id}:${submitted.account_id}` },
    saved: () => '',
  }, { key: 'oilcard-invoices', label: '油卡发票', pending: preparing || Boolean(dialog) || receiveOpen || Boolean(pdfOpen) });
  async function reload(reconcile = true) {
    await client.invalidateQueries({ refetchType: 'none' });
    await client.cancelQueries({ queryKey: ['oilcard-invoices'], exact: true });
    const data = await client.fetchQuery({ queryKey: ['oilcard-invoices'], staleTime: 0, queryFn: ({ signal }) => getOilInvoices(signal) });
    current.current = data;
    const pendingUpload = upload.current;
    if (pendingUpload) {
      const { digest, index, message } = pendingUpload;
      const received = await readOilReceipt(digest);
      const invoice = data.invoices.find(row => row.originals.some(o => o.sha256 === digest));
      const original = invoice?.originals.find(o => o.sha256 === digest);
      if (received.deleted ? Boolean(original) : received.received !== Boolean(original)) throw new ApiError('收票回执与台账尚未一致，请重读核对。');
      reportUpload(index, received.received ? message || original?.resolution || received.message || '原件已接收。' : '本次原件尚未登记，可再次收票。', invoice);
    }
    if (reconcile) await client.fetchQuery({ queryKey: ['oilcard-reconciliation'], staleTime: 0, queryFn: ({ signal }) => getOilReconciliation(signal) });
    if (me) { const queryKey = ['history', `${me.id}:${me.account}`]; await client.cancelQueries({ queryKey, exact: true }); await client.fetchQuery({ queryKey, staleTime: 0, queryFn: async ({ signal }) => readHistory(await requestJson('/api/history/status', { signal })) }); }
    return data;
  }
  async function reloadAttribution() {
    const data = await reload();
    await client.fetchQuery({ queryKey: ['oilcard-archives'], staleTime: 0, queryFn: ({ signal }) => getOilArchives(signal) });
    return data;
  }
  const { drafts, busy, uncertain, verified, error } = saves;
  useEffect(() => { onWriteLock(busy || uncertain || preparing || batchLocked); }, [busy, uncertain, preparing, batchLocked, onWriteLock]);
  useEffect(() => { onUncertain(uncertain || batchUncertain); }, [uncertain, batchUncertain, onUncertain]);
  const receiveDisabled = blocked || !active || !me || locked || uncertain || preparing || !query.data || query.isError;
  const disabled = receiveDisabled || batchLocked;
  const structuralDisabled = disabled || busy || Object.keys(drafts).length > 0 || manualPhase !== 'idle';
  const row = query.data?.invoices.find(item => item.id === selected && scope.invoice(item));
  const original = row?.originals.find(o => o.id === originalId) ?? row?.originals[0];
  const projectNames = useMemo(() => new Map(projects.map(project => [project.id, projectLabel(project)])), [projects]);
  const projectOptions = useMemo(() => projects.filter(project => project.project_type !== 'shell')
    .map(project => ({ value: project.id, label: projectLabel(project) })), [projects]);
  const { accountNames, accountOptions, accountOptionById } = useMemo(() => {
    const accountNames = new Map<number, string>(), accountOptions = new Map<number, AttributionOption[]>(), accountOptionById = new Map<number, AccountOption>();
    for (const account of archives.accounts) {
      const option = { value: account.id, projectId: account.project_id, label: account.name + (account.status === 'archived' ? '（归档）' : '') };
      accountNames.set(account.id, account.name);
      accountOptionById.set(account.id, option);
      const group = accountOptions.get(account.project_id);
      if (group) group.push(option); else accountOptions.set(account.project_id, [option]);
    }
    return { accountNames, accountOptions, accountOptionById };
  }, [archives.accounts]);
  const rows = useMemo<Row[]>(() => (query.data?.invoices ?? []).map(row => ({ ...row,
    project: [...new Set(row.allocations.map(a => projectNames.get(a.project_id) ?? `项目 #${a.project_id}`))].join('、') || '待确认',
    account: row.allocations.map(a => accountNames.get(a.account_id) || `账户 #${a.account_id}`).join('、') || '待确认',
  })), [query.data, accountNames, projectNames]);
  const scopedRows = useMemo(() => rows.filter(scope.invoice), [rows, scope]);
  const draftRef = useRef(drafts); draftRef.current = drafts;
  const filterOptions = useMemo<Record<string, ValueFilterOptions<Row>>>(() => Object.fromEntries(['invoice_date', 'invoice_no', 'project', 'account', 'amount', 'remark'].map(field => [field, {
    kind: field === 'invoice_date' ? 'date' : field === 'amount' ? 'number' : 'text',
    value: (row: Row) => field === 'invoice_date' ? dateLabel(row) : field === 'invoice_no' ? numberLabel(row) : row[field as keyof Row] as string | null,
    keepVisible: (row: Row) => Boolean(draftRef.current[`remark:${row.id}`] || draftRef.current[`allocation:${row.id}`]),
    ...(field === 'amount' ? { format: (value: string | number) => money(String(value)) } : {}),
  } as ValueFilterOptions<Row>])), []);
  const total = useMemo(() => decimal(scopedRows.filter(row => row.status === 'registered' && Object.entries(filters).every(([field, model]) => {
    const options = filterOptions[field]; return !options || valueFilterPasses(model, options.value(row), options.kind);
  })).reduce((sum, row) => row.allocations.reduce((subtotal, allocation) => scope.record(allocation) ? subtotal + cents(allocation.amount) : subtotal, sum), 0n)), [scopedRows, filters, filterOptions, scope]);
  const completeWidths = useMemo(() => ({
    date: completeColumnWidth(rows.map(dateLabel), '开票日期', scale, 22),
    number: completeColumnWidth(rows.map(numberLabel), '发票号', scale, 16),
    amount: completeColumnWidth([money(query.data?.total_amount ?? '0.00'), ...rows.map(row => row.amount === null ? '' : money(row.amount))], '价税合计', scale, 12),
    actions: completeColumnWidth(['查看原件 修改 删除'], '操作', scale, 58),
  }), [rows, query.data?.total_amount, scale]);
  const columns = useMemo<ColDef<Row>[]>(() => ([
    { colId: 'select-original', headerName: '选中原件', pinned: 'left', lockPosition: 'left', ...fixedWidth(42, scale), resizable: false,
      headerComponent: InvoiceSelectAll, cellRenderer: InvoiceSelection },
    { field: 'invoice_date', headerName: '开票日期', sortable: true, initialSort: 'asc',
      comparator: (_, __, a, b) => (a.data?.invoice_date ?? '').localeCompare(b.data?.invoice_date ?? ''),
      ...completeWidths.date, valueGetter: layoutCallback(p => p.data ? dateLabel(p.data) : null),
      valueFormatter: p => p.node?.rowPinned ? p.value || '合计' : p.value || (p.data?.manual_request_id ? '' : '待核') },
    { field: 'invoice_no', headerName: '发票号', ...completeWidths.number,
      valueGetter: layoutCallback(p => p.data), valueFormatter: p => p.value ? numberLabel(p.value) || '' : '',
      equals: (a: Row | undefined, b: Row | undefined) => a?.invoice_no === b?.invoice_no && a?.status === b?.status && a?.kind === b?.kind && a?.manual_request_id === b?.manual_request_id,
      cellRenderer: ({ data, node }: ICellRendererParams<Row>) => !data || node.rowPinned ? '' : <span>{numberLabel(data) || '票号待核'}{(data.status === 'pending' || data.status === 'voided' || data.kind === 'credit') && <small className="muted">（{data.status === 'pending' ? '待确认' : data.status === 'voided' ? '作废' : '红冲'}）</small>}</span> },
    { field: 'project', headerName: '项目', ...contentWidth(112, 300, scale, 1), valueGetter: layoutCallback(p => p.data),
      valueFormatter: p => p.value?.project || '', equals: (a, b) => sameAttributionValue(a, b, 'project'), cellRenderer: AttributionCell },
    { field: 'account', headerName: '用卡账户', ...contentWidth(112, 260, scale, 1), valueGetter: layoutCallback(p => p.data),
      valueFormatter: p => p.value?.account || '', equals: (a, b) => sameAttributionValue(a, b, 'account'), cellRenderer: AttributionCell },
    { field: 'amount', headerName: '价税合计', cellClass: 'money', ...completeWidths.amount, valueFormatter: p => p.value === null || p.value === undefined ? '待核' : money(p.value) },
    { field: 'remark', headerName: '备注', ...contentWidth(92, 360, scale, 1), valueGetter: layoutCallback(p => p.data),
      valueFormatter: p => p.value?.remark || '', equals: (a: Row | undefined, b: Row | undefined) => a?.remark === b?.remark && a?.invoice_no === b?.invoice_no, cellRenderer: RemarkCell },
    { colId: 'actions', headerName: '操作', pinned: 'right', ...completeWidths.actions, cellRenderer: InvoiceActions },
  ] satisfies ColDef<Row>[]).map(column => 'field' in column ? valueFilterColumn<Row>(column, filterOptions[column.field]!) : column), [scale, completeWidths, filterOptions]);
  const measurement = useMemo(() => {
    const archived = new Set(archives.accounts.filter(account => account.status === 'archived').map(account => account.id));
    return { fixedHeight: ['select-original', 'remark', 'project', 'account'], signature: (row: Row, column: string, pinned: boolean) => {
      if (pinned) return 'total';
      switch (column) {
        case 'invoice_no': return JSON.stringify([numberLabel(row), row.status, row.kind]);
        case 'remark': return row.remark;
        case 'actions': return JSON.stringify([row.originals.length > 0, row.status === 'voided']);
        case 'project':
        case 'account': {
          if (row.allocations.length > 1) return JSON.stringify(['text', row[column]]);
          const account = row.allocations[0]?.account_id;
          return JSON.stringify(['select', row[column], Boolean(canAssignInvoice(row)), column === 'account' && account && archived.has(account)]);
        }
        default: return JSON.stringify(row);
      }
    } };
  }, [archives.accounts]);
  const totals = useMemo<Row[]>(() => query.data ? [{ id: -1, invoice_no: null, invoice_date: null, amount: total, card_no: null, status: 'registered', deleted: false, kind: 'normal', related_invoice_id: null, void_date: null, change_note: '', reason: '', remark: '', version: '', manual_request_id: null, manual_date_text: scope.kind === 'all' ? '合计' : '归属合计', manual_cutoff_ym: null, allocations: [], originals: [], project: '', account: '', total: true }] : [], [query.data, scope.kind, total]);
  function readExportSelection(api: GridApi<Row>) {
    const ids = new Set<number>();
    let exportable = 0;
    api.forEachNodeAfterFilter(node => {
      if (!node.data?.originals.length) return;
      exportable++;
      if (node.isSelected()) ids.add(node.data.id);
    });
    setExportSelection({ exportIds: ids, exportable });
  }
  function filterChanged(event: FilterChangedEvent<Row>) {
    setFilters(event.api.getFilterModel() as Record<string, ValueFilterModel>);
    readExportSelection(event.api);
    if (!selected) return;
    let visible = false;
    event.api.forEachNodeAfterFilter(node => { if (node.data?.id === selected) visible = true; });
    if (!visible) { setSelected(0); setOriginalId(0); }
  }
  function change(row: Row, field: 'remark' | 'project_id' | 'account_id', value: string) {
    if (disabled) return;
    const actual = current.current?.invoices.find(r => r.id === row.id) ?? row, kind = field === 'remark' ? 'remark' : 'allocation', key = `${kind}:${row.id}`;
    const original = kind === 'remark' ? actual.remark : pairKey(actual);
    saves.update((ds, writing) => {
      const next = { ...ds }, existing = ds[key], saved = actual.allocations[0];
      const draft: Draft = existing ? { ...existing, error: '' } : { id: row.id, field: kind, original, value: actual.remark, project_id: saved?.project_id ?? 0, account_id: saved?.account_id ?? 0, error: '' };
      if (field === 'remark') draft.value = value;
      else if (field === 'project_id') { draft.project_id = Number(value); const candidates = archives.accounts.filter(a => a.project_id === draft.project_id); draft.account_id = candidates.length === 1 ? candidates[0]!.id : 0; }
      else draft.account_id = Number(value);
      if ((kind === 'remark' ? draft.value : `${draft.project_id}:${draft.account_id}`) === original && !writing) delete next[key]; else next[key] = draft;
      draftRef.current = next; return next;
    });
    const draft = draftRef.current[key];
    if (kind === 'allocation' && draft?.project_id && draft.account_id) saves.save(key);
  }
  function reportUpload(index: number, message: string, invoice?: OilInvoice) {
    setUploads(items => items.map((item, position) => position === index ? {
      ...item, message, invoiceId: invoice?.id ?? null, pending: invoice?.status === 'pending',
    } : item));
  }

  async function receive(items: OilPdfUpload[]) {
    if (structuralDisabled || receiveOpen || dialog) return;
    setResult('');
    saves.clearFeedback();
    setUploads(items);
    setPreparing(true);
    try {
      for (const [index, { file, message }] of items.entries()) {
        if (message) continue;
        if (file.size > 20 * 1024 * 1024) {
          reportUpload(index, '原件超过20 MiB。');
          continue;
        }
        let digest: string;
        try {
          const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
          digest = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
        } catch {
          reportUpload(index, '原件读取失败，请重新选择PDF。');
          continue;
        }
        if (!alive.current) return;
        upload.current = { index, digest };
        let rejection = '原件接收失败，请重试。';
        const outcome = await saves.run(async signal => {
          const receipt = await receiveOilInvoice(file, digest, signal).catch((failure: unknown) => {
            if (failure instanceof Error) rejection = failure.message;
            throw failure;
          });
          upload.current = { index, digest, message: receipt.message };
          setSelected(receipt.item.deleted ? 0 : receipt.item.id);
          setOriginalId(receipt.item.deleted ? 0 : receipt.original.id);
        }, () => '', `${file.name}：`);
        if (outcome === 'uncertain') {
          reportUpload(index, '收票结果待核实。');
          break;
        }
        upload.current = null;
        if (outcome === 'blocked') break;
        if (outcome === 'rejected') {
          reportUpload(index, rejection);
          saves.clearFeedback();
        }
      }
    } finally {
      if (alive.current) setPreparing(false);
    }
  }
  async function confirmReceipt(invoice: OilInvoice, account: OilAccount) {
    if (structuralDisabled) return;
    await saves.run(signal => confirmOilInvoiceAttribution(invoice, account, signal), () => '', '发票归属：');
  }
  function exportOriginals() {
    if (exportIds.size > 100) { setDownloadError('一次最多导出 100 张发票的原件，请减少勾选。'); return; }
    const params = new URLSearchParams([...exportIds].map(id => ['invoice_ids', String(id)]));
    void download('/api/m13/invoices/originals/export?' + params);
  }
  async function download(path: string) {
    if (disabled || busy || downloading) return;
    const controller = new AbortController(); downloadRequest.current = controller; setDownloading(true); setDownloadError('');
    try {
      const file = await requestFile(path, controller.signal);
      if (controller.signal.aborted || !alive.current) return;
      saveBlob(file.blob, file.filename);
    } catch (failure) { if (!controller.signal.aborted && alive.current) setDownloadError(failure instanceof Error ? failure.message : '文件下载失败，请重试。'); }
    finally { if (alive.current) setDownloading(false); }
  }
  function open(mode: InvoiceAction, sourceId: number | null = null, target = row) {
    if (!target || structuralDisabled) return;
    saves.clearFeedback(); setResult('');
    const form = mode === 'edit' ? manual.open(target) : undefined;
    setDialog(form ? { mode: 'manual', form } : { mode, row: target, sourceId });
  }
  function openManual() {
    if (structuralDisabled) return;
    const form = manual.open();
    if (!form) return;
    saves.clearFeedback(); setResult(''); setDialog({ mode: 'manual', form });
  }
  function closeManual(form: OilManualRegistrationForm) {
    form.dismiss();
    setDialog(current => current?.mode === 'manual' && current.form === form ? null : current);
  }
  function confirmRead() {
    if (!verified || blocked || busy || !active || !me) return;
    saves.confirm();
    upload.current = null;
    manual.confirmRead();
    saves.update(ds => Object.fromEntries(Object.entries(ds).flatMap(([key, draft]) => {
      const actual = current.current?.invoices.find(r => r.id === draft.id);
      const original = actual ? draft.field === 'remark' ? actual.remark : pairKey(actual) : draft.original;
      return original === (draft.field === 'remark' ? draft.value : `${draft.project_id}:${draft.account_id}`) ? [] : [[key, { ...draft, original, error: '' }]];
    })));
  }
  function actOnInvoice(key: string) {
    if (!original || !row) return;
    if (key === 'view') setPreview({ invoice: row, originalId: original.id });
    if (key === 'download') void download('/api/m13/invoices/originals/' + original.id + '?download=true');
  }
  const pending = scopedRows.filter(row => row.status === 'pending').length, conflicts = scopedRows.reduce((n, r) => n + r.originals.filter(o => o.outcome === 'conflict' && !o.resolution).length, 0);
  const readState = readPhase(query);
  const placeheld = readState === 'idle' || readState === 'reading' || readState === 'error';
  return <section className="oilcard-ledger-pane" aria-label="发票台账">
    <div className="oilcard-ledger-chrome">
    {actions && visible && createPortal(<>
      <Button htmlType="button" disabled={disabled || busy || !exportIds.size} loading={downloading} onClick={exportOriginals}>
        下载选中原件{exportIds.size ? '（' + exportIds.size + '）' : ''}
      </Button>
      <Button htmlType="button" disabled={structuralDisabled} onClick={openManual}>手动增行</Button>
      {pendingCount > 0 && <Button htmlType="button" disabled={structuralDisabled} onClick={() => { saves.clearFeedback(); setPdfOpen('pending'); }}>核对归属（{pendingCount}）</Button>}
      <Dropdown trigger={['click']} menu={{ items: [{ key: 'links', label: '交付链接收票' }, { key: 'pdf', label: '上传PDF' }], onClick: ({ key }) => {
        if (structuralDisabled) return;
        if (key === 'pdf') { setUploads([]); saves.clearFeedback(); setPdfOpen('pdf'); }
        else setReceiveOpen(true);
      } }}><Button htmlType="button" type="primary" disabled={structuralDisabled} loading={busy || preparing}>收票</Button></Dropdown>
      </>, actions)}
    <ReadStatusLane phase={readState} announce="正在读取发票台账…">
      {query.isError && <p className="notice" role="alert"><span className="read-failure-text">{query.data && '更新未成功，保留上次结果。'}{query.error.message}</span><Button htmlType="button" disabled={blocked || busy} onClick={() => void saves.reread()}>重读核对</Button></p>}
    </ReadStatusLane>
    {(pending > 0 || conflicts > 0) && <p className="oilcard-pending-hint">{pending > 0 && `${pending}张待确认，尚未计入开票合计。`}{conflicts > 0 && `${conflicts}份同票号冲突原件待核，原已确认金额保持。`}</p>}
    {error && !pdfOpen && <p className="notice" role="alert">{error}<Button htmlType="button" disabled={blocked || busy} onClick={() => void saves.reread()}>重读核对</Button></p>}
    {result && <p className="oilcard-pending-hint" role="status">{result}</p>}
    {downloadError && <p className="notice" role="alert">{downloadError}</p>}
    {!pdfOpen && (uncertain || verified && Object.keys(drafts).length > 0) && <p className="notice" role="alert">{uncertain ? '请先重读核对刚才的发票保存结果。' : '已读取当前发票，请核对保留输入。'}<Button htmlType="button" disabled={!verified || blocked || busy} onClick={confirmRead}>已核对，保留输入继续</Button></p>}
    {Object.entries(drafts).filter(([, d]) => d.error).map(([key, d]) => <p className="oilcard-draft-error" key={key}>发票 #{d.id}：{d.error}<Button htmlType="button" size="small" className="wb-btn-compact" disabled={disabled || busy} onClick={() => saves.save(key, true)}>重试保存</Button><Button htmlType="button" size="small" className="wb-btn-compact" disabled={blocked || busy || uncertain} onMouseDown={e => e.preventDefault()} onClick={() => saves.update(ds => { const next = { ...ds }; delete next[key]; return next; })}>放弃本次输入</Button></p>)}
    {row && <div className="oilcard-invoice-detail">{row.reason && <p className="notice">{row.reason}</p>}{row.kind === 'credit' && <p>红冲关联原票：{query.data?.invoices.find(r => r.id === row.related_invoice_id)?.invoice_no || `#${row.related_invoice_id}`}</p>}{row.change_note && <p>{row.void_date ? `作废日期 ${row.void_date}，` : ''}{row.change_note}</p>}{row.originals.length > 1 && <label>原件<Select aria-label="选择发票原件" value={original?.id ?? null} options={row.originals.map((o, i) => ({ value: o.id, label: `${i === 0 ? '主原件' : o.outcome === 'conflict' ? o.resolution ? '已核冲突原件' : '冲突原件待核' : '补档原件'} #${o.id}` }))} onChange={value => setOriginalId(value)} /></label>}{original?.outcome === 'conflict' && <><p className={original.resolution ? '' : 'notice'}>{original.resolution || original.reason}</p>{!original.resolution && <div className="oilcard-toolbar"><Button disabled={structuralDisabled} onClick={() => open('resolve', original.id)}>确认保留原票</Button><Button disabled={structuralDisabled || row.status === 'voided'} onClick={() => open('edit', original.id)}>采用此原件更正</Button></div>}</>}</div>}
    {row?.manual_cutoff_ym && <p className="oilcard-pending-hint">历史截至月 {row.manual_cutoff_ym}</p>}
    {manualPhase === 'retry' && !uncertain && <p className="notice" role="alert">本次手工登记尚未读到，可按原请求重试。<Button disabled={disabled || busy} onClick={() => void manual.retry(saves.run)}>重试原登记</Button></p>}
    </div>
    <FirstReadRegion className="oilcard-grid-slot" phase={query.data ? 'content' : readState === 'error' ? 'error' : 'pending'} placeholder={<div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={10} quiet={readState === 'error'} /></div>}>
    {query.data ? <InvoiceCells.Provider value={{ drafts, disabled: disabled || !visible, structuralDisabled, accountOptions, accountOptionById, projectOptions, exportIds, exportable, change, save: key => saves.save(key), act: (mode, target) => open(mode, null, target), preview: (invoice, id) => setPreview({ invoice, originalId: id }) }}><div className="oilcard-grid-frame" onContextMenuCapture={e => { if (e.target instanceof Element && e.target.closest('input,.ant-select')) e.stopPropagation(); }}><Dropdown trigger={['contextMenu']} menu={{ items: [{ key: 'view', label: '查看原件', disabled: !original }, { key: 'download', label: '下载原件', disabled: disabled || busy || downloading || !original }], onClick: ({ key }) => actOnInvoice(key) }}><div className="oilcard-grid-frame"><BusinessGrid table="oilcard-invoices" measurement={measurement} label="油卡发票台账" rows={scopedRows} columns={columns} totals={totals} rowId={row => String(row.id)} scale={scale} domLayout="normal" initialScroll="bottom" grid={{
      enableFilterHandlers: true, popupParent: document.body, onFilterChanged: filterChanged,
      rowSelection: { mode: 'multiRow', enableClickSelection: false, selectAll: 'filtered', checkboxes: false, headerCheckbox: false,
        isRowSelectable: node => Boolean(node.data?.originals.length) },
      onSelectionChanged: event => readExportSelection(event.api),
      onRowDataUpdated: event => readExportSelection(event.api),
      onRowClicked: e => { if (e.data && !e.node.rowPinned && e.data.id !== selected) { setSelected(e.data.id); setOriginalId(0); } },
      onCellContextMenu: e => { if (e.data && !e.node.rowPinned && e.data.id !== selected) { setSelected(e.data.id); setOriginalId(0); } },
      rowClassRules: { 'oilcard-selected': p => p.data?.id === selected },
    }} /></div></Dropdown></div></InvoiceCells.Provider> : placeheld && <div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={10} quiet={readState === 'error'} /></div>}
    </FirstReadRegion>
    <DialogPresence>{preview && <OilOriginalPreview key={preview.originalId} invoice={preview.invoice} originalId={preview.originalId}
      close={() => setPreview(null)} saving={downloading}
      onOriginalChange={id => setPreview({ ...preview, originalId: id })}
      save={() => void download('/api/m13/invoices/originals/' + preview.originalId + '?download=true')} />}</DialogPresence>
    <DialogPresence>{dialog?.mode === 'manual' ? <OilInvoiceDialog key={dialog.form.key} mode="manual" row={dialog.form.row} archives={archives} projects={projects} disabled={disabled} busy={busy} error={error} close={() => closeManual(dialog.form)} submit={async fields => {
      if (await dialog.form.submit(fields, saves.run)) closeManual(dialog.form);
    }} /> : dialog && <OilInvoiceDialog row={dialog.row} mode={dialog.mode} source={dialog.sourceId ? dialog.row.originals.find(o => o.id === dialog.sourceId) ?? null : null} archives={archives} projects={projects} disabled={disabled} busy={busy} error={error} close={() => setDialog(null)} submit={async fields => {
      const action = dialog.mode === 'resolve' ? `originals/${dialog.sourceId!}/resolve` as const : dialog.mode === 'edit' ? dialog.row.kind === 'credit' ? 'credit' : 'correct' : 'delete';
      const outcome = await saves.run(async signal => { await changeOilInvoice(dialog.row, action, fields, signal); }, () => '', `发票 ${dialog.row.invoice_no || dialog.row.id}：`);
      if (outcome === 'saved' || outcome === 'uncertain') setDialog(null);
    }} />}</DialogPresence>
    <DialogPresence>{pdfOpen && <OilPdfReceiveDialog mode={pdfOpen} archives={archives} projects={projects} invoices={query.data?.invoices ?? []}
      uploads={uploads} preparing={preparing} busy={busy} disabled={blocked || !active || !me || locked} error={error}
      uncertain={uncertain} verified={verified} close={() => setPdfOpen(null)}
      receive={files => void receive(files.map(file => ({ file, message: '', invoiceId: null, pending: false })))}
      resume={() => void receive(uploads)} reread={() => void saves.reread()} acceptRead={confirmRead}
      confirm={(invoice, account) => void confirmReceipt(invoice, account)}
      inspect={invoice => { setPdfOpen(null); open('edit', null, invoice); }} />}</DialogPresence>
    <DialogPresence>{receiveOpen && <OilReceiveDialog active={active} disabled={receiveDisabled || busy} scale={scale}
      archives={archives} projects={projects} invoices={query.data?.invoices ?? []}
      close={() => setReceiveOpen(false)} onUpdated={reloadAttribution} onLock={setBatchLocked} onUncertain={setBatchUncertain} onOpenInvoice={item => {
      void reload().then(() => {
        const actual = current.current?.invoices.find(row => row.id === item.invoice_id);
        if (!actual) throw new ApiError('发票尚未读到，请重新读取核对。');
        setSelected(actual.id); setOriginalId(item.original_id ?? 0);
        if (actual.status === 'pending') setDialog({ mode: 'edit', row: actual, sourceId: null });
      }).catch(failure => setDownloadError(failure instanceof Error ? failure.message : '发票读取失败，请重试。'));
    }} />}</DialogPresence>
  </section>;
}
