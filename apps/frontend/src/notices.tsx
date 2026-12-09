import { useAmountComparator } from './use-amount-comparator';
import { resetNoticeTodos } from './notice-todos';
import { DialogPresence } from './workspace-motion';
import { searchWithinRows, useGridSearch } from './grid-search';
import Input from 'antd/es/input';
import App from 'antd/es/app';
import Select from 'antd/es/select';
import { EnumTag } from './enum-tag';
import Button from 'antd/es/button';
import { readHistory, useHistoryGuard } from './history';
import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useHref, useNavigate, useSearchParams } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';
import type { UseQueryResult } from '@tanstack/react-query';
import type { AgGridReactProps } from 'ag-grid-react';
import type { ColDef, GridApi, ICellRendererParams, PostSortRowsParams } from 'ag-grid-community';
import { ApiError, decodeBase64, confirmWrite, uncertainWrite, projectLabel, record, requestJson, saveBlob } from './api';
import type { Identity, Project } from './api';
import { ProjectPicker } from './ledger-controls';
import { fixedWidth, gridTheme } from './grid';
import { contentColumn } from './grid-content-widths';
import type { WidthMeasure } from './grid-content-widths';
import { createDomCellRenderer, syncEllipsisSpan, syncNativeButton, syncStatusTag } from './grid-cell-dom';
import { archiveLabel, body, categories, cents, decimal, live, money, moneyKeys, noticePrintRows, prioritizeNoticeRows, receipt, searchKey, selectable, total } from './notices-api';
import { noticeListQuery } from './notice-list';
import type { MoneyKey, NoticeRow } from './notices-api';
import { NoticeFetch } from './notice-fetch';
import { NoticePaste } from './notice-paste';
import { AutoLinkDialog } from './notice-auto-link';
import { DraftField, manualDraft, NoticeDeleteDialog, NoticeDraftDisabled } from './notice-maintenance';
import { OwnershipDialog, OwnershipPending } from './ownership';
import type { OwnershipDocument } from './ownership';
import { noticeAmountKey, useNoticeCellSaves } from './notice-cell-save';
import { hasStatisticsOverride, NoticeStatistics } from './notice-statistics';
import { ReadModeCell } from './read-mode-cell';
import { ContractDialog } from './notice-contract';
import type { Draft } from './notice-maintenance';
import { NoticePayment, paymentValue, amount } from './notice-payment';
import type { PayOverride } from './notice-payment';
import { NoticePrint, PrinterSettings, recoverNoticePrint } from './notice-print';
import type { BatchView } from './notice-print';
import { FirstReadRegion, ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from './read-region';
import { NoticeFlows } from './notice-flows';
import { TimePicker, timeMatches, timeRange } from './time-picker';
import { PreparedGrid, useGridPresentation } from './grid-presentation';
const noticeRowId = (row: NoticeRow) => String(row.notice_id);
interface Filters { period: string; projects: number[]; category: string; approval: string; paid: string; link: string; pending: '' | 'ownership' | 'void' }
type NoticeDialogState = { kind: 'delete' | 'link'; row: NoticeRow } | { kind: 'ownership'; document: OwnershipDocument };
const defaults = (): Filters => ({ period: '全部', projects: [], category: '', approval: '', paid: '未付清', link: '', pending: '' });
type PickedNotices = Map<number, symbol>;
type SinglePrintSelection = {noticeId: number; originalPick: symbol};
interface RenderState { viewFlows: (row: NoticeRow) => void; unavailable: boolean; searchBusy: boolean; shown: NoticeRow[]; picked: PickedNotices; action: (path: string, payload: unknown, clear?: boolean) => Promise<boolean>; pick: (id: number, checked: boolean) => void; chooseAll: (checked: boolean) => void; draft: Draft | null; begin: (row?: NoticeRow) => void; saveDraft: () => Promise<void>; cancelDraft: () => void; open: (kind: NoticeDialogState['kind'], row: NoticeRow) => void; payOverrides: Record<number,PayOverride>; payDrafts: Record<number,PayOverride>; editPay: (row: NoticeRow, value: string | null) => void; setPay: (row: NoticeRow, value: string) => void; draftCell: (row: NoticeRow, field: keyof Draft, label: string) => React.ReactNode; openLedger: (path: string) => void; }
type StatCells = ReturnType<typeof useNoticeCellSaves>['cells'];
type CategoryEditor = {host: HTMLDivElement; signal: AbortSignal; id: number; open: boolean};
type StatisticsEditor = { id: number; trigger: HTMLButtonElement };
const amountNames: Record<MoneyKey, string> = { amount_approved: '审批金额', pay_amount: '付款金额', amount_paid: '已付金额', stat_settle: '统计结算金额', stat_paid: '统计付款金额' };
const adjustStatistics = '调整统计口径';
const statisticsOverride = '已调统计';
const noticeMeasurement = {
  fixedHeight: ['pick','doc_date','bill_no','project_display','category_label','bill_name','biz_type','payee','jc_supplier','input_by','approve_status','pay_status','actions',...moneyKeys],
};
const defaultColumn: ColDef<NoticeRow> = { cellDataType: false, sortable: true, resizable: true, suppressMovable: true, wrapHeaderText: false };
const categoryOptions = Object.entries(categories).map(([value,label]) => ({value,label}));
const categoryTones: Record<string, string> = { material: 'blue', mechanical: 'ochre', jc: 'purple' };
const noticeDraftFields: Partial<Record<string, keyof Draft>> = {
  doc_date:'doc_date',bill_no:'bill_no',project_display:'ownership_id',category_label:'category',bill_name:'bill_name',
  biz_type:'biz_type',payee:'payee',amount_approved:'amount_approved',stat_settle:'stat_settle',stat_paid:'stat_paid',approve_status:'approve_status',
};
const isDraftRow = (row: NoticeRow | undefined, draft: Draft | null) =>
  Boolean(draft && row && (row.notice_id === -2 || String(row.notice_id) === draft.row_id));
const revocationHint = (row: NoticeRow) => row.is_revoked && (row.has_link || cents(row.amount_paid) > 0n) ? '请先撤销付款 / 解绑关联' : '';

function noticeCell(sync: Parameters<typeof createDomCellRenderer<NoticeRow>>[0]['render']) {
  return createDomCellRenderer<NoticeRow>({render: sync, update: sync});
}

function noticeElement<K extends keyof HTMLElementTagNameMap>(parent: HTMLElement, tag: K, index = 0): HTMLElementTagNameMap[K] {
  const existing = parent.children[index];
  if (existing?.localName === tag) return existing as HTMLElementTagNameMap[K];
  const element = parent.ownerDocument.createElement(tag);
  if (existing) existing.replaceWith(element);
  else parent.append(element);
  return element;
}

const NoticeText = noticeCell((gui, {value, node}) => {
  if (!node.rowPinned) syncEllipsisSpan(noticeElement(gui, 'span'), {text:String(value ?? '')});
});
const NoticePayee = noticeCell((gui, {data: row, value, node}) => {
  if (node.rowPinned) return;
  syncEllipsisSpan(noticeElement(gui, 'span'), {text: String(value ?? '')});
  if (row?.jc_contract_warning) {
    const tag = noticeElement(gui, 'span', 1);
    tag.className = 'notice-tag rule';
    tag.textContent = '疑挂集采合同';
    tag.title = row.jc_contract_warning;
  } else gui.children[1]?.remove();
});
function noticePaidCell(published: () => ReadonlyMap<number, NoticeRow>) {
  return noticeCell((gui, {data, node, value}) => {
    const row = data && (published().get(data.notice_id) ?? data);
    const label = noticeElement(gui, 'span'), text = money(String(row?.amount_paid ?? value ?? '0'));
    if (label.firstChild instanceof Text) label.firstChild.data = text;
    else label.prepend(text);
    if (row?.is_overpaid && !node.rowPinned) {
      const tag = noticeElement(label, 'span');
      tag.className = 'notice-tag rule';
      tag.textContent = '超付';
    } else label.firstElementChild?.remove();
  });
}
const NoticeStatus = (positive: string) => noticeCell((gui, {node, value}) => {
  if (!node.rowPinned) syncStatusTag(noticeElement(gui, 'span'), {
    text: String(value || '—'), className: value === positive ? 'status-positive' : 'status-pending',
  });
});

function noticeCategoryCell(control: () => RenderState, activate: (editor: CategoryEditor) => void) {
  return noticeCell((gui, {data: row, node}, lifetime) => {
    if (!row || node.rowPinned) return;
    const label = archiveLabel(row);
    if (label) {
      const archive = noticeElement(gui, 'span');
      const hint = revocationHint(row);
      archive.className = 'notice-category-archive';
      archive.title = [label, hint].filter(Boolean).join(' · ');
      const tag = noticeElement(archive, 'span');
      tag.className = `notice-tag ${row.is_excluded ? row.exclude_source : 'revoked'}`;
      tag.title = row.exclude_rule_hint;
      tag.textContent = label;
      if (hint) {
        const detail = noticeElement(archive, 'span', 1);
        detail.className = 'notice-tag rule notice-revoke-hint';
        detail.textContent = hint;
      } else {
        archive.children[1]?.remove();
      }
      return;
    }
    const button = noticeElement(gui, 'button');
    button.type = 'button';
    button.className = 'notice-category-select notice-category-trigger';
    button.setAttribute('role', 'combobox');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-label', `${row.bill_no}分类`);
    button.disabled = control().unavailable;
    const start = (open: boolean) => {
      if (!control().unavailable) activate({host: gui, signal: lifetime.signal, id: row.notice_id, open});
    };
    button.onfocus = () => { if (button.matches(':focus-visible')) start(false); };
    button.onpointerdown = event => {
      if (event.pointerType === 'mouse' && event.button === 0) { event.preventDefault(); start(true); }
    };
    button.onclick = () => start(true);
    button.onkeydown = event => {
      if (event.key === 'ArrowDown') { event.preventDefault(); start(true); }
    };
    const tone = categoryTones[row.category];
    const tag = noticeElement(button, 'span');
    tag.className = `ant-tag enum-tag${tone ? ` category-${tone}` : ''}`;
    tag.textContent = categories[row.category] || '—';
  });
}

const NoticeAmounts = createContext<{
  cells: StatCells;
  published: ReadonlyMap<number, NoticeRow>;
  canAdjust: boolean;
  toggleStatistics: (id: number, trigger: HTMLButtonElement) => void;
}>(null!);

function NoticeApprovedAmount({ data, valueFormatted }: ICellRendererParams<NoticeRow>) {
  const { cells, published, canAdjust, toggleStatistics } = useContext(NoticeAmounts);
  const row = data && (published.get(data.notice_id) ?? data);
  if (!row) return valueFormatted;
  const marker = hasStatisticsOverride(row);
  const editable = row.is_manual && !row.is_excluded && !row.is_revoked;
  if (!editable && !marker) return valueFormatted;
  const key = noticeAmountKey(row.notice_id, 'amount_approved');
  return <span className="notice-approved-amount">
    {editable ? <ReadModeCell cellKey={key} label={`${row.bill_no}审批金额`} value={row.amount_approved} saves={cells}
      compactRead allowEditWhileSaving disabled={cells.disabled} inputMode="decimal" renderRead={(value, draft) => draft ? value : money(value)}
      onChange={value => cells.change(row, 'amount_approved', value)} onCancel={() => cells.cancel(key)} /> : money(row.amount_approved)}
    {marker && <button type="button" className="notice-statistics-marker" aria-haspopup="dialog"
      disabled={!canAdjust || row.is_excluded || row.is_revoked}
      aria-label={`${row.bill_no}${statisticsOverride}，${adjustStatistics}`}
      onClick={event => toggleStatistics(row.notice_id, event.currentTarget)}>{statisticsOverride}</button>}
  </span>;
}

function noticePayCell(control: () => RenderState) {
  return noticeCell((gui, {data: row}) => {
    if (!row) return;
    const state = control();
    const wrap = noticeElement(gui, 'span');
    const input = noticeElement(wrap, 'input');
    input.dataset.payNotice = String(row.notice_id);
    input.setAttribute('aria-label', `${row.bill_no}付款金额`);
    input.inputMode = 'decimal';
    input.title = '仅本次会话有效；清空恢复审批金额减已付金额';
    input.disabled = state.unavailable || !live(row);
    const shown = () => paymentValue(row, control().payOverrides);
    const basis = `${row.amount_approved}:${row.amount_paid}`;
    const draft = state.payDrafts[row.notice_id];
    const value = draft?.basis === basis ? draft.value : shown();
    const showError = (error: boolean) => {
      input.setAttribute('aria-invalid', String(error));
      if (error) {
        const alert = noticeElement(wrap, 'small', 1);
        alert.id = `notice-pay-error-${row.notice_id}`;
        alert.setAttribute('role', 'alert');
        alert.textContent = '金额不合法，请修改';
        input.setAttribute('aria-describedby', alert.id);
      } else {
        wrap.children[1]?.remove();
        input.removeAttribute('aria-describedby');
      }
    };
    if (input.value !== value || !input.hasAttribute('aria-invalid')) {
      input.value = value;
      showError(false);
    }
    const commit = () => {
      const parsed = input.value.trim() ? amount(input.value) : decimal(cents(row.amount_approved) - cents(row.amount_paid));
      showError(parsed === null);
      if (parsed === null) return;
      input.value = parsed;
      control().editPay(row, null);
      if (parsed !== shown()) control().setPay(row, parsed);
    };
    input.oninput = () => { showError(false); control().editPay(row, input.value); };
    input.onblur = commit;
    input.onkeydown = event => {
      if (event.isComposing) return;
      if (event.key === 'Enter') { event.preventDefault(); commit(); }
      if (event.key === 'Escape') { input.value = shown(); showError(false); control().editPay(row, null); }
    };
  });
}

function noticeSummary(rows: NoticeRow[]): NoticeRow[] {
  const liveRows = rows.filter(live);
  return liveRows.length ? [{ notice_id: -1, bill_no: '合计', ...Object.fromEntries(moneyKeys.map(key => [key, total(liveRows, key)])) } as NoticeRow] : [];
}

function noticeTotalSamples(rows: NoticeRow[]) {
  const total = noticeSummary(rows)[0];
  if (!total) return [];
  const lower = {...total}, upper = {...total};
  for (const key of moneyKeys) {
    let negative = 0n, positive = 0n;
    for (const row of rows) {
      if (!live(row)) continue;
      const value = cents(row[key]);
      if (value < 0n) negative += value;
      else positive += value;
    }
    lower[key] = decimal(negative);
    upper[key] = decimal(positive);
  }
  return [lower, upper];
}

const noticeTagWidth = (text: string, measure: WidthMeasure) => measure.text(text, { size: 12 }) + measure.px(8.4);
const noticeButtonWidth = (labels: readonly string[], measure: WidthMeasure) =>
  measure.buttons(labels, { scalePadding: false });
const noticeAmountWidth = (key: MoneyKey) => contentColumn<NoticeRow>('bounded', (row, measure, pinned) => {
  const display = measure.text(money(row[key]), { tabular: true, weight: pinned ? 600 : 400 });
  if (pinned) return display;
  if (key === 'amount_paid') return display + (row.is_overpaid ? noticeTagWidth('超付', measure) : 0);
  const editable = key === 'pay_amount' || key === 'amount_approved' && row.is_manual;
  const marker = key === 'amount_approved' ? noticeTagWidth(statisticsOverride, measure) + measure.px(8) : 0;
  if (!editable) return display + marker;
  return Math.max(display, measure.text(row[key], { tabular: true, weight: key === 'pay_amount' ? 500 : 400 }) + measure.px(20) + 2) + marker;
});

const NoticeSelectionContext = createContext<RenderState>(null!);
function NoticeSelectionHeader() {
  const current = useContext(NoticeSelectionContext), ids = current.shown.filter(selectable).map(row => row.notice_id), count = ids.filter(id => current.picked.has(id)).length;
  const checked = ids.length > 0 && count === ids.length;
  return <button type="button" role="checkbox" className="notice-pick-box" aria-label="全选当前筛选结果"
    aria-checked={count > 0 && !checked ? 'mixed' : checked} disabled={current.unavailable || current.searchBusy || !ids.length}
    onKeyDown={event => { if (event.key === ' ' || event.key === 'Enter') event.stopPropagation(); }}
    onClick={() => current.chooseAll(!checked)} />;
}

function inTime(r: NoticeRow, f: Filters): boolean { return timeMatches(f.period, r.doc_date); }
function scopeHit(r: NoticeRow, f: Filters): boolean {
  const arch = f.category === 'exclude';
  return inTime(r, f) && (!f.projects.length || f.projects.includes(r.ownership_id ?? 0)) &&
    (!f.pending || (f.pending === 'ownership' ? !r.ownership_id : r.is_revoked)) &&
    (arch ? r.is_excluded || r.is_revoked : live(r) && (!f.category || f.category === r.category) && (!f.approval || f.approval === r.approve_status) && (!f.paid || f.paid === r.pay_status) && (!f.link || r.category === 'jc' && (f.link === 'yes' ? r.has_link : !r.has_link)));
}
export function NoticesPage({ me, blocked, active, query, projects }: {
  me: Identity | null; blocked: boolean; active: boolean;
  query: UseQueryResult<NoticeRow[]>; projects: UseQueryResult<Project[]>;
}) {
  const { message } = App.useApp();
  const client = useQueryClient(), api = useRef<GridApi<NoticeRow> | null>(null), gridRoot = useRef<HTMLDivElement>(null), pageRoot = useRef<HTMLDivElement>(null), lock = useRef(false), mounted = useRef(true);
  const [filters, setFilters] = useState(defaults);
  const [{picked, pasteOrder}, setSelection] = useState(() => ({picked: new Map<number, symbol>(), pasteOrder: new Set<number>()}));
  const [busy, setBusy] = useState(false), [warning, setWarning] = useState(''), [error, setError] = useState(''), [fetchOpen, setFetchOpen] = useState(false), [pasteOpen,setPasteOpen] = useState(false), [pasteScope,setPasteScope] = useState<number[] | null>(null);
  const exportLock = useRef(false);
  const [exporting, setExporting] = useState(false), [exportError, setExportError] = useState('');
  function clearSelection() {
    setSelection(old => ({picked: new Map(), pasteOrder: old.pasteOrder.size ? new Set() : old.pasteOrder}));
  }
  function setPicked(update: (picked: PickedNotices) => PickedNotices) {
    setSelection(old => {
      const next = update(old.picked);
      return next === old.picked ? old : {...old, picked: next};
    });
  }
  const { applied: search, pending: searchBusy, input: searchInput, reset: setSearch } = useGridSearch(active && !blocked);
  function announce(text: string, needsAttention = false) {
    if (needsAttention) { message.destroy('notice-success'); setWarning(text); }
    else { void message.success({key: 'notice-success', content: text, duration: 3}); }
  }
  const printLock = useRef(false);
  const [flowNotice,setFlowNotice] = useState<NoticeRow|null>(null);
  const [print,setPrint] = useState<{mode:'pdf'|'print';rows:NoticeRow[];resumed?:BatchView;hiddenIds?: ReadonlySet<number>;single?: SinglePrintSelection}|null>(null),[printerOpen,setPrinterOpen] = useState(false);
  const pendingPrintSelections = useRef(new Map<string, SinglePrintSelection>());
  function observePrintBatch(batch: BatchView) {
    const selection = pendingPrintSelections.current.get(batch.batch_id);
    if (!selection || batch.mode !== 'print') return;
    const accepted = (batch.stage === 'dispatching' || batch.stage === 'done') && batch.total === 1
      && batch.items.some(item => item.notice_id === selection.noticeId && item.delivery_status === 'accepted');
    if (!accepted && batch.status === 'running') return;
    pendingPrintSelections.current.delete(batch.batch_id);
    if (!mounted.current || !accepted) return;
    setSelection(old => {
      if (old.picked.get(selection.noticeId) !== selection.originalPick) return old;
      const nextPicked = new Map(old.picked);
      nextPicked.delete(selection.noticeId);
      if (!old.pasteOrder.has(selection.noticeId)) return {...old, picked: nextPicked};
      const order = new Set(old.pasteOrder);
      order.delete(selection.noticeId);
      return {picked: nextPicked, pasteOrder: order};
    });
  }
  const printOwner = me?.account ?? '';
  const recoveredPrintOwner = useRef('');
  useEffect(() => {
    if (!active || blocked || !printOwner || recoveredPrintOwner.current === printOwner) return;
    const attempt = new AbortController();
    void recoverPrint(attempt.signal);
    return () => attempt.abort();
  }, [active, blocked, printOwner]);

  async function recoverPrint(signal?: AbortSignal) {
    if (!printOwner || printLock.current) return;
    try {
      const resumed = await recoverNoticePrint(printOwner, signal);
      if (signal?.aborted || !mounted.current) return;
      recoveredPrintOwner.current = printOwner;
      if (!resumed) {
        if (!signal) void message.info('当前没有可查看的打印批次。');
        return;
      }
      if (printLock.current) return;
      printLock.current = true;
      setPrint({mode: 'print', rows: query.data ?? [], resumed});
    } catch (failure) {
      if (signal?.aborted || !mounted.current || (failure instanceof DOMException && failure.name === 'AbortError')) return;
      if (!signal) void message.error(failure instanceof Error ? failure.message : '无法读取原打印批次，请重试。');
    }
  }
  const [params] = useSearchParams(), navigate = useNavigate();
  const ledgerHref = useHref('/ledger');
  const [payIds,setPayIds] = useState<number[]|null>(null), [payOverrides,setPayOverrides] = useState<Record<number,PayOverride>>({});
  const payDrafts = useRef<Record<number,PayOverride>>({});
  const [payError,setPayError] = useState('');
  function editPay(row: NoticeRow, value: string | null) {
    if (value === null) delete payDrafts.current[row.notice_id];
    else payDrafts.current[row.notice_id] = {value,basis:`${row.amount_approved}:${row.amount_paid}`};
    setPayError('');
  }
  function setPay(row: NoticeRow, value: string) { setPayOverrides(old => ({ ...old, [row.notice_id]: { value, basis: `${row.amount_approved}:${row.amount_paid}` } })); }
  function paid(ids: number[]) { setPayOverrides(old => Object.fromEntries(Object.entries(old).filter(([id]) => !ids.includes(Number(id))))); clearSelection(); }
  useEffect(() => { const listener=(event:Event)=> { const id=Number((event as CustomEvent<number>).detail);delete payDrafts.current[id];setPayOverrides(old=>Object.fromEntries(Object.entries(old).filter(([key])=>Number(key)!==id))); };window.addEventListener('payment-revoked',listener);return()=>window.removeEventListener('payment-revoked',listener); },[]);
  const [autoIds,setAutoIds] = useState<number[]|null>(null);
  const draftRef = useRef<Draft | null>(null), pendingFocus = useRef(0);
  const [draftUncertain, setDraftUncertain] = useState(false), [draftChecked, setDraftChecked] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null), [maintenance, setMaintenance] = useState<NoticeDialogState | null>(null), [focusId,setFocusId] = useState(0);
  const noticeId = active ? Number(params.get('notice')) : 0;
  const linkedNotice = useMemo(() => noticeId > 0 ? query.data?.find(row => row.notice_id === noticeId) : undefined, [noticeId, query.data]);
  const landedNotice = useRef<{ id: number; found: boolean } | null>(null);
  const todo = params.get('todo');
  useEffect(() => {
    if (!(noticeId > 0)) { landedNotice.current = null; return; }
    if (!linkedNotice && (query.isFetching || !query.isSuccess)) return;
    const landed = landedNotice.current;
    if (landed?.id === noticeId && (landed.found || !linkedNotice)) return;
    landedNotice.current = { id: noticeId, found: Boolean(linkedNotice) };
    pendingFocus.current = linkedNotice ? noticeId : 0;
    setFocusId(pendingFocus.current);
    if (todo !== 'jc' && todo !== 'ownership' && todo !== 'void') {
      setFilters({ ...defaults(), paid: '', category: linkedNotice && !live(linkedNotice) ? 'exclude' : '' });
      setSearch('');
      setPasteScope(null);
    }
  }, [noticeId, linkedNotice, query.isFetching, query.isSuccess, todo]);
  useEffect(() => { if (!active) return; const kind = params.get('todo'); if (kind === 'jc') { setFilters({ ...defaults(), category: 'jc', link: 'no' }); setSearch(''); setPasteScope(null); } else if (kind === 'ownership' || kind === 'void') { setFilters({ ...defaults(), period: '全部', paid: '', pending: kind }); setSearch(''); setPasteScope(null); } }, [params.get('todo'), active]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { if (query.data) setPayOverrides(old => { const entries=Object.entries(old).filter(([id,draft]) => query.data.some(row => row.notice_id===Number(id) && draft.basis===`${row.amount_approved}:${row.amount_paid}`));return entries.length===Object.keys(old).length ? old : Object.fromEntries(entries); }); }, [query.data]);
  const sourceRows = useMemo(() => {
    const labels = new Map<number, string>();
    for (const project of projects.data ?? []) {
      if (!labels.has(project.id)) labels.set(project.id, projectLabel(project));
    }
    return (query.data ?? []).map(row => {
      const label = row.ownership_id === null ? '未建档' : labels.get(row.ownership_id) ?? (row.ownership_id ? row.project_display : '未建档');
      return label === row.project_display ? row : { ...row, project_display: label };
    });
  }, [query.data, projects.data]);
  const rows = useMemo(() => {
    if (!Object.keys(payOverrides).length) return sourceRows;
    return sourceRows.map(row => {
      const value = paymentValue(row, payOverrides);
      return value === row.pay_amount ? row : { ...row, pay_amount: value };
    });
  }, [sourceRows, payOverrides]);
  const compareAmounts = useAmountComparator(rows);
  const scopeRows = useMemo(() => (list: NoticeRow[]) => list.filter(row => (!pasteScope || pasteScope.includes(row.notice_id)) && scopeHit(row, filters)), [filters, pasteScope]);
  const sourceScope = useMemo(() => scopeRows(sourceRows), [sourceRows, scopeRows]);
  const scope = useMemo(() => rows === sourceRows ? sourceScope : scopeRows(rows), [rows, sourceRows, sourceScope, scopeRows]);
  const needle = searchKey(search);
  const find = useMemo(() => searchWithinRows(scope, (row, needle) => [
    row.doc_date, row.bill_no, row.project_display, row.project_name, row.category_label,
    row.bill_name, row.biz_type, row.payee, row.jc_supplier, row.input_by, row.approve_status,
    row.pay_status, archiveLabel(row), row.is_manual ? '手动' : '', row.is_overpaid ? '超付' : '',
    row.category === 'jc' ? row.has_link ? '已关联 查看 / 更改关联' : '关联集采合同' : '',
    ...moneyKeys.map(key => row[key]),
  ].some(value => searchKey(value).includes(needle))), [scope]);
  const shown = useMemo(() => find(needle), [find, needle]);
  function trimPicked(validRows: NoticeRow[]) {
    const valid = new Set(validRows.filter(selectable).map(r => r.notice_id));
    setPicked(old => {
      const next = new Map([...old].filter(([id]) => valid.has(id)));
      return next.size === old.size ? old : next;
    });
  }
  useEffect(() => trimPicked(scope), [filters]);
  useEffect(() => trimPicked(rows), [rows]);
  const selected = useMemo(() => rows.filter(row => picked.has(row.notice_id)), [rows, picked]);
  const shownIds = useMemo(() => new Set(shown.map(row => row.notice_id)), [shown]);
  const hidden = useMemo(() => selected.filter(row => !shownIds.has(row.notice_id)).length, [selected, shownIds]);
  const selectedPay = useMemo(() => selected.filter(row => !row.is_excluded && !row.is_revoked), [selected]);
  const selectedAmounts = useMemo(() => ({ approved: money(total(selectedPay, 'amount_approved')), due: money(total(selectedPay, 'pay_amount')) }), [selectedPay]);
  const publishedNotices = useMemo(() => new Map(query.data?.map(row => [row.notice_id, row])), [query.data]);
  const scale = Number(me?.ui_scale_css) || 1;
  const widthTotals = useMemo(() => sourceScope.length ? noticeTotalSamples(sourceScope) : [], [sourceScope]);
  const summary = useMemo(() => noticeSummary(shown), [shown]);
  const cellSaves = useNoticeCellSaves({ rows: query.data, enabled: active && !blocked && Boolean(me),
    canWrite: !busy && !draft && !draftUncertain && !query.isPending && !query.isError, read: refresh });
  const [showStatistics, setShowStatistics] = useState(false);
  const [statisticsEditor, setStatisticsEditor] = useState<StatisticsEditor | null>(null);
  const statisticsVisible = showStatistics || Boolean(draft);
  const statisticsRow = statisticsEditor && publishedNotices.get(statisticsEditor.id);
  const canAdjust = !cellSaves.cells.disabled && !cellSaves.uncertain;
  const amountControls = useMemo(() => ({ cells: cellSaves.cells, published: publishedNotices, canAdjust,
    toggleStatistics: (id: number, trigger: HTMLButtonElement) => setStatisticsEditor(current =>
      current?.trigger === trigger ? null : { id, trigger }),
  }), [cellSaves.cells, publishedNotices, canAdjust]);
  const cellDirty = Object.keys(cellSaves.drafts).length > 0;
  const cellError = cellSaves.uncertain ? cellSaves.error : Object.values(cellSaves.drafts).find(draft =>
    draft.error && (draft.field === 'amount_approved' ? !shownIds.has(draft.id) : statisticsEditor?.id !== draft.id))?.error;
  const unavailable = draftUncertain || blocked || !active || !me || busy || cellSaves.busy || cellSaves.uncertain || cellDirty || query.isPending || query.isError || query.isFetching;
  const readState = readPhase(query, query.data !== undefined && rows.length === 0);
  const placeheld = readState === 'idle' || readState === 'reading' || readState === 'error';
  useHistoryGuard('notices', () => busy || lock.current ? '付款通知书正在处理，请稍候。' : draftRef.current ? '付款通知书有未保存输入，请先处理。' : '');
  const actionsUnavailable = unavailable || searchBusy;
  const batchUnavailable = actionsUnavailable || !picked.size || hidden > 0;
  const hiddenHint = searchKey(searchInput.value) ? '清空搜索或调整筛选查看，也可清空勾选' : '调整筛选查看，或清空勾选';
  const batchReason = searchBusy ? '正在更新筛选结果' : hidden ? hiddenHint : !picked.size ? '请先勾选通知书' : !me ? '请先登录' : '';
  function openManualLink(noticeId: number) {
    const row = sourceRows.find(item => item.notice_id === noticeId);
    if (!row || row.is_excluded || row.is_revoked || row.category !== 'jc') return false;
    setMaintenance({ kind: 'link', row });
    return true;
  }
  function openPayment() {
    if (batchUnavailable || !selectedPay.length || draft) return;
    const updates: Record<number, PayOverride> = {};
    for (const row of selectedPay) {
      const input = payDrafts.current[row.notice_id];
      if (!input || input.basis !== `${row.amount_approved}:${row.amount_paid}`) continue;
      const value = input.value.trim() ? amount(input.value) : decimal(cents(row.amount_approved)-cents(row.amount_paid));
      if (value === null) {
        setPayError(`${row.bill_no}：付款金额不合法，请修改后再付款。`);
        const node = api.current?.getRowNode(String(row.notice_id));
        if (node) api.current?.ensureNodeVisible(node,'middle');
        api.current?.ensureColumnVisible('pay_amount');
        requestAnimationFrame(() => pageRoot.current?.querySelector<HTMLInputElement>(`[data-pay-notice="${row.notice_id}"]`)?.focus());
        return;
      }
      updates[row.notice_id] = {...input,value};
    }
    for (const row of selectedPay) delete payDrafts.current[row.notice_id];
    if (Object.keys(updates).length) setPayOverrides(old => ({...old,...updates}));
    setPayError('');setPayIds([...picked.keys()]);
  }
  async function refresh(scope:'notice'|'ownership'='notice') {
    void resetNoticeTodos(client);
    await client.invalidateQueries({refetchType:'none'});
    await client.cancelQueries({queryKey:['notices'],exact:true});
    const data = await client.fetchQuery({...noticeListQuery,staleTime:0});
    if(scope==='ownership')await projects.refetch({throwOnError:true});
    if(me){const queryKey=['history',`${me.id}:${me.account}`];await client.cancelQueries({queryKey,exact:true});await client.fetchQuery({queryKey,staleTime:0,queryFn:async({signal})=>readHistory(await requestJson('/api/history/status',{signal}))});}
    return data;
  }
  function cancelDraft() { draftRef.current = null; setDraft(null); setDraftUncertain(false); setDraftChecked(false); }
  function begin(row?: NoticeRow) {
    if (unavailable || draftRef.current || (row && searchBusy)) return;
    const next = manualDraft(row); if (!row && filters.period !== '全部') next.doc_date = timeRange(filters.period).dateFrom; draftRef.current = next; setDraft(next);
    setFilters(f => ({ ...f, period: next.doc_date.slice(0,7), category: '', approval: '', paid: '', link: '' })); setSearch('');
    if (row) { pendingFocus.current=row.notice_id;setFocusId(row.notice_id); api.current?.ensureNodeVisible(node => node.data?.notice_id === row.notice_id, 'middle'); }
  }
  async function saveDraft() {
    const currentDraft = draftRef.current; if (!currentDraft || draftUncertain || unavailable || lock.current) return;
    lock.current = true;setBusy(true);setError('');setWarning('');message.destroy('notice-success');let saved = false;
    try {
      const value = await requestJson('/api/m03/actions/manual-save',{ method: 'POST', ...body(currentDraft) });
      if (!mounted.current) return;
      confirmWrite(record(value) && value.ok === true && typeof value.row_id === 'string' && /^[1-9]\d*$/.test(value.row_id) && Number.isSafeInteger(Number(value.row_id)) && typeof value.message === 'string', '保存结果待核实，请重读列表核对，勿重复新增。'); saved = true;
      const id = record(value) ? Number(value.row_id) : 0; cancelDraft();
      const text = receipt(value);
      setFilters(f => ({ ...f, period: currentDraft.doc_date.slice(0,7), category: '', approval: '', paid: '', link: '', projects: f.projects.length && !f.projects.includes(Number(currentDraft.ownership_id)) ? [...f.projects,Number(currentDraft.ownership_id)] : f.projects })); setSearch('');pendingFocus.current=id;setFocusId(id);
      await refresh();
      announce(text);
    } catch (failure) { if (!mounted.current) return; const unknown = !saved && uncertainWrite(failure); setDraftUncertain(unknown); setDraftChecked(false); setError(`${saved ? '已保存，但列表尚待重读核对，勿重复新增。' : unknown ? '保存结果待核实，草稿已保留；勿重复新增。' : '保存失败，草稿已保留。'}${failure instanceof Error ? failure.message : '请重试。'}`); }
    finally { lock.current=false;setBusy(false); }
  }
  function draftCell(_row: NoticeRow, field: keyof Draft, label: string) { return <DraftField key={`${draftRef.current?.row_id || 'new'}:${field}`} draft={draftRef.current!} field={field} label={label} projects={projects.data ?? []} />; }
  useEffect(() => { if (focusId && pendingFocus.current === focusId && active && !query.isFetching) requestAnimationFrame(() => { const node=api.current?.getRowNode(String(focusId));if(node){api.current?.ensureNodeVisible(node,'middle');pendingFocus.current=0;} }); }, [focusId,shown,query.isFetching,active]);
  async function action(path: string, payload: unknown, clear = false): Promise<boolean> {
    if (actionsUnavailable || lock.current) return false;
    lock.current = true; setBusy(true); setError(''); setWarning(''); message.destroy('notice-success'); let saved = false;
    try {
      const value = await requestJson(path, { method: 'POST', ...body(payload) }); saved = true;
      if (!mounted.current) return false;
      const text = receipt(value), attention = record(value) && typeof value.warning === 'string' ? value.warning : '';
      if (clear) clearSelection(); await refresh();
      if(attention)announce(attention,true);
      else if(path!=='/api/m03/actions/stat'&&path!=='/api/m03/actions/manual-save')announce(text);
      return true;
    } catch (failure) { if (mounted.current) setError(`${saved ? '操作已完成，但读取失败；请重读核对，勿重复操作。' : ''}${failure instanceof Error ? failure.message : '操作未完成，请重试。'}`); return saved; }
    finally { lock.current = false; if (mounted.current) setBusy(false); }
  }
  function startPrint(mode: 'print'|'pdf') {
    if (actionsUnavailable || printLock.current || !picked.size || draft) return;
    const grid = api.current;
    const orderedRows = noticePrintRows(selected, pasteOrder, grid?.isDestroyed() ? null : grid);
    printLock.current = true;
    const row = orderedRows[0];
    const originalPick = row && picked.get(row.notice_id);
    const single = mode === 'print' && picked.size === 1 && orderedRows.length === 1 && row && originalPick
      ? {noticeId: row.notice_id, originalPick} : undefined;
    const hiddenIds = new Set(needle ? scope.filter(item => picked.has(item.notice_id) && !shownIds.has(item.notice_id)).map(item => item.notice_id) : []);
    setPrint({mode, rows: orderedRows, hiddenIds, ...(single ? {single} : {})});
  }
  function pick(id: number, checked: boolean) {
    setPicked(old => {
      if (old.has(id) === checked) return old;
      const next = new Map(old);
      if (checked) next.set(id, Symbol());
      else next.delete(id);
      return next;
    });
  }
  function chooseAll(checked: boolean) {
    if (searchBusy) return;
    setPicked(old => {
      const next = new Map(old);
      for (const {notice_id: id} of shown.filter(selectable)) {
        if (checked && !next.has(id)) next.set(id, Symbol());
        else if (!checked) next.delete(id);
      }
      return next.size === old.size ? old : next;
    });
  }
  const current = useRef<RenderState>(null!); current.current = { viewFlows: setFlowNotice, unavailable, searchBusy, shown, picked, action, pick, chooseAll, draft, begin, saveDraft, cancelDraft, open: (kind, row) => setMaintenance(kind === 'ownership'
    ? { kind, document: { source: 'notice', number: row.bill_no, name: row.bill_name, project: row.project_name, noticeId: row.notice_id } }
    : { kind, row }), payOverrides, payDrafts:payDrafts.current, editPay, setPay, draftCell, openLedger: path => {void navigate(path);} };
  const amounts = useRef(amountControls);
  amounts.current = amountControls;
  const appliedNotices = useRef(publishedNotices);
  useLayoutEffect(() => {
    const grid = api.current;
    const previous = appliedNotices.current;
    appliedNotices.current = publishedNotices;
    if (!grid || grid.isDestroyed() || previous === publishedNotices) return;
    const rowNodes = grid.getRenderedNodes().filter(({data}) => data &&
      previous.get(data.notice_id)?.is_overpaid !== publishedNotices.get(data.notice_id)?.is_overpaid);
    if (rowNodes.length) grid.refreshCells({columns: ['amount_paid'], rowNodes, force: true});
  }, [publishedNotices]);
  const [categoryEditor, setCategoryEditor] = useState<CategoryEditor | null>(null);
  const categoryRow = categoryEditor && publishedNotices.get(categoryEditor.id);
  useEffect(() => {
    if (!categoryEditor) return;
    const close = () => setCategoryEditor(editor => editor === categoryEditor ? null : editor);
    if (categoryEditor.signal.aborted || unavailable || !categoryRow || !live(categoryRow) || isDraftRow(categoryRow, draft)) {
      close();
      return;
    }
    categoryEditor.signal.addEventListener('abort', close, {once: true});
    return () => categoryEditor.signal.removeEventListener('abort', close);
  }, [categoryEditor, categoryRow, unavailable, draft]);
  const refreshed = useRef<{
    grid: GridApi<NoticeRow>; rows: NoticeRow[]; draft: Draft | null;
    unavailable: boolean; canAdjust: boolean; picked: PickedNotices;
  } | null>(null);
  useEffect(() => {
    const grid = api.current, root = gridRoot.current;
    if (!active || !grid || !root) { refreshed.current = null; return; }
    const refresh = () => {
      if (grid.isDestroyed()) return;
      const prior = refreshed.current;
      if (prior?.grid === grid && prior.rows === sourceRows && prior.draft === draft &&
          prior.unavailable === unavailable && prior.canAdjust === canAdjust) {
        const rowNodes = grid.getRenderedNodes().filter(node => node.data && prior.picked.has(node.data.notice_id) !== picked.has(node.data.notice_id));
        if (rowNodes.length) grid.refreshCells({ columns: ['pick'], rowNodes, force: true });
      } else {
        grid.refreshCells({ columns: ['pick', 'project_display', 'category_label', 'jc_supplier', 'actions', 'pay_amount'], force: true });
        if (prior?.draft !== draft) {
          const rowNodes = grid.getRenderedNodes().filter(({data: row}) => isDraftRow(row, prior?.draft ?? null) || isDraftRow(row, draft));
          if (rowNodes.length) grid.refreshCells({rowNodes, force: true});
        }
      }
      refreshed.current = { grid, rows: sourceRows, draft, unavailable, canAdjust, picked };
    };
    const editor = root.contains(document.activeElement) && document.activeElement?.matches('input:not([type="checkbox"]),select,textarea') ? document.activeElement : null;
    if (!editor) { refresh(); return; }
    let frame = 0;
    const released = () => { frame = requestAnimationFrame(refresh); };
    editor.addEventListener('blur', released, {once: true});
    return () => { cancelAnimationFrame(frame); editor.removeEventListener('blur', released); };
  }, [active, picked, sourceRows, unavailable, canAdjust, draft]);
  useEffect(() => {
    if (!statisticsEditor || active && !blocked && !draft && statisticsRow && shownIds.has(statisticsRow.notice_id)) return;
    setStatisticsEditor(null);
  }, [active, blocked, draft, shownIds, statisticsEditor, statisticsRow]);
  const selectionColumn = useMemo<ColDef<NoticeRow>>(() => ({
    colId: 'pick', headerName: '', pinned: 'left', ...fixedWidth(36, scale), sortable: false,
    headerComponent: NoticeSelectionHeader,
    cellRenderer: noticeCell((gui, {data: row, node}) => {
      if (!row) return;
      const state = current.current;
      if (isDraftRow(row, state.draft)) {
        const tag = noticeElement(gui, 'span');
        tag.className = 'notice-tag';
        tag.textContent = '草稿';
      } else if (!node.rowPinned) {
        const button = noticeElement(gui, 'button');
        button.type = 'button';
        button.className = 'notice-pick-box';
        button.setAttribute('role', 'checkbox');
        button.setAttribute('aria-label', `勾选${row.bill_no}`);
        button.setAttribute('aria-checked', String(state.picked.has(row.notice_id)));
        button.disabled = state.unavailable || !selectable(row);
        button.onkeydown = event => { if (event.key === ' ' || event.key === 'Enter') event.stopPropagation(); };
        button.onclick = () => current.current.pick(row.notice_id, !current.current.picked.has(row.notice_id));
      }
    }),
  }), [scale]);
  const baseColumns = useMemo<ColDef<NoticeRow>[]>(() => ([
    selectionColumn,
    { field: 'doc_date', headerName: '单据日期', pinned: 'left', wrapText: false,
      ...contentColumn('bounded', undefined, measure => measure.text('0000-00-00', { size: 12, tabular: true }) + measure.px(16)) },
    { field: 'bill_no', tooltipField: 'bill_no', headerName: '单据编码', pinned: 'left', wrapText: false,
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => pinned ? measure.text('合计', { weight: 600 }) : measure.text(row.bill_no) + (row.is_manual ? measure.px(20) + 2 : 0)) },
    { field: 'project_display', headerName: '付款项目',
      ...contentColumn<NoticeRow>('demand', (row, measure, pinned) => pinned ? 0 : row.ownership_id ? measure.text(row.project_display) : noticeButtonWidth(['待指定归属'], measure)),
      cellRenderer: noticeCell((gui, {data: row, node}) => {
        if (!row || node.rowPinned) return;
        if (row.ownership_id) {
          syncEllipsisSpan(noticeElement(gui, 'span'), {text:row.project_display, fullText:row.project_name || row.project_display});
        } else {
          syncNativeButton(noticeElement(gui, 'button'), {text:'待指定归属', className:'project-link', disabled:current.current.unavailable,
            onClick: () => current.current.open('ownership', row)});
        }
      }) },
    { field: 'category_label', headerName: '分类', wrapText: true,
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => {
        const label = pinned ? '' : archiveLabel(row);
        if (!label) return 0;
        const hint = revocationHint(row);
        return noticeTagWidth(label, measure) + (hint ? noticeTagWidth(hint, measure) : 0);
      }, measure => Math.max(...Object.values(categories).map(label => noticeTagWidth(label, measure))) + measure.px(28)),
      cellRenderer: noticeCategoryCell(() => current.current, setCategoryEditor) },
    ...(['bill_name','biz_type','payee','jc_supplier','input_by'] as const).map((key, index): ColDef<NoticeRow> => ({ field: key, headerName: ['单据名称','业务类型','收款单位','集采实际供应商','录入人'][index]!,
      ...(key === 'jc_supplier' ? contentColumn<NoticeRow>('demand', (row, measure, pinned) => {
        if (pinned || (row.category !== 'jc' || row.is_excluded || row.is_revoked) && !row.has_link) return measure.text('—');
        return measure.text(row.jc_supplier || '选择供应商与合同', { size: 12 }) + measure.text(row.has_link ? '已关联合同' : '未关联合同', { size: 12 }) + measure.px(18) + 2;
      }) : contentColumn(key==='biz_type'||key==='input_by' ? 'bounded' : 'demand')),
      ...(key === 'jc_supplier' ? { cellRenderer: noticeCell((gui, {data: row, node}) => {
        if (!row || node.rowPinned || ((row.category !== 'jc' || row.is_excluded || row.is_revoked) && !row.has_link)) {
          if (gui.textContent !== '—') gui.textContent = '—';
          return;
        }
        if (gui.firstChild instanceof Text) gui.firstChild.remove();
        const text = row.jc_supplier || '选择供应商与合同';
        const button = syncNativeButton(noticeElement(gui, 'button'), {
          text, className:'notice-association-trigger', ariaLabel:`${row.bill_no}供应商与合同关联`,
          dataAttrs:{'contract-notice':row.notice_id}, disabled:current.current.unavailable,
          onClick: () => current.current.open('link',row),
        });
        if (button.firstElementChild instanceof HTMLSpanElement) syncEllipsisSpan(button.firstElementChild, {text});
        noticeElement(button, 'small', 1).textContent = row.has_link ? '已关联合同' : '未关联合同';
      }) } : key === 'payee' ? {cellRenderer: NoticePayee} : key === 'bill_name' ? {cellRenderer: NoticeText} : {}) })),
    ...moneyKeys.map((key): ColDef<NoticeRow> => {
      const column: ColDef<NoticeRow> = { field: key, headerName: amountNames[key], ...noticeAmountWidth(key),
        cellClass: 'money', comparator: compareAmounts, valueFormatter: ({value}) => value == null ? '' : money(String(value)) };
      if (key === 'amount_paid') return {...column, cellRenderer: noticePaidCell(() => amounts.current.published)};
      if (key === 'amount_approved') return {...column, cellRendererSelector: ({data, node}) =>
        data && !node.rowPinned ? { component: NoticeApprovedAmount } : undefined};
      if (key === 'pay_amount') {
        const component = noticePayCell(() => current.current);
        return {...column, cellRendererSelector: ({data, node}) =>
          data && !node.rowPinned && !data.is_excluded && !data.is_revoked ? {component} : undefined};
      }
      return {...column, hide: !statisticsVisible};
    }),
    { field: 'approve_status', headerName: '审批状态',
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => pinned ? 0 : noticeTagWidth(row.approve_status || '—', measure)),
      cellRenderer: NoticeStatus('已批') },
    { field: 'pay_status', headerName: '付款状态',
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => pinned ? 0 : noticeTagWidth(row.pay_status || '—', measure)),
      cellRenderer: NoticeStatus('已付清') },
    { colId: 'actions', headerName: '操作', sortable: false,
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => {
        if (pinned) return 0;
        const labels = [...(row.has_any_flow ? ['查看流水'] : []), ...(cents(row.amount_paid) > 0n ? ['撤销付款'] : []),
          ...(row.is_manual ? ['编辑', '删除'] : []), ...(!row.is_excluded && !row.is_revoked ? [adjustStatistics] : [])];
        return noticeButtonWidth(labels, measure) + (row.is_manual ? noticeTagWidth('手动', measure) + 4 : 0);
      }, measure => noticeButtonWidth(['保存', '取消'], measure)),
      cellRenderer: noticeCell((gui, {data: row, node}) => {
        if (!row || node.rowPinned) return;
        const wrap = noticeElement(gui, 'div');
        wrap.className = 'notice-row-actions';
        const state = current.current, disabled = state.unavailable || Boolean(state.draft);
        let index = 0;
        if (row.has_any_flow) syncNativeButton(noticeElement(wrap, 'button', index++), {
          text:'查看流水', disabled:state.unavailable, onClick: () => current.current.viewFlows(row),
        });
        if (cents(row.amount_paid) > 0n) {
          const path = `/ledger?notice=${row.notice_id}`;
          const link = noticeElement(wrap, 'a', index++);
          link.className = 'row-button danger';
          link.href = `${ledgerHref}?notice=${row.notice_id}`;
          link.textContent = '撤销付款';
          link.onclick = event => {
            if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
            event.preventDefault();
            current.current.openLedger(path);
          };
        }
        if (row.is_manual) {
          const tag = noticeElement(wrap, 'span', index++);
          tag.className = 'notice-tag';
          tag.textContent = '手动';
          syncNativeButton(noticeElement(wrap, 'button', index++), {text:'编辑', disabled, onClick: () => current.current.begin(row)});
          syncNativeButton(noticeElement(wrap, 'button', index++), {text:'删除', disabled, danger:true, onClick: () => current.current.open('delete',row)});
        }
        if (!row.is_excluded && !row.is_revoked) {
          const button = syncNativeButton(noticeElement(wrap, 'button', index++), {
            text: adjustStatistics, ariaLabel: `${row.bill_no}${adjustStatistics}`, className: 'notice-statistics-action',
            disabled: !amounts.current.canAdjust, onClick: () => {
              if (amounts.current.canAdjust) amounts.current.toggleStatistics(row.notice_id, button);
            },
          });
          button.setAttribute('aria-haspopup', 'dialog');
        }
        while (wrap.children.length > index) wrap.lastElementChild?.remove();
      }) },
  ] as ColDef<NoticeRow>[]).map(column => {
    if (column.colId === 'pick') return column;
    const original = column.cellRendererSelector;
    return {...column, wrapText:false, wrapHeaderText:false, suppressAutoSize:true,
      cellRendererSelector: p => isDraftRow(p.data, current.current.draft) ? {component: DraftCell} : original?.(p)};
  }), [selectionColumn, compareAmounts, ledgerHref, statisticsVisible]);
  function DraftCell({data: row, colDef}: ICellRendererParams<NoticeRow>) {
    if (!row || !colDef || !isDraftRow(row, current.current.draft)) return null;
    if (colDef.colId === 'actions') return <div className="notice-row-actions">
      <Button htmlType="button" disabled={current.current.unavailable} onClick={() => void current.current.saveDraft()}>保存</Button>
      <Button htmlType="button" disabled={current.current.unavailable} onClick={current.current.cancelDraft}>取消</Button>
    </div>;
    const field = colDef.field && noticeDraftFields[colDef.field];
    return field ? current.current.draftCell(row, field, colDef.headerName ?? '') : '—';
  }
  const footer = useMemo(() => draft && !draft.row_id ? [{ notice_id: -2 } as NoticeRow,...summary] : summary, [draft,summary]);
  const presentation = useGridPresentation({table: 'notices', root: gridRoot, active: active && !blocked, rows: shown, totals: footer,
    columns: baseColumns, measurement: noticeMeasurement, rowId: noticeRowId, scale, contentWidths: { rows: sourceScope, totals: widthTotals, readableTextWidth: 205, fullRows: sourceScope },
    scope: JSON.stringify([filters,shown === scope ? '' : needle,pasteScope]), identity: `${me?.account ?? ''}:${[...filters.projects].sort().join(',')}`});
  useLayoutEffect(() => {
    if (!searchBusy || !presentation.visible) return;
    const rows = gridRoot.current?.querySelector<HTMLElement>('.ag-grid-scrolling-rows');
    if (!rows) return;
    rows.inert = true;
    return () => { rows.inert = false; };
  }, [searchBusy, presentation.visible, placeheld]);
  useEffect(() => { if (presentation.state === 'ready' && pendingFocus.current) { const node = api.current?.getRowNode(String(pendingFocus.current)); if (node) { api.current?.ensureNodeVisible(node, 'middle'); pendingFocus.current = 0; } } }, [presentation.state,shown]);
  const postSortRows = useMemo(() => ({nodes}: PostSortRowsParams<NoticeRow>) => {
    prioritizeNoticeRows(nodes, pasteOrder, node => node.data?.notice_id);
  }, [pasteOrder]);
  const gridOptions = useMemo<AgGridReactProps<NoticeRow>>(() => ({
    theme: gridTheme, defaultColDef: defaultColumn, rowBuffer: 0, suppressColumnVirtualisation: true,
    alwaysShowVerticalScroll: true,
    enableCellTextSelection: true, ensureDomOrder: true, suppressScrollOnNewData: true, animateRows: false,
    getRowId: p => String(p.data.notice_id),
    getRowClass: p => p.data?.notice_id === focusId ? 'notice-focused' : '',
    onGridReady: e => { api.current = e.api; }, postSortRows,
    onVirtualRowRemoved: e => setStatisticsEditor(current => current?.id === e.data?.notice_id ? null : current),
    overlayNoRowsTemplate: '当前筛选条件下没有付款通知书，请调整条件或从 i8 抓取。',
  }), [focusId, postSortRows]);
  async function exportExcel() {
    if (actionsUnavailable || !shown.length || exportLock.current) return;
    const ids = new Set<number>();
    const grid = api.current;
    if (grid && !grid.isDestroyed()) grid.forEachNodeAfterFilterAndSort(({ data }) => {
      if (data && shownIds.has(data.notice_id)) ids.add(data.notice_id);
    });
    for (const row of shown) ids.add(row.notice_id);
    exportLock.current = true; setExporting(true); setExportError('');
    try {
      const value = await requestJson('/api/m03/notices/export', { method: 'POST', ...body({ ids: [...ids] }) });
      if (!mounted.current) return;
      if (!record(value) || typeof value.filename !== 'string' || typeof value.content_b64 !== 'string' || !Number.isSafeInteger(value.rows)) {
        throw new ApiError('导出结果不完整，请重试。');
      }
      saveBlob(new Blob([decodeBase64(value.content_b64)], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), value.filename);
      announce(`已导出 ${value.rows} 条通知书。`);
    } catch (failure) {
      if (mounted.current) setExportError(failure instanceof Error ? failure.message : '导出失败，请重试。');
    } finally {
      exportLock.current = false;
      if (mounted.current) setExporting(false);
    }
  }
  return <NoticeSelectionContext.Provider value={current.current}><div className="notices-page page-shell page-shell--fill" data-page-layout="fill" ref={pageRoot}>
    <section className="wb-surface notice-card page-fill-card">
      <div className="notice-selection" data-page-chrome role="status">
        <span>已勾选 <b>{picked.size}</b> 行</span>
        <span>审批金额 <b>{selectedAmounts.approved}</b> 元</span>
        <span>本次应付 <b>{selectedAmounts.due}</b> 元</span>
        {hidden > 0 && <><span className="notice-tag rule">当前列表外 {hidden} 条</span><span>{hiddenHint}</span></>}
        {picked.size > 0 && <Button htmlType="button" onClick={clearSelection}>清空勾选</Button>}
        <div className="notice-selection-actions">
          <Button htmlType="button" disabled={actionsUnavailable || Boolean(print) || !picked.size || Boolean(draft)} onClick={() => startPrint('print')}>批量打印</Button>
          <Button htmlType="button" disabled={actionsUnavailable || Boolean(print) || !picked.size || Boolean(draft)} onClick={() => startPrint('pdf')}>导出 PDF</Button>
          <Button htmlType="button" disabled={blocked || !active || Boolean(print) || !printOwner || Boolean(draft)} onClick={() => void recoverPrint()}>查看打印批次</Button>
          <Button htmlType="button" disabled={unavailable} onClick={() => setPrinterOpen(true)}>打印机设置</Button>
          <Button htmlType="button" type="primary" className="notice-pay-action" disabled={batchUnavailable || !selectedPay.length || Boolean(draft)} title={batchReason} onClick={openPayment}>付款{selectedPay.length ? `（${selectedPay.length} 条）` : ''}</Button>
        </div>
      </div>
      {payError && <p className="notice" role="alert">{payError}</p>}
      <div className="notice-tools wb-toolbar" data-page-chrome>
        <div className="notice-batch" role="group" aria-label="已勾选通知书的批量处理">
          <div className="notice-batch-group" role="group" aria-label="批量改分类">
            <span>批量改分类</span>
            {Object.entries(categories).map(([key, label]) => <Button htmlType="button" key={key} disabled={batchUnavailable} title={batchReason} onClick={() => { if (!hidden) void action('/api/m03/actions/category', { ids: [...picked.keys()], category: key }); }}>{label}</Button>)}
          </div>
          <div className="notice-batch-group" role="group" aria-label="剔除与恢复">
            <Button htmlType="button" danger disabled={batchUnavailable} title={batchReason || undefined} onClick={() => { if (!hidden) void action('/api/m03/actions/exclude', { ids: [...picked.keys()] }, true); }}>批量剔除</Button>
            <Button htmlType="button" disabled={batchUnavailable} title={batchReason || undefined} onClick={() => { if (!hidden) void action('/api/m03/actions/restore', { ids: [...picked.keys()] }, true); }}>恢复剔除</Button>
          </div>
        </div>
        <div className="notice-toolbar">
          <Button htmlType="button" disabled={unavailable} onClick={() => setFetchOpen(true)}>抓取 i8</Button>
          <Button htmlType="button" disabled={actionsUnavailable || !shown.some(r => live(r) && r.category === 'jc' && !r.has_link)} onClick={() => setAutoIds(shown.filter(r => live(r) && r.category === 'jc' && !r.has_link).map(r => r.notice_id))}>批量关联集采合同</Button>
          <Button type="primary" htmlType="button" disabled={unavailable || Boolean(draft)} onClick={() => begin()}>手动新增</Button>
          <Button htmlType="button" loading={exporting} disabled={actionsUnavailable || !shown.length} onClick={() => void exportExcel()}>导出 Excel</Button>
          <Button htmlType="button" type="text" className="notice-statistics-toggle" role="switch" aria-checked={statisticsVisible}
            disabled={Boolean(draft)} onClick={() => setShowStatistics(visible => !visible)}>显示统计列</Button>
        </div>
      </div>
      <div className="notice-filters wb-toolbar" data-page-chrome><div className="time-picker-field"><span>单据时间</span><TimePicker singleEntry label="单据时间" value={filters.period} modes={['月','跨月','年','全部']} onChange={period => setFilters(f => ({ ...f, period }))} /></div>
      <div className="notice-project"><span>项目</span><ProjectPicker projects={projects.data ?? []} selected={filters.projects} pick={projects => setFilters(f => ({ ...f, projects }))} multiple emptyLabel="全部项目" label="项目筛选" disabled={projects.isPending || projects.isError} /></div>
      <label>分类<Select aria-label="通知书分类" disabled={false} value={filters.category} onChange={value=>setFilters(f=>({...f,category:value, link: ''}))} options={[{value:'',label:'全部'},...Object.entries(categories).map(([value,label])=>({value,label})),{value:'exclude',label:'剔除'}]}/></label><label>合同关联（集采）<Select aria-label="合同关联" disabled={!['','jc'].includes(filters.category)} value={filters.link} onChange={value=>setFilters(f=>({...f,link:value}))} options={[{value:'',label:'全部'},{value:'no',label:'未关联'},{value:'yes',label:'已关联'}]}/></label>
      <label>审批状态<Select aria-label="审批状态" disabled={filters.category === 'exclude'} value={filters.approval} onChange={value=>setFilters(f=>({...f,approval:value}))} options={[{value:'',label:'全部'},...['已批','未批'].map(value=>({value,label:value}))]}/></label><label>付款状态<Select aria-label="付款状态" disabled={filters.category === 'exclude'} value={filters.paid} onChange={value=>setFilters(f=>({...f,paid:value}))} options={[{value:'',label:'全部'},...['已付清','未付清'].map(value=>({value,label:value}))]}/></label>
      {filters.pending && <span className="notice-pending-chip">只看{filters.pending === 'ownership' ? '待指定归属' : '撤单有牵涉'}<Button htmlType="button" aria-label="清除待办筛选" onClick={() => setFilters(f => ({ ...f, pending: '' }))}>×</Button></span>}
      <div className="notice-filter-search">
        <label className="notice-search-field">搜索<Input aria-label="通知书搜索" type="search" allowClear placeholder="搜索各列内容" {...searchInput} /></label>
        <div className="notice-filter-buttons">
          <Button htmlType="button" onClick={() => { setFilters(defaults()); setSearch(''); setPasteScope(null); }}>重置</Button>
          <Button htmlType="button" disabled={unavailable || Boolean(draft)} onClick={() => setPasteOpen(true)}>粘贴单据号勾选</Button>
        </div>
      </div>
      </div>
      {exportError && <p className="notice notice-export-error" role="alert">Excel 导出失败。{exportError}</p>}
      <DialogPresence>{pasteOpen && <NoticePaste blocked={blocked || !active} close={() => setPasteOpen(false)} read={async () => { const latest = await query.refetch({ throwOnError: true }); return latest.data!; }} apply={ids => { setPasteScope(null); setFilters({ ...defaults(), paid: '' }); setSearch(''); setSelection({picked: new Map(ids.map(id => [id, Symbol()])), pasteOrder: new Set(ids)}); requestAnimationFrame(() => api.current?.ensureIndexVisible(0, 'top')); }} process={ids => { clearSelection(); setPasteScope(ids); setFilters({ ...defaults(), paid: '', category: 'exclude' }); setSearch(''); }} />}</DialogPresence>
      {pasteScope && <p className="notice-feedback">仅显示本次已剔除或撤单单据<Button htmlType="button" onClick={() => setPasteScope(null)}>清除此筛选</Button></p>}
      {warning && <p className="notice" role="alert">{warning}<Button htmlType="button" disabled={busy} onClick={() => void refresh().then(() => setWarning('')).catch(e => setError(e.message))}>重读核对</Button></p>}{error && <p className="notice" role="alert">{error}<Button htmlType="button" disabled={busy} onClick={() => void refresh().then(() => setError('')).catch(e => setError(e.message))}>重读核对</Button></p>}
      {cellError && <p className="notice" role="alert">{cellError}</p>}
      {cellSaves.uncertain && <div className="notice-feedback"><Button disabled={blocked || cellSaves.busy} onClick={() => void cellSaves.reread('')}>重读核对金额</Button><Button disabled={blocked || cellSaves.busy || !cellSaves.verified} onClick={() => cellSaves.confirm()}>已核对，继续编辑</Button></div>}
      {cellSaves.uncertain && cellSaves.readback.map(item=><p key={item.key} className="notice" role="status">{item.bill}，{item.field}：当前输入 {item.input}，系统 {item.actual}{item.submitted !== null && `，本次提交 ${item.submitted}`}</p>)}
      <ReadStatusLane phase={readState} announce="正在读取付款通知书…" className="notice-read-status">{noticeId > 0 && !linkedNotice && query.isSuccess && !query.isFetching && <p role="status">当前通知书列表中未找到这张单据。</p>}{(readState === 'error' || readState === 'stale') && <ReadFailure read={query} retained={readState === 'stale' ? '列表更新失败，保留上次结果。' : undefined} />}{projects.isError && <ReadFailure read={projects} label="项目清单" retained="项目清单更新未成功，保留上次结果。" />}</ReadStatusLane>
      <FirstReadRegion className="page-fill-stage"
        phase={readState === 'error' ? 'error' : placeheld ? 'pending' : 'content'}
        placeholder={<div className="notice-read-reserve read-reserve"><ReadPlaceholder rows={8} quiet={readState === 'error'} /></div>}>
        {!placeheld &&
          <NoticeDraftDisabled.Provider value={busy || blocked}>
            <NoticeAmounts.Provider value={amountControls}>
              <PreparedGrid presentation={presentation} className="notice-grid page-fill-stage grid-single-line"
                role="region" aria-label="付款通知书列表" grid={gridOptions} />
            </NoticeAmounts.Provider>
          </NoticeDraftDisabled.Provider>}
      </FirstReadRegion>
      {statisticsEditor && statisticsRow && active && !blocked && !draft && <NoticeStatistics key={statisticsEditor.id}
        row={statisticsRow} trigger={statisticsEditor.trigger} cells={cellSaves.cells}
        close={() => setStatisticsEditor(current => current === statisticsEditor ? null : current)} />}
      {categoryEditor && categoryRow && !categoryEditor.signal.aborted && !unavailable && live(categoryRow) && !isDraftRow(categoryRow, draft) &&
        createPortal(<Select autoFocus defaultOpen={categoryEditor.open} className="notice-category-select"
          aria-label={`${categoryRow.bill_no}分类`} value={categoryRow.category}
          onBlur={() => setCategoryEditor(editor => editor === categoryEditor ? null : editor)}
          onChange={value => void current.current.action('/api/m03/actions/category', {ids:[categoryRow.notice_id], category:value})}
          options={categoryOptions} popupMatchSelectWidth={false}
          labelRender={option => <EnumTag kind="category" value={String(option.label)}/>} />, categoryEditor.host)}
      {draftUncertain && <p role="alert" className="notice">新增结果待核实。<Button disabled={blocked || busy} onClick={() => { setBusy(true); void refresh().then(() => setDraftChecked(true)).catch(failure => setError(failure instanceof Error ? failure.message : '重读失败，请重试。')).finally(() => setBusy(false)); }}>重读核对新增结果</Button><Button disabled={blocked || busy || !draftChecked} onClick={cancelDraft}>已核对，关闭草稿</Button></p>}
      {draft && <p role="status" className="notice-feedback">{draft.row_id ? `正在编辑 ${draft.bill_no}` : '新增草稿位于表尾'}，尚未保存，返回本页可继续填写。<Button htmlType="button" disabled={unavailable} onClick={() => void saveDraft()}>保存草稿</Button><Button htmlType="button" disabled={unavailable} onClick={cancelDraft}>取消草稿</Button></p>}
      <OwnershipPending blocked={blocked || !active} disabled={unavailable} open={document => { if (!unavailable) setMaintenance({ kind: 'ownership', document }); }} />
      <DialogPresence>{autoIds && <AutoLinkDialog ids={autoIds} blocked={blocked || !active} close={() => setAutoIds(null)}
        refresh={async () => { await refresh(); }} announce={announce} openManualLink={openManualLink} />}</DialogPresence>
      <DialogPresence>{maintenance?.kind === 'link' ? <ContractDialog row={maintenance.row} blocked={blocked || !active} close={() => { const id=maintenance.row.notice_id; setMaintenance(null); requestAnimationFrame(() => gridRoot.current?.querySelector<HTMLButtonElement>(`[data-contract-notice="${id}"]`)?.focus({preventScroll:true})); }} refresh={()=>refresh()} announce={announce} />
        : maintenance?.kind === 'ownership' ? <OwnershipDialog document={maintenance.document} blocked={blocked || !active} close={() => setMaintenance(null)} refresh={() => refresh('ownership')} announce={announce} />
        : maintenance && <NoticeDeleteDialog row={maintenance.row} blocked={blocked || !active} close={() => setMaintenance(null)} refresh={() => refresh()} announce={announce} />}</DialogPresence>
    </section>
    <DialogPresence>{print && <NoticePrint key={printOwner} rows={print.resumed ? (query.data ?? print.rows) : print.rows} hiddenIds={print.hiddenIds} scale={scale} mode={print.mode} owner={printOwner} resumed={print.resumed} blocked={blocked || !active}
      printSelection={{
        start: batchId => { if (print.single) pendingPrintSelections.current.set(batchId, print.single); },
        observe: observePrintBatch,
        pending: batchId => mounted.current && pendingPrintSelections.current.has(batchId),
      }} close={()=>{printLock.current=false;setPrint(null);}} />}</DialogPresence>
    <DialogPresence>{flowNotice && <NoticeFlows notice={flowNotice} scale={scale} blocked={blocked || !active} close={()=>setFlowNotice(null)} />}</DialogPresence>
    <DialogPresence>{printerOpen && <PrinterSettings blocked={blocked || !active} close={()=>setPrinterOpen(false)} />}</DialogPresence>
    <DialogPresence>{payIds && <NoticePayment projects={projects.data ?? []} ids={payIds} overrides={payOverrides} blocked={blocked || !active} remove={id => { pick(id,false);setPayIds(ids => ids?.filter(x => x !== id) ?? null); }} close={() => setPayIds(null)} paid={paid} refresh={async()=>{await refresh();}} announce={announce} />}</DialogPresence>
    <DialogPresence>{fetchOpen && <NoticeFetch me={me} blocked={blocked || !active} close={() => setFetchOpen(false)} />}</DialogPresence>
  </div></NoticeSelectionContext.Provider>;
}
