import { DialogPresence } from './workspace-motion';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import { createContext, memo, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import { ApiError, cents, decimal, money, projectLabel, requestJson } from './api';
import type { Identity, Project } from './api';
import { createDomCellRenderer, syncNativeButton } from './grid-cell-dom';
import { BusinessGrid } from './business-grid';
import { cacheFontMeasurement, contentWidth, fullTextWidth } from './grid';
import { valueFilterColumn } from './grid-value-filter';
import type { ValueFilterOptions } from './grid-value-filter';
import { valueFilterPasses } from './grid-value-filter-model';
import type { ValueFilterModel } from './grid-value-filter-model';
import { readHistory } from './history';
import { randomUUID } from './random-id';
import { OilDateText as DateText } from './oilcard-date';
import { OilTransferDialog } from './oilcard-transfer';
import { OilDeleteDialog } from './oilcard-delete-dialog';
import { OilOpeningHistory } from './oilcard-openings';
import { OilInvoiceSheet } from './oilcard-invoices';
import { FirstReadRegion, ReadPlaceholder, ReadStatusLane, readPhase } from './read-region';
import { useCellSaveQueue } from './use-cell-save';
import type { OilArchives } from './oilcard-api';
import { deleteOilEntry, getOilLedger, getOilReconciliation, isOilTransfer, oilEntryKindLabels, saveOilEntry, transferOilEntries } from './oilcard-ledger-api';
import type { EntryFields, OilEntry, OilLedger } from './oilcard-ledger-api';
import { editOilEntry, entryFields as fieldsOf, rebaseOilEntryDraft, sameEntryFields as sameFields } from './oilcard-ledger-edits';
import type { OilEntryDraft as Draft } from './oilcard-ledger-edits';

type Field = keyof EntryFields;
type TableRow = OilEntry & { total?: boolean };
const labels: Record<Field, string> = { date_text: '日期', kind: '类型', project_id: '项目', account_id: '用卡账户', amount: '金额', remark: '备注' };
interface EntryOption { value: string; label: string }
interface EntryOptions {
  projects: EntryOption[];
  projectsById: ReadonlyMap<number, EntryOption>;
  accounts: ReadonlyMap<number, EntryOption[]>;
  accountsById: ReadonlyMap<number, { name: string; label: string; project: number }>;
}
const emptyAccountOptions = [{ value: '', label: '请选择账户' }];
interface Cells { drafts: Record<string, Draft>; entries: ReadonlyMap<string, OilEntry>; options: EntryOptions; disabled: boolean; editorDisabled: boolean; busy: boolean; structuralDisabled: boolean; remove: (row: OilEntry) => void; change: (key: string, field: Field, value: string) => void; save: (key: string) => void }
const LedgerCells = createContext<Cells | null>(null);

function EntryCell({ data: row, colDef, node }: ICellRendererParams<TableRow>) {
  const state = useContext(LedgerCells)!;
  if (!row) return null;
  const field = colDef?.field as Field;
  if (node.rowPinned) return field === 'date_text' ? '合计' : field === 'amount' ? money(row.amount) : '';
  const draft = state.drafts[row.request_id], current = draft ?? state.entries.get(row.request_id);
  if (!current) return null;
  return <EntryEditor current={current} field={field} draft={draft} disabled={state.editorDisabled || !current.id && state.busy}
    choices={state.options} change={state.change} save={state.save} />;
}

const EntryEditor = memo(function EntryEditor({ current, field, draft, disabled, choices, change: changeField, save: saveRow }:
  Pick<Cells, 'change' | 'save'> & { choices: EntryOptions; current: OilEntry; field: Field; draft: Draft | undefined; disabled: boolean }) {
  const [focused, setFocused] = useState(false);
  const label = `${labels[field]}：${current.id ? `充值记录 #${current.id}` : '新增充值'}`;
  const change = (value: string) => changeField(current.request_id, field, value);
  const save = () => saveRow(current.request_id);
  if (field === 'date_text') return <DateText label={label} value={current.date_text} disabled={disabled} change={(value, commit) => { change(value); if (commit) save(); }} save={save} />;
  let options: { value: string; label: string }[] | undefined;
  if (field === 'kind') {
    if (isOilTransfer(current)) return <Select aria-label={label} value={current.kind} disabled options={[{ value: current.kind, label: oilEntryKindLabels[current.kind] }]} />;
    if (current.kind === 'refund') return <span title={`关联原充值 #${current.related_entry_id}`}>退款</span>;
    options = [{ value: 'recharge', label: '充值' }, { value: 'adjustment', label: '调整' }];
  }
  if (field === 'project_id') {
    if (current.kind === 'refund') return choices.projectsById.get(current.project_id)?.label || String(current.project_id);
    options = choices.projects;
  }
  if (field === 'account_id') {
    const original = choices.accountsById.get(current.account_id);
    const historical = original && original.project !== current.project_id;
    if (current.kind === 'refund') return historical ? original.name + '（历史关联）' : original?.label || String(current.account_id);
    const group = choices.accounts.get(current.project_id) ?? emptyAccountOptions;
    options = historical ? [...group, { value: String(current.account_id), label: original.name + '（历史关联）' }] : group;
  }
  if (options) return <Select aria-label={label} value={String(current[field] || '')} disabled={disabled} options={options} status={draft?.error ? 'error' : ''} showSearch={{ optionFilterProp: 'label' }} onChange={change} />;
  return <Input aria-label={label} className={field === 'amount' ? 'oilcard-amount record-value' : 'record-value'}
    value={field === 'amount' && !draft && !focused ? money(current.amount) : String(current[field])} disabled={disabled} status={draft?.error ? 'error' : ''}
    onFocus={() => setFocused(true)} onChange={e => change(e.target.value)} onBlur={() => { setFocused(false); save(); }} onKeyDown={e => { if (!e.nativeEvent.isComposing && e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); } }} />;
});

