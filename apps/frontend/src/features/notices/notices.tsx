import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useHref, useNavigate, useSearchParams } from 'react-router';
import type { UseQueryResult } from '@tanstack/react-query';
import type { AgGridReactProps } from 'ag-grid-react';
import type { GridApi, PostSortRowsParams } from 'ag-grid-community';
import Button from 'antd/es/button';
import Select from 'antd/es/select';
import { projectLabel } from '@/shared/api/api';
import type { Identity, Project } from '@/shared/api/api';
import { useAmountComparator } from '@/shared/api/use-amount-comparator';
import { gridTheme } from '@/shared/grid/grid';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { searchWithinRows, useGridSearch } from '@/shared/grid/grid-search';
import { EnumTag } from '@/shared/ui/enum-tag';
import { OwnershipPending } from '@/shared/ui/ownership';
import { FirstReadRegion, ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';
import { archiveLabel, live, money, moneyKeys, prioritizeNoticeRows, searchKey, selectable, total } from './notices-api';
import type { NoticeRow } from './notices-api';
import { useNoticeCellSaves } from './notice-cell-save';
import { DraftField, NoticeDraftDisabled } from './notice-maintenance';
import type { Draft } from './notice-maintenance';
import { paymentValue } from './notice-payment';
import type { PayOverride } from './notice-payment';
import { NoticeStatistics } from './notice-statistics';
import { NoticeMaintenanceDialogs, NoticePasteModal, NoticeWorkspaceDialogs } from './notice-dialogs';
import {
  categoryOptions, defaultNoticeColumn, NoticeAmounts, noticeMeasurement, noticeRowId,
  NoticeSelectionContext, noticeSummary, noticeTotalSamples, useNoticeColumns, useNoticeGridSync,
} from './notice-grid-columns';
import { NoticeToolbar } from './notice-toolbar';
import { defaultNoticeFilters, isDraftRow, scopeHit } from './notice-types';
import type { CategoryEditor, NoticeDialogState, NoticeRenderState, PickedNotices, StatisticsEditor } from './notice-types';
import { useNoticeActions } from './use-notice-actions';

export function NoticesPage({ me, blocked, active, query, projects }: {
  me: Identity | null; blocked: boolean; active: boolean;
  query: UseQueryResult<NoticeRow[]>; projects: UseQueryResult<Project[]>;
}) {
  const api = useRef<GridApi<NoticeRow> | null>(null);
  const gridRoot = useRef<HTMLDivElement>(null);
  const pageRoot = useRef<HTMLDivElement>(null);
  const lock = useRef(false);
  const mounted = useRef(true);
  const [filters, setFilters] = useState(defaultNoticeFilters);
  const [{ picked, pasteOrder }, setSelection] = useState(() => ({ picked: new Map<number, symbol>(), pasteOrder: new Set<number>() }));
  const [busy, setBusy] = useState(false);
  const [warning, setWarning] = useState('');
  const [error, setError] = useState('');
  const [fetchOpen, setFetchOpen] = useState(false);
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteScope, setPasteScope] = useState<number[] | null>(null);
  const [flowNotice, setFlowNotice] = useState<NoticeRow | null>(null);
  const [printerOpen, setPrinterOpen] = useState(false);
  const [payIds, setPayIds] = useState<number[] | null>(null);
  const [payOverrides, setPayOverrides] = useState<Record<number, PayOverride>>({});
  const payDrafts = useRef<Record<number, PayOverride>>({});
  const [payError, setPayError] = useState('');
  const [autoIds, setAutoIds] = useState<number[] | null>(null);
  const draftRef = useRef<Draft | null>(null);
  const pendingFocus = useRef(0);
  const [draftUncertain, setDraftUncertain] = useState(false);
  const [draftChecked, setDraftChecked] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [maintenance, setMaintenance] = useState<NoticeDialogState | null>(null);
  const [focusId, setFocusId] = useState(0);
  const [showStatistics, setShowStatistics] = useState(false);
  const [statisticsEditor, setStatisticsEditor] = useState<StatisticsEditor | null>(null);
  const [categoryEditor, setCategoryEditor] = useState<CategoryEditor | null>(null);
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const ledgerHref = useHref('/ledger');
  const { applied: search, pending: searchBusy, input: searchInput, reset: setSearch } = useGridSearch(active && !blocked);

  function clearSelection() {
    setSelection(old => ({ picked: new Map(), pasteOrder: old.pasteOrder.size ? new Set() : old.pasteOrder }));
  }
  function setPicked(update: (picked: PickedNotices) => PickedNotices) {
    setSelection(old => {
      const next = update(old.picked);
      if (next === old.picked) return old;
      let order = old.pasteOrder;
      for (const id of old.pasteOrder) {
        if (next.has(id)) continue;
        if (order === old.pasteOrder) order = new Set(old.pasteOrder);
        order.delete(id);
      }
      return { picked: next, pasteOrder: order };
    });
  }
  function editPay(row: NoticeRow, value: string | null) {
    if (value === null) delete payDrafts.current[row.notice_id];
    else payDrafts.current[row.notice_id] = { value, basis: `${row.amount_approved}:${row.amount_paid}` };
    setPayError('');
  }
  function setPay(row: NoticeRow, value: string) {
    setPayOverrides(old => ({ ...old, [row.notice_id]: { value, basis: `${row.amount_approved}:${row.amount_paid}` } }));
  }
  function paid(ids: number[]) {
    setPayOverrides(old => Object.fromEntries(Object.entries(old).filter(([id]) => !ids.includes(Number(id)))));
    clearSelection();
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
      for (const { notice_id: id } of shown.filter(selectable)) {
        if (checked && !next.has(id)) next.set(id, Symbol());
        else if (!checked) next.delete(id);
      }
      return next.size === old.size ? old : next;
    });
  }

  useEffect(() => {
    const listener = (event: Event) => {
      const id = Number((event as CustomEvent<number>).detail);
      delete payDrafts.current[id];
      setPayOverrides(old => Object.fromEntries(Object.entries(old).filter(([key]) => Number(key) !== id)));
    };
    window.addEventListener('payment-revoked', listener);
    return () => window.removeEventListener('payment-revoked', listener);
  }, []);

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
      setFilters({ ...defaultNoticeFilters(), paid: '', category: linkedNotice && !live(linkedNotice) ? 'exclude' : '' });
      setSearch('');
      setPasteScope(null);
    }
  }, [noticeId, linkedNotice, query.isFetching, query.isSuccess, todo]);
  useEffect(() => {
    if (!active) return;
    const kind = params.get('todo');
    if (kind === 'jc') { setFilters({ ...defaultNoticeFilters(), category: 'jc', link: 'no' }); setSearch(''); setPasteScope(null); }
    else if (kind === 'ownership' || kind === 'void') { setFilters({ ...defaultNoticeFilters(), period: '全部', paid: '', pending: kind }); setSearch(''); setPasteScope(null); }
  }, [params.get('todo'), active]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (query.data) setPayOverrides(old => {
      const entries = Object.entries(old).filter(([id, item]) => query.data.some(row => row.notice_id === Number(id) && item.basis === `${row.amount_approved}:${row.amount_paid}`));
      return entries.length === Object.keys(old).length ? old : Object.fromEntries(entries);
    });
  }, [query.data]);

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
  const missingCount = useMemo(() => sourceRows.filter(row => live(row) && row.missing_in_i8).length, [sourceRows]);
  const onlyMissing = missingCount > 0 && filters.onlyMissing;
  const scopeRows = useMemo(() => (list: NoticeRow[]) => list.filter(row =>
    (!pasteScope || pasteScope.includes(row.notice_id))
    && (!onlyMissing || row.missing_in_i8) && scopeHit(row, filters)), [filters, pasteScope, onlyMissing]);
  const sourceScope = useMemo(() => scopeRows(sourceRows), [sourceRows, scopeRows]);
  const scope = useMemo(() => rows === sourceRows ? sourceScope : scopeRows(rows), [rows, sourceRows, sourceScope, scopeRows]);
  const needle = searchKey(search);
  const find = useMemo(() => searchWithinRows(scope, (row, q) => [
    row.doc_date, row.bill_no, row.project_display, row.project_name, row.category_label,
    row.bill_name, row.biz_type, row.payee, row.jc_supplier, row.input_by, row.approve_status,
    row.pay_status, archiveLabel(row), row.is_manual ? '手动' : '', row.is_overpaid ? '超付' : '', row.missing_in_i8 ? 'i8已消失' : '',
    row.category === 'jc' ? row.has_link ? '已关联 查看 / 更改关联' : '关联集采合同' : '',
    ...moneyKeys.map(key => row[key]),
  ].some(value => searchKey(value).includes(q))), [scope]);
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

  const actions = useNoticeActions({
    me, active, blocked, query, projects, api, pageRoot, mounted, lock,
    filters, setFilters, setSearch, picked, pasteOrder, setSelection, clearSelection,
    sourceRows, scope, shown, shownIds, needle, selected, selectedPay, searchBusy,
    payDrafts, setPayOverrides, setPayError, setPayIds,
    draftRef, setDraft, draftUncertain, setDraftUncertain, setDraftChecked,
    pendingFocus, setFocusId, setMaintenance, busy, setBusy, setWarning, setError,
  });

  const cellSaves = useNoticeCellSaves({
    rows: query.data, enabled: active && !blocked && Boolean(me),
    canWrite: !busy && !draft && !draftUncertain && !query.isPending && !query.isError, read: actions.refresh,
  });
  const statisticsVisible = showStatistics || Boolean(draft);
  const statisticsRow = statisticsEditor && publishedNotices.get(statisticsEditor.id);
  const canAdjust = !cellSaves.cells.disabled && !cellSaves.uncertain;
  const amountControls = useMemo(() => ({
    cells: cellSaves.cells, published: publishedNotices, canAdjust,
    toggleStatistics: (id: number, trigger: HTMLButtonElement) => setStatisticsEditor(current => current?.trigger === trigger ? null : { id, trigger }),
  }), [cellSaves.cells, publishedNotices, canAdjust]);
  const cellDirty = Object.keys(cellSaves.drafts).length > 0;
  const cellError = cellSaves.uncertain ? cellSaves.error : Object.values(cellSaves.drafts).find(item =>
    item.error && (item.field === 'amount_approved' ? !shownIds.has(item.id) : statisticsEditor?.id !== item.id))?.error;
  const unavailable = draftUncertain || blocked || !active || !me || busy || cellSaves.busy || cellSaves.uncertain || cellDirty || query.isPending || query.isError || query.isFetching;
  const readState = readPhase(query, query.data !== undefined && rows.length === 0);
  const placeheld = readState === 'idle' || readState === 'reading' || readState === 'error';

  const actionsUnavailable = unavailable || searchBusy;
  const batchUnavailable = actionsUnavailable || !picked.size || hidden > 0;
  const hiddenHint = searchKey(searchInput.value) ? '清空搜索或调整筛选查看，也可清空勾选' : '调整筛选查看，或清空勾选';
  const batchReason = searchBusy ? '正在更新筛选结果' : hidden ? hiddenHint : !picked.size ? '请先勾选通知书' : !me ? '请先登录' : '';

  const runAction = (path: string, payload: unknown, clear = false) => actions.action(actionsUnavailable, path, payload, clear);
  const beginDraft = (row?: NoticeRow) => actions.begin(unavailable, row);
  const saveDraft = () => actions.saveDraft(unavailable);
  function draftCell(_row: NoticeRow, field: keyof Draft, label: string) {
    return <DraftField key={`${draftRef.current?.row_id || 'new'}:${field}`} draft={draftRef.current!} field={field} label={label} projects={projects.data ?? []} />;
  }
  useEffect(() => {
    if (focusId && pendingFocus.current === focusId && active && !query.isFetching) {
      requestAnimationFrame(() => {
        const node = api.current?.getRowNode(String(focusId));
        if (node) { api.current?.ensureNodeVisible(node, 'middle'); pendingFocus.current = 0; }
      });
    }
  }, [focusId, shown, query.isFetching, active]);

  const current = useRef<NoticeRenderState>(null!);
  current.current = {
    viewFlows: setFlowNotice, unavailable, searchBusy, shown, picked, action: runAction, pick, chooseAll,
    draft, begin: beginDraft, saveDraft, cancelDraft: actions.cancelDraft,
    open: (kind, row) => setMaintenance(kind === 'ownership'
      ? { kind, document: { source: 'notice', number: row.bill_no, name: row.bill_name, project: row.project_name, noticeId: row.notice_id } }
      : { kind, row }),
    payOverrides, payDrafts: payDrafts.current, editPay, setPay, draftCell, openLedger: path => { void navigate(path); },
  };
  const amounts = useRef(amountControls);
  amounts.current = amountControls;
  const categoryRow = categoryEditor && publishedNotices.get(categoryEditor.id);
  useNoticeGridSync({
    api, gridRoot, active, publishedNotices, categoryEditor, setCategoryEditor,
    categoryRow, unavailable, draft, sourceRows, canAdjust, picked,
  });

  useEffect(() => {
    if (!statisticsEditor || active && !blocked && !draft && statisticsRow && shownIds.has(statisticsRow.notice_id)) return;
    setStatisticsEditor(null);
  }, [active, blocked, draft, shownIds, statisticsEditor, statisticsRow]);

  const baseColumns = useNoticeColumns({ scale, compareAmounts, ledgerHref, statisticsVisible, current, amounts, setCategoryEditor });
  const footer = useMemo(() => draft && !draft.row_id ? [{ notice_id: -2 } as NoticeRow, ...summary] : summary, [draft, summary]);
  const presentation = useGridPresentation({
    table: 'notices', root: gridRoot, active: active && !blocked, rows: shown, totals: footer,
    columns: baseColumns, measurement: noticeMeasurement, rowId: noticeRowId, scale,
    contentWidths: { rows: sourceScope, totals: widthTotals, readableTextWidth: 205, fullRows: sourceScope },
    scope: JSON.stringify([filters, onlyMissing, shown === scope ? '' : needle, pasteScope]), identity: `${me?.account ?? ''}:${[...filters.projects].sort().join(',')}`,
  });
  useLayoutEffect(() => {
    if (!searchBusy || !presentation.visible) return;
    const listRows = gridRoot.current?.querySelector<HTMLElement>('.ag-grid-scrolling-rows');
    if (!listRows) return;
    listRows.inert = true;
    return () => { listRows.inert = false; };
  }, [searchBusy, presentation.visible, placeheld]);
  useEffect(() => {
    if (presentation.state === 'ready' && pendingFocus.current) {
      const node = api.current?.getRowNode(String(pendingFocus.current));
      if (node) { api.current?.ensureNodeVisible(node, 'middle'); pendingFocus.current = 0; }
    }
  }, [presentation.state, shown]);

  const postSortRows = useMemo(() => ({ nodes }: PostSortRowsParams<NoticeRow>) => {
    prioritizeNoticeRows(nodes, pasteOrder, node => node.data?.notice_id);
  }, [pasteOrder]);
  const gridOptions = useMemo<AgGridReactProps<NoticeRow>>(() => ({
    theme: gridTheme, defaultColDef: defaultNoticeColumn, rowBuffer: 0, suppressColumnVirtualisation: true,
    alwaysShowVerticalScroll: true, enableCellTextSelection: true, ensureDomOrder: true, suppressScrollOnNewData: true, animateRows: false,
    getRowId: p => String(p.data.notice_id),
    getRowClass: p => p.data?.notice_id === focusId ? 'notice-focused' : '',
    rowClassRules: { 'notice-row-missing': p => Boolean(p.data?.missing_in_i8) },
    onGridReady: e => { api.current = e.api; }, postSortRows,
    onVirtualRowRemoved: e => setStatisticsEditor(cur => cur?.id === e.data?.notice_id ? null : cur),
    overlayNoRowsTemplate: '当前筛选条件下没有付款通知书，请调整条件或从 i8 抓取。',
  }), [focusId, postSortRows]);

  return <NoticeSelectionContext.Provider value={current.current}><div className="notices-page page-shell page-shell--fill" data-page-layout="fill" ref={pageRoot}>
    <section className="wb-surface notice-card page-fill-card">
      <NoticeToolbar picked={picked} selectedAmounts={selectedAmounts} hidden={hidden} hiddenHint={hiddenHint} clearSelection={clearSelection}
        actionsUnavailable={actionsUnavailable} print={actions.print} draft={draft} startPrint={mode => actions.startPrint(actionsUnavailable, draft, mode)}
        blocked={blocked} active={active} printOwner={actions.printOwner} recoverPrint={() => actions.recoverPrint()} unavailable={unavailable}
        setPrinterOpen={setPrinterOpen} batchUnavailable={batchUnavailable} selectedPayCount={selectedPay.length} batchReason={batchReason}
        openPayment={() => actions.openPayment(batchUnavailable, draft)} payError={payError} action={runAction} setFetchOpen={setFetchOpen}
        shown={shown} setAutoIds={setAutoIds} begin={beginDraft} exporting={actions.exporting} exportExcel={() => actions.exportExcel(actionsUnavailable)}
        statisticsVisible={statisticsVisible} setShowStatistics={setShowStatistics} filters={filters} setFilters={setFilters} projects={projects}
        searchInput={searchInput} setSearch={setSearch} setPasteScope={setPasteScope} setPasteOpen={setPasteOpen} exportError={actions.exportError} />
      <NoticePasteModal open={pasteOpen} blocked={blocked || !active} close={() => setPasteOpen(false)}
        read={async () => { const latest = await query.refetch({ throwOnError: true }); return latest.data!; }}
        apply={ids => { setPasteScope(null); setFilters({ ...defaultNoticeFilters(), paid: '' }); setSearch(''); setSelection({ picked: new Map(ids.map(id => [id, Symbol()])), pasteOrder: new Set(ids) }); requestAnimationFrame(() => api.current?.ensureIndexVisible(0, 'top')); }}
        process={ids => { clearSelection(); setPasteScope(ids); setFilters({ ...defaultNoticeFilters(), paid: '', category: 'exclude' }); setSearch(''); }} />
      {missingCount > 0 && <p className="notice-missing-alert" role="alert">
        <span>当前有 {missingCount} 条付款通知书在最近一次 i8 抓取中已消失（可能已在 i8 删除或改期），数据已保留未删除，请尽快核对。</span>
        <Button htmlType="button" size="small" onClick={() => {
          setPasteScope(null);
          setSearch('');
          setFilters({ ...defaultNoticeFilters(), paid: '', onlyMissing: !onlyMissing });
        }}>{onlyMissing ? '显示全部通知书' : '只看 i8 已消失'}</Button>
      </p>}
      {pasteScope && <p className="notice-feedback">仅显示本次已剔除或撤单单据<Button htmlType="button" onClick={() => setPasteScope(null)}>清除此筛选</Button></p>}
      {warning && <p className="notice" role="alert">{warning}<Button htmlType="button" disabled={busy} onClick={() => void actions.refresh().then(() => setWarning('')).catch(e => setError(e.message))}>重读核对</Button></p>}
      {error && <p className="notice" role="alert">{error}<Button htmlType="button" disabled={busy} onClick={() => void actions.refresh().then(() => setError('')).catch(e => setError(e.message))}>重读核对</Button></p>}
      {cellError && <p className="notice" role="alert">{cellError}</p>}
      {cellSaves.uncertain && <div className="notice-feedback"><Button htmlType="button" disabled={blocked || cellSaves.busy} onClick={() => void cellSaves.reread('')}>重读核对金额</Button><Button htmlType="button" disabled={blocked || cellSaves.busy || !cellSaves.verified} onClick={() => cellSaves.confirm()}>已核对，继续编辑</Button></div>}
      {cellSaves.uncertain && cellSaves.readback.map(item => <p key={item.key} className="notice" role="status">{item.bill}，{item.field}：当前输入 {item.input}，系统 {item.actual}{item.submitted !== null && `，本次提交 ${item.submitted}`}</p>)}
      <ReadStatusLane phase={readState} announce="正在读取付款通知书…" className="notice-read-status">{noticeId > 0 && !linkedNotice && query.isSuccess && !query.isFetching && <p role="status">当前通知书列表中未找到这张单据。</p>}{(readState === 'error' || readState === 'stale') && <ReadFailure read={query} retained={readState === 'stale' ? '列表更新失败，保留上次结果。' : undefined} />}{projects.isError && <ReadFailure read={projects} label="项目清单" retained="项目清单更新未成功，保留上次结果。" />}</ReadStatusLane>
      <FirstReadRegion className="page-fill-stage" phase={readState === 'error' ? 'error' : placeheld ? 'pending' : 'content'}
        placeholder={<div className="notice-read-reserve read-reserve"><ReadPlaceholder rows={8} quiet={readState === 'error'} /></div>}>
        {!placeheld && <NoticeDraftDisabled.Provider value={busy || blocked}><NoticeAmounts.Provider value={amountControls}>
          <PreparedGrid presentation={presentation} className="notice-grid page-fill-stage grid-single-line" role="region" aria-label="付款通知书列表" grid={gridOptions} />
        </NoticeAmounts.Provider></NoticeDraftDisabled.Provider>}
      </FirstReadRegion>
      {statisticsEditor && statisticsRow && active && !blocked && !draft && <NoticeStatistics key={statisticsEditor.id} row={statisticsRow} trigger={statisticsEditor.trigger} cells={cellSaves.cells} close={() => setStatisticsEditor(cur => cur === statisticsEditor ? null : cur)} />}
      {categoryEditor && categoryRow && !categoryEditor.signal.aborted && !unavailable && live(categoryRow) && !isDraftRow(categoryRow, draft) &&
        createPortal(<Select autoFocus defaultOpen={categoryEditor.open} className="notice-category-select" aria-label={`${categoryRow.bill_no}分类`} value={categoryRow.category}
          onBlur={() => setCategoryEditor(editor => editor === categoryEditor ? null : editor)}
          onChange={value => void current.current.action('/api/m03/actions/category', { ids: [categoryRow.notice_id], category: value })}
          options={categoryOptions} popupMatchSelectWidth={false} labelRender={option => <EnumTag kind="category" value={String(option.label)} />} />, categoryEditor.host)}
      {draftUncertain && <p role="alert" className="notice">新增结果待核实。<Button htmlType="button" disabled={blocked || busy} onClick={() => { setBusy(true); void actions.refresh().then(() => setDraftChecked(true)).catch(failure => setError(failure instanceof Error ? failure.message : '重读失败，请重试。')).finally(() => setBusy(false)); }}>重读核对新增结果</Button><Button htmlType="button" disabled={blocked || busy || !draftChecked} onClick={actions.cancelDraft}>已核对，关闭草稿</Button></p>}
      {draft && <p role="status" className="notice-feedback">{draft.row_id ? `正在编辑 ${draft.bill_no}` : '新增草稿位于表尾'}，尚未保存，返回本页可继续填写。<Button htmlType="button" disabled={unavailable} onClick={() => void saveDraft()}>保存草稿</Button><Button htmlType="button" disabled={unavailable} onClick={actions.cancelDraft}>取消草稿</Button></p>}
      <OwnershipPending blocked={blocked || !active} disabled={unavailable} open={document => { if (!unavailable) setMaintenance({ kind: 'ownership', document }); }} />
      <NoticeMaintenanceDialogs autoIds={autoIds} setAutoIds={setAutoIds} maintenance={maintenance} setMaintenance={setMaintenance}
        blocked={blocked || !active} gridRoot={gridRoot} refresh={actions.refresh} announce={actions.announce} openManualLink={actions.openManualLink} />
    </section>
    <NoticeWorkspaceDialogs me={me} blocked={blocked || !active} scale={scale} print={actions.print} printOwner={actions.printOwner} query={query}
      pendingPrintSelections={actions.pendingPrintSelections} mounted={mounted} observePrintBatch={actions.observePrintBatch} closePrint={actions.closePrint}
      flowNotice={flowNotice} closeFlowNotice={() => setFlowNotice(null)} printerOpen={printerOpen} closePrinter={() => setPrinterOpen(false)}
      payIds={payIds} projects={projects} payOverrides={payOverrides} removePayId={id => { pick(id, false); setPayIds(ids => ids?.filter(x => x !== id) ?? null); }}
      closePay={() => setPayIds(null)} paid={paid} refresh={actions.refresh} announce={actions.announce} fetchOpen={fetchOpen} closeFetch={() => setFetchOpen(false)} />
  </div></NoticeSelectionContext.Provider>;
}
