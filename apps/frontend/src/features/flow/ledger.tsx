import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import Button from 'antd/es/button';
import App from 'antd/es/app';
import { readHistory, useHistoryState } from '@/shared/history/history';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ProjectPicker } from '@/shared/ui/ledger-controls';
import { LedgerExport } from './ledger-export';
import { ReducedMotion } from '@/shared/ui/workspace-motion';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import type { ColDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import { ApiError, uncertainWrite, readProjects, requestJson } from '@/shared/api/api';
import type { Identity } from '@/shared/api/api';
import { addLedgerRow, amount, deleteLedgerRow, editable, loadLedger, same, saveLedgerCell, sum } from './ledger-api';
import type { Field, Ledger, LedgerRow, LedgerSide } from './ledger-api';

import { createDomCellRenderer, syncNativeButton } from '@/shared/grid/grid-cell-dom';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { FirstReadRegion, ReadPlaceholder } from '@/shared/ui/read-region';
const ledgerRowId = (row: LedgerRow) => row.key;
const compareMoney = (a: string, b: string) => { const left = BigInt(a.replace('.', '')); const right = BigInt(b.replace('.', '')); return left < right ? -1 : left > right ? 1 : 0; };
const labels = { month: '月份', other_expense: '结算', payment: '付款', remark: '备注' };
const defaultColumn: ColDef<LedgerRow> = { sortable: true, resizable: true, suppressMovable: true };
const ledgerAmountWidth = (field: 'other_expense' | 'payment' | 'debt') =>
  contentColumn<LedgerRow>('bounded', (row, measure, pinned) =>
    measure.text(amount(row[field]), { tabular: true, weight: pinned ? 600 : 400 })
    + (!pinned && field !== 'debt' && editable(row, field) ? measure.px(10) + 2 : 0));

interface Scope { key: string; owner: string; project: number; end: string }
interface Draft { text: string; base: string; version: number; queued: boolean; month: string; error?: string }
interface Task extends Draft { field: Field }
interface Edit { scope: Scope; base: LedgerRow; drafts: Partial<Record<Field, Draft>>; own: Map<string, Partial<Record<Field, string>>>; queue: Task[]; saving: boolean; locked: boolean }
interface Actions {
  value(scope: Scope, row: LedgerRow, field: Field): string;
  draft(scope: Scope, row: LedgerRow, field: Field, text: string, base: string): void;
  commit(scope: Scope, row: LedgerRow, field: Field): void;
  remove(scope: Scope, row: LedgerRow): void;
  writable(): boolean;
  busy(): boolean;
}
interface GridContext { scope: Scope; actions: React.RefObject<Actions> }
type SideGrids = Partial<Record<LedgerSide['category'], GridApi<LedgerRow>>>;

function Cell(props: ICellRendererParams<LedgerRow, string, GridContext>) {
  const { data: row, context } = props;
  const field = props.colDef?.field as Field;
  const value = row ? context.actions.current.value(context.scope, row, field) : '';
  const [text, setText] = useState(value);
  const composing = useRef(false);
  const base = useRef(row?.[field] ?? '');
  useEffect(() => { setText(value); }, [row, context, value]);
  if (!row) return null;
  if (!editable(row, field) || !context.actions.current.writable()) return <span>{field === 'month' ? row.month_label || row.month : field === 'remark' ? row.remark : amount(row[field])}</span>;
  function change(value: string) {
    if (!row) return;
    setText(value); context.actions.current.draft(context.scope, row, field, value, base.current);
  }
  function keyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    event.stopPropagation();
    if (event.nativeEvent.isComposing || composing.current) return;
    if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur(); }
  }
  return <input className={`ledger-input ${field === 'other_expense' || field === 'payment' ? 'money' : ''}`}
    aria-label={`${row.category === 'material' ? '辅材' : '机械'} ${row.month} ${labels[field]}`}
    type={field === 'month' ? 'month' : 'text'} max={field === 'month' ? '2025-11' : undefined}
    maxLength={field === 'remark' ? 512 : undefined} inputMode={field === 'other_expense' || field === 'payment' ? 'decimal' : undefined}
    value={text} title="离开单元格即保存" onFocus={() => { base.current = row[field]; }}
    onChange={event => change(event.target.value)} onBlur={() => { if (!composing.current) context.actions.current.commit(context.scope, row, field); }}
    onKeyDown={keyDown} onCompositionStart={() => { composing.current = true; }}
    onCompositionEnd={event => { composing.current = false; change(event.currentTarget.value); if (document.activeElement !== event.currentTarget) context.actions.current.commit(context.scope, row, field); }} />;
}
function syncDeleteCell(gui: HTMLDivElement, { data: row, context, node }: ICellRendererParams<LedgerRow, string, GridContext>) {
  if (row?.row_kind !== 'manual' || !context.actions.current.writable()) {
    gui.className = 'grid-dom-cell muted';
    gui.textContent = node.rowPinned ? '' : '—';
    return;
  }
  gui.className = 'grid-dom-cell';
  const child = gui.firstElementChild;
  const button = child instanceof HTMLButtonElement ? child : document.createElement('button');
  if (button !== child) gui.replaceChildren(button);
  syncNativeButton(button, { text: '删除', className: 'ledger-delete', disabled: context.actions.current.busy(),
    title: '删除历史行，可撤销', onClick: () => context.actions.current.remove(context.scope, row) });
  button.type = 'button';
}
const DeleteCell = createDomCellRenderer({ render: syncDeleteCell, update: syncDeleteCell });
function Side({ active, scale, side, scope, actions, grids, writable, busy, add, focusRecord, focused }: { active: boolean; scale: number; side: LedgerSide; scope: Scope; actions: React.RefObject<Actions>; grids: SideGrids; writable: boolean; busy: boolean; add: () => void; focusRecord: number | null; focused: () => void }) {
  const api = useRef<GridApi<LedgerRow> | null>(null); const root = useRef<HTMLDivElement>(null);
  const [tableHeight, setTableHeight] = useState(200 * scale);
  function sizeTable() {
    const grid = api.current, node = root.current;
    if (!grid || grid.isDestroyed() || !node || node.closest('.page-view[hidden]')) return;
    const last = grid.getDisplayedRowAtIndex(grid.getDisplayedRowCount() - 1);
    const rowsHeight = last ? (last.rowTop ?? 0) + (last.rowHeight ?? 0) : 36 * scale;
    const header = node.querySelector<HTMLElement>('.ag-header')?.getBoundingClientRect().height ?? 34 * scale;
    const totals = node.querySelector<HTMLElement>('.ag-grid-pinned-bottom-rows')?.getBoundingClientRect().height ?? grid.getPinnedBottomRow(0)?.rowHeight ?? 0;
    const scrollbar = node.querySelector<HTMLElement>('.ag-body-horizontal-scroll');
    const horizontal = scrollbar && getComputedStyle(scrollbar).visibility !== 'hidden' ? scrollbar.getBoundingClientRect().height : 0;
    const frame = node.querySelector('.ag-root-wrapper');
    const chrome = frame ? getComputedStyle(frame) : null;
    const borders = (parseFloat(chrome?.borderTopWidth ?? '') || 0) + (parseFloat(chrome?.borderBottomWidth ?? '') || 0);
    setTableHeight(previous => {
      const next = Math.ceil(rowsHeight + header + totals + horizontal + borders);
      return Math.abs(previous - next) < 1 ? previous : next;
    });
  }
  const context = useMemo(() => ({ scope, actions }), [scope, actions]);
  useEffect(() => { if (api.current && !api.current.isDestroyed()) api.current.refreshCells({ force: true }); }, [writable, busy]);
  const visible = useMemo(() => side.rows.filter(row => row.row_kind !== 'month' || row.editable || row.other_expense !== '0.00' || row.payment !== '0.00' || row.remark).map((row, index) => ({ ...row, seq: index + 1 })), [side.rows]);
  const months = visible.filter(row => row.row_kind === 'month'); const latest = months.at(-1);
  const upto = latest?.month || side.rows.at(-1)?.month || '—';
  const total = useMemo<LedgerRow[]>(() => side.rows.length ? [{ key: 'total', category: side.category, seq: 0, month: '', month_label: `截至 ${upto}`, row_kind: 'undated', record_id: null, other_expense: sum(side.rows, 'other_expense'), payment: sum(side.rows, 'payment'), debt: sum(side.rows, 'debt'), remark: '', token: '', editable: false, counts_in_total: false }] : [], [side, upto]);
  const columns = useMemo<ColDef<LedgerRow>[]>(() => [
    { field: 'seq', headerName: '序号', ...contentColumn('bounded'), colSpan: layoutCallback(p => p.node?.rowPinned ? 2 : 1), cellClass: p => p.node?.rowPinned ? 'ledger-total-label' : '', valueFormatter: p => p.node?.rowPinned ? `截至 ${upto}` : String(p.value ?? '') },
    { field: 'month', headerName: '月份（按单据日期）',
      ...contentColumn<LedgerRow>('bounded', (row, measure, pinned) => {
        if (pinned) return 0;
        const display = measure.text(row.month_label || row.month);
        return editable(row, 'month') ? Math.max(display, measure.text('September 0000') + measure.px(28) + 2) : display;
      }), cellRenderer: Cell },
    { field: 'other_expense', headerName: side.category === 'mechanical' ? '机械结算金额' : '其他支出金额',
      ...(side.category === 'mechanical' ? { headerTooltip: '2025-12 起取付款通知书，2025-11 及以前取过程资料或历史调整。' } : {}),
      ...ledgerAmountWidth('other_expense'), comparator: compareMoney, cellRenderer: Cell, cellClass: 'money' },
    { field: 'payment', headerName: '付款', ...ledgerAmountWidth('payment'), comparator: compareMoney, cellRenderer: Cell, cellClass: 'money' },
    { field: 'debt', headerName: '欠款', ...ledgerAmountWidth('debt'), comparator: compareMoney, valueFormatter: p => typeof p.value === 'string' ? amount(p.value) : '—', cellClass: 'money' },
    { field: 'remark', headerName: '备注',
      ...contentColumn<LedgerRow>('demand', (row, measure, pinned) => pinned ? 0 : measure.text(row.remark) + (row.remark && editable(row, 'remark') ? measure.px(10) + 2 : 0)),
      wrapText: true, cellRenderer: Cell },
    { colId: 'actions', headerName: '操作', sortable: false,
      ...contentColumn<LedgerRow>('bounded', (row, measure, pinned) => pinned ? 0 : row.row_kind === 'manual' ? measure.buttons(['删除']) : measure.text('—')),
      cellRenderer: DeleteCell },
  ], [side.category, upto]);
  const measurement = useMemo(() => ({fixedHeight:['month','other_expense','payment','debt','actions'],signature:(row:LedgerRow,id:string,pinned:boolean)=>JSON.stringify([pinned,row[id as keyof LedgerRow],row.row_kind,row.editable,writable])}), [writable]);
  const presentation = useGridPresentation({table: `ledger-${side.category}`, root, active, rows: visible, totals: total, columns, context, measurement, rowId: ledgerRowId, scale,
    contentWidths: { rows: visible, totals: total }, scope: scope.key, identity: scope.key});
  useLayoutEffect(() => { if (presentation.state === 'ready') sizeTable(); }, [presentation.state, visible, total, scale]);
  useEffect(() => {
    if (!focusRecord || !api.current) return;
    const node = api.current.getRowNode(`${side.category}:manual:${focusRecord}`);
    if (node?.rowIndex === null || node?.rowIndex === undefined) return;
    api.current.ensureIndexVisible(node.rowIndex); api.current.ensureColumnVisible('month');
    requestAnimationFrame(() => {
      const input = root.current?.querySelector<HTMLInputElement>(`[row-id="${side.category}:manual:${focusRecord}"] [col-id="month"] input`);
      if (input) { input.scrollIntoView({ block: 'nearest', inline: 'nearest' }); input.focus({ preventScroll: true }); focused(); }
    });
  }, [focusRecord, visible, side.category, focused]);
  return <FirstReadRegion phase="content" placeholder={<div className="ledger-first-reserve"><ReadPlaceholder rows={8}/></div>}>
    <div ref={root} role="region" aria-label={`${side.label}欠款台账`} data-ledger-side={side.category} className="ledger-side">
    <div className="ledger-summary" inert={!presentation.visible} style={{visibility:presentation.visible ? undefined : 'hidden'}}><h2>{side.label}欠款台账</h2>{side.category === 'material' && <Button htmlType="button" className="wb-btn-compact" aria-label="新增历史行" disabled={!writable || busy} onClick={add}>新增历史行</Button>}</div>
    <PreparedGrid presentation={presentation} attachRoot={false} scrollClassName="ledger-table-scroll" className="ledger-grid" style={{height:tableHeight,maxHeight:'60dvh'}} grid={{theme:gridTheme,alwaysShowVerticalScroll:false,rowBuffer:25,suppressColumnVirtualisation:true,enableCellTextSelection:true,ensureDomOrder:true,
      getRowId:params=>params.data.key,defaultColDef:defaultColumn,suppressCellFocus:true,suppressScrollOnNewData:true,
      overlayNoRowsTemplate:'暂无台账数据。',animateRows:false,onGridReady:event=>{
        api.current=event.api; grids[side.category]=event.api;
        const observer=new ResizeObserver(sizeTable);
        for(const selector of ['.ag-header','.ag-body-horizontal-scroll','.ag-grid-pinned-bottom-rows']) {
          const element=root.current?.querySelector(selector);if(element)observer.observe(element);
        }
        const visibility=new MutationObserver(sizeTable),scrollbar=root.current?.querySelector('.ag-body-horizontal-scroll');
        if(scrollbar)visibility.observe(scrollbar,{attributes:true,attributeFilter:['class','style']});
        event.api.addEventListener('gridPreDestroyed',()=>{
          if (grids[side.category] === event.api) delete grids[side.category];
          observer.disconnect(); visibility.disconnect();
        });
      },
      onModelUpdated:()=>requestAnimationFrame(sizeTable),onGridSizeChanged:()=>requestAnimationFrame(sizeTable),
      onFirstDataRendered:event=>{sizeTable();if(visible.length)event.api.ensureIndexVisible(visible.length-1,'bottom');}}} />
  </div></FirstReadRegion>;
}
export function LedgerPage({ me, blocked, project, setProject, active, onExportGuard }: { me: Identity | null; blocked: boolean; active: boolean; project: number; setProject: (project: number) => void; onExportGuard: (reason: string) => void }) {
  const client = useQueryClient();
  const { busy: historyBusy, uncertain: historyUncertain } = useHistoryState();
  const end = '';
  const [focusRecord, setFocusRecord] = useState<number | null>(null);
  const [, render] = useState(0); const [controlBusy, setControlBusy] = useState(false);
  const owner = me ? `${me.id}:${me.account}` : 'anonymous';
  const scope = useMemo<Scope>(() => ({ key: `${owner}:${project}:${end}`, owner, project, end }), [owner, project, end]);
  const current = useRef({ scope, blocked, me, active, historyBusy, historyUncertain }); current.current = { scope, blocked, me, active, historyBusy, historyUncertain };
  const lifetime = useRef<AbortController | null>(null);
  const grids = useRef<SideGrids>({});
  const mounted = useRef(true); const edits = useRef(new Map<string, Edit>()); const messages = useRef(new Map<string, { text: string; reload: boolean }>());
  const jobs = useRef(new Set<Promise<void>>()); const serial = useRef(0); const acting = useRef(false);
  const pointerDown = useRef(false);
  const body = useRef<HTMLDivElement>(null); const [display, setDisplay] = useState<{ key: string; data: Ledger } | null>(null);
  const content = useRef<HTMLDivElement>(null), retainedHeight = useRef(0);
  const pendingDisplay = useRef<{ key: string; data: Ledger } | null>(null);
  useEffect(() => { mounted.current = true; lifetime.current = new AbortController(); return () => { mounted.current = false; lifetime.current?.abort(); }; }, []);
  const projects = useQuery({ queryKey: ['projects', 'all'], enabled: !blocked,
    queryFn: async ({ signal }) => readProjects(await requestJson('/api/m01/projects?status=all&keyword=', { signal })) });
  const candidates = useMemo(() => projects.data?.filter(item => item.project_type !== 'shell') ?? [], [projects.data]);
  useEffect(() => { if (!blocked && projects.data && !candidates.some(item => item.id === project)) setProject(candidates[0]?.id ?? 0); }, [blocked, projects.data, candidates, project, setProject]);
  const query = useQuery({ queryKey: ['ledger', owner, project, end], enabled: !blocked && project > 0,
    queryFn: ({ signal }) => loadLedger(project, end, signal) });
  const changed = () => { if (mounted.current) render(n => n + 1); };
  const { message: toast } = App.useApp();
  function message(s: Scope, text: string, reload = false) { messages.current.set(s.key, { text, reload }); changed(); }
  function success(s: Scope, text: string) { messages.current.delete(s.key); if (current.current.active && current.current.scope.key === s.key) void toast.success(text); changed(); }
  function state(s: Scope, row: LedgerRow): Edit {
    const key = `${s.key}|${row.key}`; let edit = edits.current.get(key);
    if (!edit) { edit = { scope: s, base: row, drafts: {}, own: new Map(), queue: [], saving: false, locked: false }; edits.current.set(key, edit); }
    return edit;
  }
  function accept(s: Scope, data: Ledger) {
    for (const edit of edits.current.values()) {
      if (edit.scope.owner !== s.owner || edit.scope.project !== s.project) continue;
      const row = data.sides.flatMap(side => side.rows).find(row => row.key === edit.base.key);
      if (row) { edit.base = row; edit.locked = false; }
    }
  }
  function publish() {
    if (pointerDown.current) return;
    if (body.current?.contains(document.activeElement) && document.activeElement instanceof HTMLInputElement) return;
    const next = pendingDisplay.current;
    if (next?.key === current.current.scope.key && mounted.current) { setDisplay(next); pendingDisplay.current = null; }
  }
  useEffect(() => {
    const release = () => { pointerDown.current = false; requestAnimationFrame(publish); };
    document.addEventListener('click', release, true); document.addEventListener('pointercancel', release, true);
    return () => { document.removeEventListener('click', release, true); document.removeEventListener('pointercancel', release, true); };
  }, []);
  useEffect(() => {
    if (!query.data || blocked) return;
    accept(scope, query.data); pendingDisplay.current = { key: scope.key, data: query.data }; publish(); changed();
  }, [query.data, scope, blocked]);
  async function refresh(s: Scope) {
    if (current.current.blocked || !mounted.current) throw new ApiError('账号待核实，恢复后请刷新核对。');
    await client.cancelQueries({ queryKey: ['ledger', s.owner, s.project] });
    if (current.current.blocked || !mounted.current) throw new ApiError('账号待核实，恢复后请刷新核对。');
    const full = await client.fetchQuery({ queryKey: ['ledger', s.owner, s.project, ''], queryFn: ({ signal }) => loadLedger(s.project, '', signal), staleTime: 0 });
    if (!mounted.current) return full;
    accept(s, full);
    if (!current.current.blocked) {
      await client.invalidateQueries({ queryKey: ['ledger', s.owner, s.project], refetchType: 'none' });
      await client.invalidateQueries({ queryKey: ['debt'] }, { throwOnError: true });
      await client.fetchQuery({ queryKey: ['history', s.owner], queryFn: async ({ signal }) => readHistory(await requestJson('/api/history/status', { signal })), staleTime: 0 });
      changed();
    }
    return full;
  }
  const interrupted = '保存已中断，输入已保留。';
  function clearQueue(edit: Edit) {
    edit.queue = [];
    for (const draft of Object.values(edit.drafts)) {
      if (draft?.queued) { draft.queued = false; draft.error ??= interrupted; }
    }
  }
  function reject(edit: Edit, task: Task, reason: string, reload: boolean) {
    clearQueue(edit);
    const draft = edit.drafts[task.field];
    if (draft) draft.error = draft.version === task.version ? reason : interrupted;
    if (reload || !draft) message(edit.scope, reason, reload);
  }
  async function drain(edit: Edit) {
    if (edit.saving) return;
    edit.saving = true; changed();
    let task: Task | undefined;
    try {
      while (edit.queue.length) {
        if (!mounted.current || current.current.blocked || current.current.historyBusy || current.current.historyUncertain || !current.current.me) { clearQueue(edit); return; }
        task = edit.queue.shift(); if (!task) break;
        if (edit.locked || messages.current.get(edit.scope.key)?.reload) { reject(edit, task, '先重新加载，核对前一次保存。', true); break; }
        if (same(task.field, edit.base[task.field], task.text)) {
          if (edit.drafts[task.field]?.version === task.version) delete edit.drafts[task.field];
          continue;
        }
        if (task.month !== edit.base.month || !same(task.field, edit.base[task.field], task.base)) {
          reject(edit, task, '版本冲突，输入已保留。请重新加载核对。', true); break;
        }
        void client.cancelQueries({ queryKey: ['ledger', edit.scope.owner, edit.scope.project] });
        const before = edit.base;
        await saveLedgerCell(edit.scope.project, before, task.field, task.text, lifetime.current!.signal);
        if (edit.drafts[task.field]?.version === task.version) delete edit.drafts[task.field];
        edit.locked = true;
        try {
          const full = await refresh(edit.scope);
          const saved = full.sides.flatMap(side => side.rows).find(row => row.key === before.key);
          if (!saved) throw new ApiError('原记录已不在台账中，请刷新核对。');
          if (same(task.field, saved[task.field], task.text)) {
            for (const other of edits.current.values()) if (other.scope.owner === edit.scope.owner && other.scope.project === edit.scope.project && other.base.key === before.key) {
              for (const values of other.own.values()) values[task.field] = saved[task.field];
              const values = other.own.get(before.token) ?? {}; values[task.field] = saved[task.field]; other.own.set(before.token, values);
              if (task.field === 'month') {
                for (const draft of Object.values(other.drafts)) if (draft?.month === before.month) draft.month = saved.month;
                for (const queued of other.queue) if (queued.month === before.month) queued.month = saved.month;
              }
              const draft = other.drafts[task.field]; if (draft && same(task.field, draft.base, task.base)) draft.base = saved[task.field];
              for (const queued of other.queue) if (queued.field === task.field && same(task.field, queued.base, task.base)) queued.base = saved[task.field];
            }
          }
          edit.base = saved; edit.locked = false;
          if (!messages.current.get(edit.scope.key)?.reload) message(edit.scope, '');
        } catch (error) {
          clearQueue(edit); message(edit.scope, `已保存，读取失败；请重新加载，不必重复提交。${error instanceof Error ? error.message : ''}`, true); break;
        }
      }
    } catch (error) {
      const text = error instanceof Error ? error.message : '请刷新核对后重试。';
      const unknown = uncertainWrite(error);
      const conflict = (error instanceof ApiError && error.status === 409) || /已变化|冲突/.test(text);
      if (task) reject(edit, task, unknown ? `保存结果未确认：${text}请重新加载核对，输入已保留。` : conflict ? `版本冲突：${text}输入已保留，请重新加载核对。` : `保存被拒：${text}输入已保留。`, unknown || conflict);
    } finally { edit.saving = false; changed(); }
  }
  function hasDrafts(s: Scope) { return [...edits.current.values()].some(edit => edit.scope.key === s.key && Object.keys(edit.drafts).length > 0); }
  async function control(s: Scope, action: () => Promise<void>, allowDrafts = false, exportProjects?: number[]): Promise<string | null> {
    if (current.current.historyBusy || current.current.historyUncertain) return '全局操作正在处理或结果待核实，请在顶栏重读核对。';
    if (acting.current || current.current.blocked || current.current.historyBusy || current.current.historyUncertain || !current.current.me) return '账号待核实或操作正在进行，请稍后重试。';
    acting.current = true; setControlBusy(true);
    try {
      await Promise.all(jobs.current);
      if (!mounted.current || current.current.blocked || s.key !== current.current.scope.key) return '账号或查看范围已变化，请重新确认。';
      if (exportProjects && (messages.current.get(s.key)?.reload || [...edits.current.values()].some(edit => edit.scope.owner === s.owner && exportProjects.includes(edit.scope.project) && edit.locked))) return '操作结果待核实，请先重新加载核对。';
      const drafts = exportProjects ? [...edits.current.values()].some(edit => edit.scope.owner === s.owner && exportProjects.includes(edit.scope.project) && Object.keys(edit.drafts).length > 0) : hasDrafts(s);
      if (!allowDrafts && messages.current.get(s.key)?.reload) return '操作结果待核实，请先重新加载核对。';
      if (!allowDrafts && drafts) { const text = '请先处理未保存输入，再执行本次操作。'; message(s, text); return text; }
      await action(); return null;
    } catch (error) { const text = error instanceof Error ? error.message : '操作失败，请重试。'; message(s, text, !exportProjects && (uncertainWrite(error) || error instanceof ApiError && error.status === 409)); return text; }
    finally { acting.current = false; if (mounted.current) setControlBusy(false); }
  }
  const actions = useRef<Actions>(null!);
  function commit(edit: Edit, field: Field, retry = false) {
    const draft = edit.drafts[field];
    if (!draft || draft.queued || draft.error && !retry) return;
    if (messages.current.get(edit.scope.key)?.reload || !actions.current.writable()) {
      draft.error = interrupted; changed(); return;
    }
    if (same(field, draft.text, draft.base) && !edit.saving && !edit.queue.length) { delete edit.drafts[field]; changed(); return; }
    delete draft.error;
    draft.queued = true; edit.queue.push({ ...draft, field });
    const job = drain(edit); jobs.current.add(job); void job.finally(() => jobs.current.delete(job));
  }
  function cancelFailed(edit: Edit, field: Field) {
    if (!edit.drafts[field]?.error || edit.saving || acting.current || !actions.current.writable()) return;
    delete edit.drafts[field];
    const grid = grids.current[edit.base.category];
    const node = grid?.getRowNode(edit.base.key);
    if (node) grid?.refreshCells({ rowNodes: [node], columns: [field], force: true });
    changed();
  }
  actions.current = {
    writable: () => Boolean(current.current.me) && !current.current.blocked && !current.current.historyBusy && !current.current.historyUncertain,
    busy: () => acting.current,
    value: (s, row, field) => state(s, row).drafts[field]?.text ?? row[field],
    draft: (s, row, field, text, base) => {
      const edit = state(s, row), previous = edit.drafts[field], own = edit.own.get(row.token);
      edit.drafts[field] = { text, base: previous?.base ?? own?.[field] ?? base, version: ++serial.current,
        queued: false, month: previous?.month ?? own?.month ?? row.month };
      if (!previous || previous.error) changed();
    },
    commit: (s, row, field) => commit(state(s, row), field),
    remove: (s, row) => { void control(s, async () => {
      const edit = state(s, row);
      if (edit.locked) throw new ApiError('请先刷新核对，再删除历史行。');
      await deleteLedgerRow(edit.base, lifetime.current!.signal);
      try { await refresh(s); success(s, '历史行已删除'); }
      catch { message(s, '已删除，读取失败；请重新加载，不必重复删除。', true); }
    }); },
  };
  async function add() {
    await control(scope, async () => {
      const id = await addLedgerRow(project, lifetime.current!.signal);
      try { await refresh(scope); if (mounted.current && !current.current.blocked && scope.key === current.current.scope.key) setFocusRecord(id); success(scope, '已新增历史行'); }
      catch { message(scope, '已新增，读取失败；请重新加载，不必重复新增。', true); }
    });
  }
  const shown = display?.key === scope.key ? display.data : null;
  useEffect(() => {
    if (!shown || !content.current) return;
    const node = content.current;
    const observer = new ResizeObserver(() => { retainedHeight.current = node.getBoundingClientRect().height; });
    observer.observe(node); return () => observer.disconnect();
  }, [shown]);
  async function reload() {
    if (!me) { void query.refetch(); return; }
    await control(scope, async () => { await refresh(scope); success(scope, '已重新加载'); }, true);
  }
  const sharedGuard = [...messages.current.values()].some(item => item.reload) || [...edits.current.values()].some(edit => edit.locked) ? '台账操作结果待核实，请返回台账重新加载。' : controlBusy || [...edits.current.values()].some(edit => edit.saving) ? '台账正在保存，请稍候。' : [...edits.current.values()].some(edit => Object.keys(edit.drafts).length > 0) ? '台账有未保存输入，请返回台账处理。' : '';
  useEffect(() => { onExportGuard(sharedGuard); }, [onExportGuard, sharedGuard]);
  const receipt = messages.current.get(scope.key);
  const failedCells = [...edits.current.values()].filter(edit => edit.scope.key === scope.key).flatMap(edit =>
    (Object.keys(edit.drafts) as Field[]).flatMap(field => {
      const draft = edit.drafts[field];
      return draft?.error ? [{ edit, field, draft }] : [];
    }));
  const exportUnavailable = historyBusy || historyUncertain ? '全局操作正在处理或结果待核实，请在顶栏重读核对。' : !me ? '登录后可导出。' : blocked ? '正在核实账号，暂不能导出。' : controlBusy ? '正在处理操作，请稍候。' : receipt?.reload ? '操作结果待核实，请先重新加载核对。' : query.isError ? '台账读取失败，请先重新加载。' : projects.isError ? '项目读取失败，请先重试。' : projects.isPending ? '正在读取项目…' : '';
  const status = <div className="ledger-status">
    {receipt?.text && <span role="alert" aria-label="保存回执">{receipt.text}</span>}
    {(receipt?.reload) && !query.isError && <Button htmlType="button" disabled={blocked || controlBusy} onClick={() => void reload()}>重新加载</Button>}
  </div>;
  return <>
    {active && document.getElementById('ledger-status') && createPortal(status, document.getElementById('ledger-status')!)}
    <section className="wb-surface ledger-card" aria-labelledby="ledger-title">
      <div className="ledger-card-head wb-toolbar" data-page-chrome>
        <h1 id="ledger-title">逐月欠款台账</h1>
        <div className="ledger-exports wb-toolbar-actions">
          <ReducedMotion.Provider value={true}>
            {(['supplier', 'debt', 'ledger'] as const).map(kind => <LedgerExport key={`${owner}:${kind}`} kind={kind} owner={owner} projects={candidates} project={project} unavailable={exportUnavailable} run={(action, ids) => control(scope, action, false, ids)} message={text => success(scope, text)} paused={blocked || !active} valid={() => mounted.current && !current.current.blocked && current.current.active && scope.key === current.current.scope.key} signal={lifetime.current?.signal} />)}
          </ReducedMotion.Provider>
          {exportUnavailable && <span className="muted" role="status">{exportUnavailable}</span>}
        </div>
      </div>
      <div className="ledger-card-body">
        <div className="ledger-view-project wb-toolbar" data-page-chrome><span className="muted">项目</span><ProjectPicker projects={candidates} selected={[project]} pick={ids => setProject(ids[0] ?? 0)} label="选择项目" disabled={blocked || projects.isPending || projects.isError} /></div>
        {failedCells.map(({ edit, field, draft }) => {
          const row = edit.base;
          const disabled = !actions.current.writable() || controlBusy || edit.saving;
          const stale = row.month !== draft.month || !same(field, row[field], draft.base);
          const reason = stale && !receipt?.reload ? '该格的已保存值已变化，请取消这项修改后重新编辑。' : draft.error;
          return <div className="ledger-status ledger-draft-error" key={`${row.key}:${field}`}>
            <span role="alert">{row.category === 'material' ? '辅材' : '机械'} {row.month_label || row.month} {labels[field]}「{draft.text || '清空'}」：{reason}</span>
            <Button htmlType="button" size="small" disabled={disabled || Boolean(receipt?.reload) || stale} onMouseDown={e => e.preventDefault()} onClick={() => commit(edit, field, true)}>重试保存</Button>
            <Button htmlType="button" size="small" disabled={disabled} onClick={() => cancelFailed(edit, field)}>取消这项修改</Button>
          </div>;
        })}
        {projects.isError && <p role="alert">{projects.error.message}<Button htmlType="button" disabled={blocked || controlBusy} onClick={() => void projects.refetch()}>重试项目</Button></p>}
        <div ref={content} className="ledger-content" style={!shown && retainedHeight.current ? {height:retainedHeight.current,minHeight:retainedHeight.current} : undefined} aria-busy={!shown && !query.isError && project > 0}>
        {!shown && <div className="ledger-placeholder" aria-hidden="true"><span/><span/></div>}
        {project === 0 ? <p className="state">请选择项目查看台账。</p> : query.isError ? <p className="notice" role="alert">{shown ? '页面数据未能刷新，保留上次结果。' : ''}{query.error.message}<Button htmlType="button" disabled={blocked || controlBusy} onClick={() => void reload()}>重新加载</Button></p> : !shown ? <p className="state" role="status">正在读取台账…</p> : null}
        {shown && <div ref={body} className="ledger-sides" onPointerDownCapture={() => { pointerDown.current = true; }} onPointerCancelCapture={() => { pointerDown.current = false; requestAnimationFrame(publish); }} onClickCapture={() => { pointerDown.current = false; requestAnimationFrame(publish); }} onBlurCapture={() => requestAnimationFrame(publish)}>{shown.sides.map(side => <Side active={active && !blocked} scale={Number(me?.ui_scale_css) || 1} key={`${scope.key}:${side.category}`} side={side} scope={scope} actions={actions} grids={grids.current} writable={Boolean(me) && !blocked && !historyBusy && !historyUncertain} busy={controlBusy} add={() => void add()} focusRecord={focusRecord} focused={() => setFocusRecord(null)} />)}</div>}
        </div>
      </div>
    </section>
  </>;
}