type EntryActionsState = Pick<Cells, 'disabled' | 'busy' | 'structuralDisabled' | 'remove'>;
function syncEntryActions(gui: HTMLDivElement, { data: row, node, context }: ICellRendererParams<TableRow, unknown, { current: EntryActionsState }>) {
  if (!row || node.rowPinned) { gui.replaceChildren(); return; }
  let button = gui.querySelector('button');
  if (!button) {
    button = gui.appendChild(document.createElement('button'));
    button.onmousedown = event => event.preventDefault();
  }
  const state = context.current;
  syncNativeButton(button, { text: '删除', small: true, danger: true, disabled: row.id ? state.structuralDisabled : state.disabled || state.busy,
    onClick: () => context.current.remove(row) });
}
const EntryActions = createDomCellRenderer({ render: syncEntryActions, update: syncEntryActions });

export function OilLedgerSheet({ me, archives, projects, active, blocked, scale, archiveLocked, onWriteLock, onUncertain }: {
  me: Identity | null; archives: OilArchives; projects: Project[]; active: boolean; blocked: boolean; scale: number; archiveLocked: boolean;
  onWriteLock: (locked: boolean) => void;
  onUncertain: (uncertain: boolean) => void;
}) {
  const client = useQueryClient();
  const [transferOpen, setTransferOpen] = useState(false);
  const [deletion, setDeletion] = useState<{ row: OilEntry; entries: OilEntry[] } | null>(null);
  const newDraft = useRef<string | null>(null);
  const [invoiceLocked, setInvoiceLocked] = useState(false), [invoiceUncertain, setInvoiceUncertain] = useState(false);
  const [filters, setFilters] = useState<Record<string, ValueFilterModel>>({});
  const query = useQuery({ queryKey: ['oilcard-ledger'], enabled: active && !blocked, queryFn: ({ signal }) => getOilLedger(signal) });
  const entries = query.data?.entries;
  const byRequest = useMemo(() => new Map(entries?.map(row => [row.request_id, row])), [entries]);
  const savedRows = useRef(byRequest); savedRows.current = byRequest;
  const projectById = useMemo(() => new Map(projects.map(project => [project.id, project])), [projects]);
  const accountById = useMemo(() => new Map(archives.accounts.map(account => [account.id, account])), [archives.accounts]);
  const options = useMemo<EntryOptions>(() => {
    const projectsById = new Map<number, EntryOption>();
    for (const project of projects) if (project.project_type !== 'shell') {
      projectsById.set(project.id, { value: String(project.id), label: projectLabel(project) + (project.status === 'archived' ? '（项目归档）' : '') });
    }
    const accounts = new Map<number, EntryOption[]>(), accountsById = new Map<number, { name: string; label: string; project: number }>();
    for (const account of archives.accounts) {
      const label = account.name + (account.status === 'archived' ? '（归档）' : '');
      const group = accounts.get(account.project_id) ?? [...emptyAccountOptions];
      group.push({ value: String(account.id), label });
      accounts.set(account.project_id, group);
      accountsById.set(account.id, { name: account.name, label, project: account.project_id });
    }
    return { projects: [{ value: '', label: '请选择项目' }, ...projectsById.values()], projectsById, accounts, accountsById };
  }, [archives.accounts, projects]);
  const current = useRef(query.data); current.current = query.data;
  const draftRef = useRef<Record<string, Draft>>({});
  const ownPairWrite = useRef<{ key: string; transferId: string; beforeVersion: string; savedVersion: string } | null>(null);
  const saves = useCellSaveQueue<Draft, OilLedger>({
    enabled: active && !blocked && Boolean(me), canWrite: Boolean(query.data && !query.isError && !archiveLocked), read: reload,
    write: async (draft, signal) => {
      const existing = current.current?.entries.find(row => row.request_id === draft.request_id);
      if (draft.original && (!existing || existing.version !== draft.original.version)) throw new ApiError('这条充值记录已变化，请重读核对后处理保留输入。', 409);
      const saved = await saveOilEntry(fieldsOf(draft), existing ? { id: existing.id, version: draft.original?.version ?? existing.version } : { request_id: draft.request_id }, signal);
      if (saved.transfer_id && existing) ownPairWrite.current = { key: saved.request_id, transferId: saved.transfer_id, beforeVersion: existing.version, savedVersion: saved.version };
    },
    acknowledge: (present, submitted) => {
      if (sameFields(present, submitted)) return undefined;
      const saved = current.current?.entries.find(row => row.request_id === submitted.request_id);
      return saved ? rebaseOilEntryDraft(present, saved) : present;
    },
    saved: () => '', validate: draft => !draft.project_id || !draft.account_id ? '请配套选择项目和用卡账户。' : !draft.amount.trim() ? '请填写金额。' : '',
  }, { key: 'oilcard-ledger', label: '油卡充值' });
  async function reload() {
    await client.invalidateQueries({ refetchType: 'none' });
    await client.cancelQueries({ queryKey: ['oilcard-ledger'], exact: true });
    const result = await client.fetchQuery({ queryKey: ['oilcard-ledger'], staleTime: 0, queryFn: ({ signal }) => getOilLedger(signal) });
    current.current = result;
    await client.fetchQuery({ queryKey: ['oilcard-reconciliation'], staleTime: 0, queryFn: ({ signal }) => getOilReconciliation(signal) });
    if (me) await client.fetchQuery({ queryKey: ['history', `${me.id}:${me.account}`], staleTime: 0, queryFn: async ({ signal }) => readHistory(await requestJson('/api/history/status', { signal })) });
    const written = ownPairWrite.current; ownPairWrite.current = null;
    if (written) {
      const pair = result.entries.filter(row => row.transfer_id === written.transferId);
      if (pair.length !== 2 || pair.some(row => row.version !== written.savedVersion)) throw new ApiError('转账已保存，但记录随后发生变化，请重读核对保留输入。', 409);
      if (pair.length === 2 && pair.every(row => row.version === written.savedVersion)) saves.update(ds => Object.fromEntries(Object.entries(ds).map(([key, draft]) => {
        const saved = pair.find(row => row.request_id === key);
        return [key, saved && key !== written.key && draft.original?.version === written.beforeVersion ? rebaseOilEntryDraft(draft, saved) : draft];
      })));
    }
    return result;
  }
  const { drafts, busy, uncertain, verified, error, save: queueSave, update: updateDrafts } = saves;
  draftRef.current = drafts;
  useEffect(() => { onWriteLock(busy || uncertain || invoiceLocked); }, [busy, uncertain, invoiceLocked, onWriteLock]);
  useEffect(() => { onUncertain(uncertain || invoiceUncertain); }, [uncertain, invoiceUncertain, onUncertain]);
  const editorDisabled = blocked || !me || uncertain || invoiceLocked || !query.data || query.isError || archiveLocked;
  const disabled = !active || editorDisabled;
  const editingAllowed = useRef(false); editingAllowed.current = !disabled;
  const structuralDisabled = disabled || busy || Object.keys(drafts).length > 0;
  const filterOptions = useMemo<Record<Field, ValueFilterOptions<TableRow>>>(() => {
    const saved = (row: TableRow) => savedRows.current.get(row.request_id);
    const common = { includeCandidate: (row: TableRow) => Boolean(saved(row)), keepVisible: (row: TableRow) => Boolean(draftRef.current[row.request_id]) };
    return {
      date_text: { ...common, kind: 'date', value: row => saved(row)?.date_text },
      kind: { ...common, kind: 'text', value: row => { const kind = saved(row)?.kind; return kind ? oilEntryKindLabels[kind] : null; } },
      project_id: { ...common, kind: 'text', value: row => { const project = projectById.get(saved(row)?.project_id ?? 0); return project ? projectLabel(project) : null; } },
      account_id: { ...common, kind: 'text', value: row => accountById.get(saved(row)?.account_id ?? 0)?.name },
      amount: { ...common, kind: 'number', value: row => saved(row)?.amount, format: value => money(String(value)) },
      remark: { ...common, kind: 'text', value: row => saved(row)?.remark },
    };
  }, [projectById, accountById]);
  const filteredAmount = useMemo(() => decimal((query.data?.entries ?? []).filter(row => Object.entries(filters).every(([field, model]) => {
    const options = filterOptions[field as Field];
    return !options || valueFilterPasses(model, options.value(row), options.kind);
  })).reduce((total, row) => total + cents(row.amount), 0n)), [query.data, filters, filterOptions]);
  const save = useCallback((key: string) => {
    const draft = draftRef.current[key];
    if (draft && draft.project_id && draft.account_id && draft.amount.trim()) queueSave(key);
  }, [queueSave]);
  const change = useCallback((key: string, field: Field, value: string) => {
    if (!editingAllowed.current) return;
    updateDrafts((ds, writing) => {
      const result = editOilEntry(ds, current.current?.entries ?? [], key, field, value, archives.accounts, writing);
      draftRef.current = result;
      return result;
    });
    if (field === 'kind' || field === 'project_id' || field === 'account_id') {
      const draft = draftRef.current[key];
      if (draft?.project_id && draft.account_id && draft.amount.trim()) queueSave(key);
    }
  }, [archives.accounts, updateDrafts, queueSave]);
  function add() {
    if (structuralDisabled) return;
    const request_id = randomUUID();
    newDraft.current = request_id;
    const draft: Draft = { id: 0, request_id, version: '', kind: 'recharge', project_id: 0, account_id: 0, card_id: null, date_text: '', entry_date: null, amount: '', remark: '', related_entry_id: null, transfer_id: null, original: null, error: '' };
    saves.update(ds => { const next = { ...ds, [request_id]: draft }; draftRef.current = next; return next; });
  }
  function remove(row: OilEntry) {
    if (!row.id) {
      saves.update(ds => { const next = { ...ds }; delete next[row.request_id]; draftRef.current = next; return next; });
      return;
    }
    if (structuralDisabled) return;
    const entries = row.transfer_id ? current.current?.entries.filter(item => item.transfer_id === row.transfer_id) ?? [] : [row];
    saves.clearFeedback();
    setDeletion({ row, entries });
  }
  async function submitDelete() {
    if (!deletion || structuralDisabled) return;
    const ids = deletion.entries.map(row => row.id);
    const result = await saves.run(signal => deleteOilEntry(deletion.row, ids, signal), refreshed =>
      refreshed.entries.some(row => ids.includes(row.id)) ? '记录仍在台账，请重读核对。' : '', deletion.row.transfer_id ? '删除整笔转账：' : '删除充值台账记录：');
    if (result === 'saved' || result === 'uncertain') setDeletion(null);
  }
  function confirm() {
    if (!verified) return;
    saves.confirm();
    saves.update(ds => Object.fromEntries(Object.entries(ds).flatMap(([key, draft]) => {
      const actual = current.current?.entries.find(row => row.request_id === key);
      return actual && sameFields(actual, draft) ? [] : [[key, { ...(actual ? rebaseOilEntryDraft(draft, actual) : draft), error: '' }]];
    })));
  }
  const rows = useMemo<TableRow[]>(() => [
    ...(entries ?? []).map(row => drafts[row.request_id] ?? row),
    ...Object.values(drafts).filter(draft => !byRequest.has(draft.request_id)),
  ], [entries, drafts, byRequest]);
  const amountTexts = useMemo(() => {
    let positive = 0n, negative = 0n;
    const amounts = (entries ?? []).map(row => {
      const value = cents(row.amount);
      if (value > 0n) positive += value; else negative += value;
      return money(row.amount);
    });
    return [...amounts, money(decimal(positive)), money(decimal(negative))];
  }, [entries]);
  const measureAmountWidth = useMemo(() => cacheFontMeasurement(() => fullTextWidth(amountTexts, scale).minWidth),
    [amountTexts, scale]);
  const amountWidth = measureAmountWidth();
  const grid = useRef<GridApi<TableRow>>(null);
  const actionState = useRef({ disabled, busy, structuralDisabled, remove });
  actionState.current = { disabled, busy, structuralDisabled, remove };
  useEffect(() => {
    if (grid.current && !grid.current.isDestroyed()) grid.current.refreshCells({ columns: ['actions'], force: true });
  }, [disabled, busy, structuralDisabled]);
  const measurement = useMemo(() => ({
    fixedHeight: ['actions', 'amount', 'remark', 'kind', 'date_text'],
    signature(row: TableRow, column: string, pinned: boolean) {
      if (pinned) return column === 'amount' ? row.amount : 'footer';
      switch (column) {
        case 'project_id': {
          const project = projectById.get(row.project_id);
          return JSON.stringify([row.kind === 'refund', row.project_id, project?.disp, project?.status, project?.project_type]);
        }
        case 'account_id': {
          const account = accountById.get(row.account_id);
          return JSON.stringify([row.kind === 'refund', row.account_id, account?.name, account?.status, account?.project_id === row.project_id]);
        }
        case 'amount': return JSON.stringify([row.amount, 'original' in row]);
        default: return String(row[column as Field]);
      }
    },
  }), [projectById, accountById]);
  const columns = useMemo<ColDef<TableRow>[]>(() => ([
    { field: 'date_text', headerName: '日期', sortable: true, initialSort: 'asc',
      comparator: (_, __, a, b) => (a.data?.entry_date ?? '').localeCompare(b.data?.entry_date ?? ''),
      ...contentWidth(190, 240, scale), cellRenderer: EntryCell },
    { field: 'kind', headerName: '类型', ...contentWidth(100, 130, scale), cellRenderer: EntryCell },
    { field: 'project_id', headerName: '项目', ...contentWidth(180, 320, scale, 1), cellRenderer: EntryCell },
    { field: 'account_id', headerName: '用卡账户', ...contentWidth(160, 300, scale, 1), cellRenderer: EntryCell },
    { field: 'amount', headerName: '金额', cellClass: 'money', ...contentWidth(Math.max(130, amountWidth / scale), 200, scale), cellRenderer: EntryCell },
    { field: 'remark', headerName: '备注', ...contentWidth(160, 360, scale, 1), cellRenderer: EntryCell },
    { colId: 'actions', headerName: '操作', pinned: 'right', ...contentWidth(76, 100, scale), cellRenderer: EntryActions },
  ] satisfies ColDef<TableRow>[]).map(column => 'field' in column ? valueFilterColumn<TableRow>(column, filterOptions[column.field]) : column), [scale, amountWidth, filterOptions]);
  const totals = useMemo<TableRow[]>(() => query.data ? [{ id: -1, request_id: 'total', version: '', kind: 'adjustment', project_id: 0, account_id: 0, card_id: null, date_text: '合计', entry_date: null, amount: filteredAmount, remark: '', related_entry_id: null, transfer_id: null, total: true }] : [], [query.data, filteredAmount]);
  const readState = readPhase(query);
  const placeheld = readState === 'idle' || readState === 'reading' || readState === 'error';
  return <div className="oilcard-ledger-sheet" role="region" aria-label="充值与发票">
    {error && <p className="notice" role="alert">{error}<Button disabled={blocked || busy} onClick={() => void saves.reread()}>重读核对</Button></p>}
    {(uncertain || verified && Object.keys(drafts).length > 0) && <p className="notice" role="alert">{uncertain ? '核对刚才的充值登记后再继续。' : '已读取当前记录，请核对保留的输入。'}<Button disabled={!verified || blocked || busy} onClick={confirm}>已核对，保留输入继续</Button></p>}
    <div className="oilcard-ledger-panes wb-split-grid"><section className="oilcard-ledger-pane" aria-label="充值台账"><div className="oilcard-ledger-chrome"><div data-page-chrome className="oilcard-toolbar"><h2>充值与调整</h2><div><Button type="primary" disabled={structuralDisabled} onClick={add}>新增充值</Button>
      <Button disabled={structuralDisabled} onClick={() => { saves.clearFeedback(); setTransferOpen(true); }}>转账</Button></div></div>
      <OilOpeningHistory archives={archives} projects={projects} enabled={active && !blocked} scale={scale} />
      <ReadStatusLane phase={readState} announce="正在读取充值台账…">
        {query.isError && <p className="notice" role="alert"><span className="read-failure-text">{query.data && '更新未成功，保留上次结果。'}{query.error.message}</span><Button disabled={blocked || busy} onClick={() => void saves.reread()}>重读核对</Button></p>}
      </ReadStatusLane>
      {Object.entries(drafts).filter(([, draft]) => draft.error).map(([key, draft]) => <p className="oilcard-draft-error" key={key}>充值记录 {draft.id || '草稿'}：{draft.error}<Button size="small" disabled={disabled || busy} onMouseDown={e => e.preventDefault()} onClick={() => saves.save(key, true)}>重试保存</Button><Button size="small" disabled={blocked || busy || uncertain} onMouseDown={e => e.preventDefault()} onClick={() => saves.update(ds => { const next = { ...ds }; delete next[key]; draftRef.current = next; return next; })}>放弃本次输入</Button></p>)}
      </div>
      <FirstReadRegion className="oilcard-grid-slot" phase={query.data ? 'content' : readState === 'error' ? 'error' : 'pending'} placeholder={<div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={10} quiet={readState === 'error'} /></div>}>
      {query.data ? <LedgerCells.Provider value={{ drafts, entries: byRequest, options, disabled, editorDisabled, busy, structuralDisabled, remove, change, save }}><BusinessGrid table="oilcard-ledger" context={actionState} label="油卡充值台账" rows={rows} columns={columns} totals={totals} measurement={measurement} rowId={row => row.request_id} scale={scale} domLayout="normal" initialScroll="bottom" grid={{
        onGridReady: event => { grid.current = event.api; },
        enableFilterHandlers: true, popupParent: document.body, alwaysShowHorizontalScroll: true, onFilterChanged: e => setFilters(e.api.getFilterModel() as Record<string, ValueFilterModel>),
        postSortRows: ({ nodes }) => { const draft = nodes.findIndex(node => node.data?.id === 0); if (draft >= 0) nodes.push(...nodes.splice(draft, 1)); },
        onRowDataUpdated: ({ api }) => {
          const node = newDraft.current ? api.getRowNode(newDraft.current) : undefined;
          if (node?.rowIndex !== null && node?.rowIndex !== undefined) { newDraft.current = null; api.ensureIndexVisible(node.rowIndex, 'bottom'); }
        },
      }} /></LedgerCells.Provider> : placeheld && <div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={10} quiet={readState === 'error'} /></div>}
      </FirstReadRegion>
    </section><OilInvoiceSheet me={me} archives={archives} projects={projects} active={active} blocked={blocked} scale={scale} locked={busy || uncertain || archiveLocked} onWriteLock={setInvoiceLocked} onUncertain={setInvoiceUncertain} /></div>
    <DialogPresence>{transferOpen && <OilTransferDialog archives={archives} projects={projects} disabled={disabled} busy={busy} error={error} close={() => setTransferOpen(false)} submit={async values => {
      const from = archives.accounts.find(account => account.id === values.out_account_id)?.name ?? '转出账户';
      const to = archives.accounts.find(account => account.id === values.in_account_id)?.name ?? '转入账户';
      const outcome = await saves.run(async signal => { await transferOilEntries(values, signal); }, () => '', `${from} 转至 ${to}，${values.amount}：`);
      if (outcome === 'saved' || outcome === 'uncertain') setTransferOpen(false);
    }} />}</DialogPresence>
    <DialogPresence>{deletion && <OilDeleteDialog title={deletion.row.transfer_id ? '删除整笔转账' : '删除台账记录'} busy={busy} disabled={structuralDisabled} error={error} close={() => setDeletion(null)} submit={() => void submitDelete()}>
      {deletion.entries.map(row => {
        const project = projects.find(item => item.id === row.project_id), account = archives.accounts.find(item => item.id === row.account_id);
        return <p key={row.id}>{oilEntryKindLabels[row.kind]} · {project ? projectLabel(project) : `项目 #${row.project_id}`} / {account?.name ?? `账户 #${row.account_id}`} · {money(row.amount)}{row.date_text && ` · ${row.date_text}`}</p>;
      })}
      <p>{deletion.row.transfer_id ? '转出与转入会同时移除。' : '该记录将从台账和累计金额中移除。'}可通过操作历史撤销。</p>
    </OilDeleteDialog>}</DialogPresence>
  </div>;
}
