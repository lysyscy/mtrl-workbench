import { useCallback, useContext, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import type { Ref, RefObject } from 'react';
import Input from 'antd/es/input';
import Button from 'antd/es/button';
import { DistributionRail } from './equipment-distribution-rail';
import { DistributionInspector, useEquipmentEdits } from './equipment-distribution-inspector';
import { filterDistributionItems, resolveJumpScope } from './equipment-distribution-model';
import type { DistributionScope } from './equipment-distribution-model';
import Dropdown from 'antd/es/dropdown';
import Segmented from 'antd/es/segmented';
import type { ColDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import { createDomCellRenderer, syncNativeButton, syncStatusTag } from '@/shared/grid/grid-cell-dom';
import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { BusinessGrid, ReadGrid } from '@/shared/grid/business-grid';
import { equipmentApi as api, exportEquipment } from './equipment-api';
import type { EquipmentItem, ItemCategory, ScrapRow, TransferRow } from './equipment-api';
import { EquipmentDialog } from './equipment-dialogs';
import type { DialogState } from './equipment-dialogs';
import { equipmentFlashDuration, whenEquipmentTargetReady } from './equipment-navigation';
import type { RentalTarget } from './equipment-navigation';
import { contentWidth, numberColumnWidth } from '@/shared/grid/grid';
import { MotionAccess } from '@/shared/ui/workspace-motion';
import {
  flagLabels,
  formatMoney,
  issue,
  ledgerColumn,
  LedgerModal,
  LoadState,
  options,
  projectTitle,
  rowId,
  scopeLabels,
  statusLabels,
  syncLabels,
  useAccess,
  useLedgerAction,
  useLedgerQuery,
} from './equipment-ui';

const tabs = { equipment: '工机具分布', turnover: '周转材料', transfers: '调拨记录', scraps: '报废记录' };
const categoryLabels = { equipment: '工机具', turnover: '周转材料' };
const emptyItems: EquipmentItem[] = [];
const moreActions = [
  { key: 'transfers', label: '调拨记录' },
  { key: 'rental', label: '去租赁表' },
  { key: 'sync', label: 'i8 同步与来源' },
];
const headerFilters = { enableFilterHandlers: true, popupParent: document.body, enableBrowserTooltips: true };
const previewColumn = { cellClass: 'equipment-preview-cell', suppressAutoSize: true };

const distributionMeasurement = { fixedHeight: ['sync', 'actions'] };

function syncIssueTag(gui: HTMLDivElement, { data }: ICellRendererParams<Pick<EquipmentItem, 'i8_sync_status'>>) {
  if (!data || !issue(data.i8_sync_status)) {
    if (gui.firstChild) gui.replaceChildren();
    return;
  }
  const child = gui.firstElementChild;
  const tag = child instanceof HTMLSpanElement ? child : gui.appendChild(document.createElement('span'));
  syncStatusTag(tag, { text: syncLabels[data.i8_sync_status],
    className: data.i8_sync_status === 'pending' ? 'status-pending' : 'status-negative' });
}

const IssueTag = createDomCellRenderer({ render: syncIssueTag, update: syncIssueTag });

type RowButton = Parameters<typeof syncNativeButton>[1] & { menu?: boolean; reason?: string };
function rowActions<T>(actions: (row: T, lifetime: { readonly signal: AbortSignal }) => RowButton[]) {
  function sync(gui: HTMLDivElement, { data }: ICellRendererParams<T>, lifetime: { readonly signal: AbortSignal }) {
    gui.className = 'equipment-row-actions';
    if (!data) { gui.replaceChildren(); return; }
    actions(data, lifetime).forEach((action, index) => {
      let parent: HTMLElement = gui;
      if (action.reason !== undefined) {
        const wrapper = gui.children[index];
        parent = wrapper instanceof HTMLSpanElement ? wrapper : gui.appendChild(document.createElement('span'));
        if (action.reason) parent.title = action.reason; else parent.removeAttribute('title');
      }
      const child = parent === gui ? gui.children[index] : parent.firstElementChild;
      const button = child instanceof HTMLButtonElement ? child : parent.appendChild(document.createElement('button'));
      syncNativeButton(button, { ...action, small: true });
      if (action.menu) button.setAttribute('aria-haspopup', 'menu');
    });
  }
  return createDomCellRenderer<T>({ render: sync, update: sync });
}

// constraint: Ant Dropdown aligns its popup and restores focus using the live AG Grid trigger.
function MenuAnchor({ anchor, ref }: { anchor: HTMLButtonElement; ref?: Ref<HTMLButtonElement> }) {
  useImperativeHandle(ref, () => anchor, [anchor]);
  return null;
}

function useHistoryColumns(
  scale: number, writable: RefObject<boolean>, openSync: (id: number) => void, remove: (row: TransferRow) => void
) {
  const transferColumns = useMemo<ColDef<TransferRow>[]>(() => [
    ledgerColumn({ colId: 'item_category', headerName: '类别', ...contentWidth(72, 90, scale) }, r => categoryLabels[r.item_category]),
    ledgerColumn({ field: 'code', headerName: '编号', ...contentWidth(165, 225, scale) }, r => r.code),
    ledgerColumn({ field: 'name', headerName: '名称', ...contentWidth(64, 175, scale, 0.7) }, r => r.name),
    ledgerColumn({ field: 'spec', headerName: '规格型号', ...contentWidth(80, 165, scale, 0.5) }, r => r.spec),
    ledgerColumn({
      field: 'from_project', headerName: '调出项目', ...contentWidth(104, 150, scale),
      tooltipValueGetter: ({ data }) => data && projectTitle(data.from_project_disp, data.from_project_custom, data.from_project),
    }, r => r.from_project),
    ledgerColumn({
      field: 'to_project', headerName: '调入项目', ...contentWidth(104, 150, scale),
      tooltipValueGetter: ({ data }) => data && projectTitle(data.to_project_disp, data.to_project_custom, data.to_project),
    }, r => r.to_project),
    ledgerColumn({ field: 'transfer_date', headerName: '调拨日期', ...contentWidth(96, 110, scale) }, r => r.transfer_date, 'date'),
    ledgerColumn({ field: 'quantity', headerName: '数量', ...contentWidth(60, 76, scale) }, r => r.quantity, 'number'),
    ledgerColumn({ field: 'remark', headerName: '调拨备注', ...contentWidth(180, 440, scale, 2) }, r => r.remark),
    ledgerColumn({
      colId: 'sync', headerName: '同步状态', ...contentWidth(96, 112, scale),
      cellRenderer: IssueTag,
    }, r => issue(r.i8_sync_status) ? syncLabels[r.i8_sync_status] : null),
    {
      colId: 'actions', headerName: '操作', ...contentWidth(156, 180, scale),
      valueGetter: p => p.data, valueFormatter: () => '',
      cellRenderer: rowActions<TransferRow>(row => {
        const reason = !row.is_latest_for_equipment ? '仅可删除该设备的最新一条调拨记录'
          : row.i8_sync_status === 'synced' ? '已同步 i8 的调拨不可直接删除'
          : !writable.current ? '当前没有删除权限' : '';
        return [
          { text: 'i8 同步与来源', onClick: () => openSync(row.equipment_id) },
          { text: '删除', danger: true, disabled: Boolean(reason), reason, onClick: () => remove(row) },
        ];
      }),
    },
  ], [openSync, remove, scale, writable]);
  const scrapColumns = useMemo<ColDef<ScrapRow>[]>(() => [
    ledgerColumn({ colId: 'item_category', headerName: '类别', ...contentWidth(72, 90, scale) }, r => categoryLabels[r.item_category]),
    ledgerColumn({ field: 'code', headerName: '编号', ...contentWidth(165, 225, scale) }, r => r.code),
    ledgerColumn({ field: 'name', headerName: '名称', ...contentWidth(64, 175, scale, 0.7) }, r => r.name),
    ledgerColumn({ field: 'spec', headerName: '规格型号', ...contentWidth(80, 165, scale, 0.5) }, r => r.spec),
    ledgerColumn({ field: 'quantity', headerName: '数量', ...contentWidth(60, 76, scale) }, r => r.quantity, 'number'),
    ledgerColumn({
      field: 'original_project', headerName: '原所在项目', ...contentWidth(104, 155, scale, 0.8), ...previewColumn,
      tooltipValueGetter: ({ data }) => data && projectTitle(data.original_project_disp, data.original_project_custom, data.original_project),
    }, r => r.original_project),
    ledgerColumn({ field: 'scrap_date', headerName: '报废日期', ...contentWidth(96, 110, scale) }, r => r.scrap_date, 'date'),
    ledgerColumn({ field: 'reason', headerName: '报废原因', ...contentWidth(180, 440, scale, 2) }, r => r.reason),
    {
      colId: 'actions', headerName: '操作', ...contentWidth(108, 126, scale),
      cellRenderer: rowActions<ScrapRow>(row => [{ text: 'i8 同步与来源', onClick: () => openSync(row.equipment_id) }]),
    },
  ], [openSync, scale]);
  return { transferColumns, scrapColumns };
}

type DistributionTarget = { category: ItemCategory; ids: ReadonlySet<number> };

function DelegatedCellPreview({ sheet, active }: { sheet: RefObject<HTMLDivElement | null>; active: boolean }) {
  useEffect(() => {
    const root = sheet.current?.querySelector<HTMLElement>('.equipment-grid-slot:has(.equipment-distribution-grid)');
    if (!root || !active) return;
    let hovered: HTMLElement | null = null;
    let anchor: HTMLElement | null = null;
    let panel: HTMLDivElement | null = null;
    let hoverTimer = 0;
    let leaveTimer = 0;
    let dismissal: AbortController | null = null;

    function cell(target: EventTarget | null) {
      return target instanceof Element ? target.closest<HTMLElement>('.ag-cell.equipment-preview-cell') : null;
    }
    function hide() {
      window.clearTimeout(leaveTimer);
      panel?.remove();
      panel = null;
      anchor = null;
    }
    function close() {
      hide();
      window.clearTimeout(hoverTimer);
      hovered = null;
      dismissal?.abort();
      dismissal = null;
    }
    function watchDismissal() {
      if (dismissal) return;
      dismissal = new AbortController();
      const { signal } = dismissal;
      window.addEventListener('scroll', event => {
        if (event.target !== panel) close();
      }, { capture: true, passive: true, signal });
      window.addEventListener('resize', close, { signal });
      document.addEventListener('keydown', event => {
        if (event.key === 'Escape') close();
      }, { capture: true, signal });
      document.addEventListener('pointerdown', event => {
        if (event.target instanceof Node && !panel?.contains(event.target) && !anchor?.contains(event.target)) close();
      }, { capture: true, signal });
    }
    function show(target: HTMLElement) {
      const value = target.querySelector<HTMLElement>('.ag-cell-value') ?? target;
      if (!root?.contains(target) || value.scrollWidth <= value.clientWidth + 1 || !value.textContent) return;
      if (target === anchor) {
        window.clearTimeout(leaveTimer);
        return;
      }
      hide();
      watchDismissal();
      anchor = target;
      panel = document.createElement('div');
      panel.className = 'grid-full-text equipment-cell-preview';
      panel.role = 'tooltip';
      panel.textContent = value.textContent;
      panel.addEventListener('pointerenter', () => {
        window.clearTimeout(leaveTimer);
        window.clearTimeout(hoverTimer);
        hovered = null;
      });
      panel.addEventListener('pointerleave', leave);
      document.body.append(panel);
      const rect = value.getBoundingClientRect();
      const width = document.documentElement.clientWidth;
      const height = document.documentElement.clientHeight;
      const below = height - rect.bottom - 12;
      const above = rect.top - 12;
      const flip = panel.offsetHeight > below && above > below;
      panel.style.left = `${Math.max(12, Math.min(rect.left, width - panel.offsetWidth - 12))}px`;
      panel.style.setProperty('--equipment-preview-room', `${Math.max(0, flip ? above : below)}px`);
      if (flip) panel.style.bottom = `${height - rect.top}px`;
      else panel.style.top = `${rect.bottom}px`;
    }
    function leave() {
      window.clearTimeout(leaveTimer);
      leaveTimer = window.setTimeout(() => {
        if (hovered) hide();
        else close();
      }, 150);
    }
    function move(event: PointerEvent) {
      if (event.pointerType === 'touch') return;
      const target = cell(event.target);
      if (target === hovered) return;
      hovered = target;
      window.clearTimeout(hoverTimer);
      if (!target) return;
      if (target === anchor) {
        window.clearTimeout(leaveTimer);
        return;
      }
      watchDismissal();
      hoverTimer = window.setTimeout(() => {
        show(target);
        if (!panel) {
          dismissal?.abort();
          dismissal = null;
        }
      }, 250);
    }
    function pointerOut(event: PointerEvent) {
      const target = cell(event.target);
      if (!target || target === cell(event.relatedTarget)) return;
      hovered = null;
      window.clearTimeout(hoverTimer);
      if (panel) leave();
      else close();
    }
    function focusIn(event: FocusEvent) {
      const target = cell(event.target);
      if (target) show(target);
    }
    function focusOut(event: FocusEvent) {
      if (anchor && cell(event.target) === anchor && hovered !== anchor && !panel?.matches(':hover')) close();
    }
    root.addEventListener('pointermove', move);
    root.addEventListener('pointerout', pointerOut);
    root.addEventListener('focusin', focusIn);
    root.addEventListener('focusout', focusOut);
    return () => {
      close();
      root.removeEventListener('pointermove', move);
      root.removeEventListener('pointerout', pointerOut);
      root.removeEventListener('focusin', focusIn);
      root.removeEventListener('focusout', focusOut);
    };
  }, [active, sheet]);
  return null;
}

export function Distribution({ goToRental, targetIds, scale }: {
  goToRental: (target: RentalTarget) => void;
  targetIds: readonly number[] | null;
  scale: number;
}) {
  const [tab, setTab] = useState<keyof typeof tabs>('equipment');
  const [historyItem, setHistoryItem] = useState<Pick<EquipmentItem, 'id' | 'code'> | null>(null);
  const [scope, setScope] = useState<DistributionScope>({ kind: 'all' });
  const [search, setSearch] = useState('');
  const [inspectedId, setInspectedId] = useState<number | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [projectsOpen, setProjectsOpen] = useState(false);
  const inspector = useRef<HTMLElement>(null);
  const previousRow = useRef<number | null>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const edits = useEquipmentEdits();
  const [selected, setSelected] = useState<EquipmentItem[]>([]);
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [menu, setMenu] = useState<{ id: number; anchor: HTMLButtonElement; signal: AbortSignal } | null>(null);
  useEffect(() => {
    if (!menu) return;
    const close = () => setMenu(null);
    menu.anchor.setAttribute('aria-expanded', 'true');
    if (menu.signal.aborted) close();
    else menu.signal.addEventListener('abort', close);
    return () => {
      menu.anchor.removeAttribute('aria-expanded');
      menu.signal.removeEventListener('abort', close);
    };
  }, [menu]);
  const [receipt, setReceipt] = useState('');
  const [destination, setDestination] = useState<DistributionTarget | null>(null);
  const [readyGrid, setReadyGrid] = useState<{ category: ItemCategory; api: GridApi<EquipmentItem> } | null>(null);
  const sheet = useRef<HTMLDivElement>(null);
  const resolved = useRef<readonly number[] | null>(null);
  const highlighted = useRef<DistributionTarget | null>(null);
  const scrolledGrid = useRef<GridApi<EquipmentItem> | null>(null);
  const flashIds = useRef<ReadonlySet<number>>(new Set());
  const linkedIds = useRef<ReadonlySet<number>>(new Set());
  const { enabled, writable } = useAccess();
  const writableRef = useRef(writable);
  writableRef.current = writable;
  const transferGrid = useRef<GridApi<TransferRow>>(null);
  useEffect(() => {
    if (readyGrid && !readyGrid.api.isDestroyed()) readyGrid.api.refreshCells({ columns: ['actions'], force: true });
    if (transferGrid.current && !transferGrid.current.isDestroyed()) transferGrid.current.refreshCells({ columns: ['actions'], force: true });
  }, [readyGrid, writable]);
  const visible = useContext(MotionAccess);
  const action = useLedgerAction();
  const listTab = tab === 'equipment' || tab === 'turnover';
  const category: ItemCategory = tab === 'turnover' ? 'turnover' : 'equipment';
  const list = useLedgerQuery(['list'], () => api.list({ include_scrapped: true }), listTab || !!targetIds);
  const scraps = useLedgerQuery(['scraps'], () => api.scraps({}), tab === 'scraps');
  const problems = useLedgerQuery(['sync-issues'], api.issues);
  const items = useMemo(() => (list.data?.items ?? emptyItems).filter(r =>
    r.item_category === category && (r.status !== 'scrapped' || destination?.ids.has(r.id))
  ), [list.data, category, destination]);
  const rows = useMemo(() => filterDistributionItems(items, scope, search), [items, scope, search]);
  const inspected = rows.find(row => row.id === inspectedId);
  const transfers = useLedgerQuery(['transfers'], () => api.transfers({}), tab === 'transfers' || (listTab && !!inspected));
  const scoped = scope.kind === 'project';
  const drawerOpen = drawer && !!inspected && listTab && visible && enabled;
  useEffect(() => {
    const panel = inspector.current;
    if (!drawerOpen || !panel) {
      const target = returnFocus.current;
      returnFocus.current = null;
      if (target && visible && enabled && listTab) {
        if (target.isConnected) target.focus({ preventScroll: true });
        else {
          const grid = readyGrid?.api;
          const cell = grid && !grid.isDestroyed() && grid.getFocusedCell();
          if (cell) grid.setFocusedCell(cell.rowIndex, cell.column);
        }
      }
      return;
    }
    panel.querySelector<HTMLButtonElement>('.equipment-dist-close')?.focus();
    const observer = new ResizeObserver(() => {
      if (getComputedStyle(panel).position !== 'absolute') setDrawer(false);
    });
    observer.observe(panel.parentElement!);
    return () => observer.disconnect();
  }, [drawerOpen, enabled, listTab, readyGrid, visible]);

  useEffect(() => {
    const grid = readyGrid?.api;
    if (!grid || grid.isDestroyed()) return;
    const previous = previousRow.current;
    previousRow.current = inspectedId;
    const nodes = grid.getRenderedNodes().filter(node => node.data &&
      (node.data.id === previous || node.data.id === inspectedId));
    if (nodes.length) grid.redrawRows({ rowNodes: nodes });
  }, [inspectedId, readyGrid]);

  function resetFilters() {
    setScope({ kind: 'all' });
    setSearch('');
    readyGrid?.api.setFilterModel(null);
  }
  const rail = <DistributionRail items={items} label={categoryLabels[category]} scope={scope}
    select={next => { setScope(next); setProjectsOpen(false); setDrawer(false); }} />;
  function inspectVisible(grid: GridApi<EquipmentItem>) {
    setInspectedId(id => {
      if (grid.isDestroyed()) return id;
      if (id !== null && grid.getRowNode(String(id))?.rowIndex != null) return id;
      return grid.getDisplayedRowAtIndex(grid.getDisplayedRowCount() - 1)?.data?.id ?? null;
    });
  }
  function rental(row: EquipmentItem) {
    goToRental({ equipmentId: row.id, projectId: row.current_project_id, projectName: row.current_project });
  }
  function history(row: EquipmentItem) {
    setTab('transfers');
    setHistoryItem(row);
    setSelected([]);
    setDrawer(false);
  }
  useEffect(() => {
    if (!drawer || !enabled || dialog || !visible) return;
    function dismiss(event: KeyboardEvent) {
      if (event.key === 'Escape' && !event.defaultPrevented) setDrawer(false);
    }
    document.addEventListener('keydown', dismiss);
    return () => document.removeEventListener('keydown', dismiss);
  }, [drawer, enabled, dialog, visible]);
  const selectedIds = useMemo(() => new Set(selected.map(r => r.id)), [selected]);
  const selectedRows = useMemo(() => rows.filter(r => selectedIds.has(r.id)), [rows, selectedIds]);
  const transferRows = useMemo(() => {
    const records = transfers.data?.items ?? [];
    return historyItem ? records.filter(row => row.equipment_id === historyItem.id) : records;
  }, [transfers.data, historyItem]);

  useEffect(() => {
    if (!enabled || !targetIds || targetIds === resolved.current || !list.data) return;
    resolved.current = targetIds;
    const byId = new Map(list.data.items.map(item => [item.id, item]));
    const linked = targetIds.flatMap(id => {
      const item = byId.get(id);
      return item ? [item] : [];
    });
    const first = linked[0];
    if (!first) {
      setReceipt('在设备分布中找不到关联设备。');
      return;
    }
    const matches = linked.filter(item => item.item_category === first.item_category);
    setDestination({ category: first.item_category, ids: new Set(matches.map(item => item.id)) });
    setTab(first.item_category);
    setHistoryItem(null);
    if (tab !== first.item_category) setSelected([]);
    setSearch('');
    setScope(resolveJumpScope(matches));
    setInspectedId(first.id);
    setDrawer(false);
  }, [enabled, list.data, tab, targetIds]);

  useEffect(() => {
    const root = sheet.current;
    if (!enabled || !listTab || !root || !destination || destination === highlighted.current ||
        !readyGrid || readyGrid.category !== destination.category) return;
    const { api } = readyGrid;
    let highlightTimer = 0;
    function clearHighlight(clearLinked = false) {
      const ids = clearLinked ? new Set([...flashIds.current, ...linkedIds.current]) : flashIds.current;
      flashIds.current = new Set();
      if (clearLinked) linkedIds.current = new Set();
      if (!ids.size || api.isDestroyed()) return;
      const rendered = api.getRenderedNodes().filter(node => node.data && ids.has(node.data.id));
      if (rendered.length) api.redrawRows({ rowNodes: rendered });
    }
    const stop = whenEquipmentTargetReady(root, () => {
      if (api.isDestroyed() || !root.querySelector('.equipment-grid-slot .business-grid[data-layout-state="ready"]:not([inert])')) return false;
      const nodes = [...destination.ids].flatMap(id => api.getRowNode(String(id)) ?? []);
      const first = nodes[0];
      if (nodes.length !== destination.ids.size || !first) return false;
      if (nodes.some(node => node.rowIndex === null)) api.setFilterModel(null);
      if (first.rowIndex === null) return false;
      setInspectedId(first.data?.id ?? null);
      highlighted.current = destination;
      flashIds.current = destination.ids;
      if (destination.ids.size > 1) linkedIds.current = destination.ids;
      api.ensureNodeVisible(first, 'middle');
      api.redrawRows({ rowNodes: nodes });
      highlightTimer = window.setTimeout(clearHighlight, equipmentFlashDuration);
      return true;
    });
    return () => {
      stop();
      window.clearTimeout(highlightTimer);
      clearHighlight(true);
    };
  }, [destination, enabled, listTab, readyGrid]);

  useEffect(() => {
    const root = sheet.current;
    if (!enabled || !listTab || !root || targetIds || destination ||
        !readyGrid || readyGrid.category !== category || scrolledGrid.current === readyGrid.api) return;
    const { api } = readyGrid;
    const stop = whenEquipmentTargetReady(root, () => {
      if (api.isDestroyed() || !root.querySelector('.equipment-grid-slot .business-grid[data-layout-state="ready"]:not([inert])')) return false;
      const count = api.getDisplayedRowCount();
      scrolledGrid.current = api;
      if (count > 0) api.ensureIndexVisible(count - 1, 'bottom');
      return true;
    });
    return stop;
  }, [category, destination, enabled, listTab, readyGrid, targetIds]);

  const openSync = useCallback((id: number) => setDialog({ kind: 'sync', id }), []);
  const removeTransfer = useCallback((transfer: TransferRow) => setDialog({ kind: 'delete-transfer', transfer }), []);
  const { transferColumns, scrapColumns } = useHistoryColumns(scale, writableRef, openSync, removeTransfer);
  function updateSelection(grid: GridApi<EquipmentItem>) {
    const visible: EquipmentItem[] = [];
    grid.forEachNodeAfterFilter(node => {
      if (node.isSelected() && node.data) visible.push(node.data);
    });
    if (!selectedRows.length && visible.length) {
      const last = grid.getDisplayedRowAtIndex(grid.getDisplayedRowCount() - 1);
      if (last?.rowTop != null && last.rowTop < grid.getVerticalPixelRange().bottom) {
        requestAnimationFrame(() => {
          if (!grid.isDestroyed() && last.rowIndex !== null) grid.ensureIndexVisible(last.rowIndex, 'bottom');
        });
      }
    }
    setSelected(visible);
  }

  const columns = useMemo<ColDef<EquipmentItem>[]>(() => [
    ledgerColumn({ field: 'code', headerName: '工机具编号', ...contentWidth(196, 250, scale), cellClass: previewColumn.cellClass }, r => r.code),
    ledgerColumn({ field: 'name', headerName: '名称', ...contentWidth(64, 175, scale, 0.7), ...previewColumn }, r => r.name),
    ledgerColumn({ field: 'spec', headerName: '规格型号', ...contentWidth(80, 165, scale, 0.5), ...previewColumn }, r => r.spec),
    ledgerColumn({ hide: true, field: 'unit', headerName: '单位', ...contentWidth(52, 66, scale) }, r => r.unit),
    ...(category === 'turnover' ? [
      ledgerColumn<EquipmentItem>({ field: 'quantity', headerName: '数量', ...contentWidth(60, 76, scale) }, r => r.quantity, 'number'),
    ] : []),
    ...(scoped ? [] : [ledgerColumn<EquipmentItem>({
      field: 'current_project', headerName: '当前所在项目', ...contentWidth(104, 155, scale, 0.8), ...previewColumn,
      tooltipValueGetter: ({ data }) => data && projectTitle(data.current_project_disp, data.current_project_custom, data.current_project),
    }, r => r.current_project)]),
    ledgerColumn({ field: 'purchase_date', headerName: '购买日期', ...contentWidth(96, 110, scale) }, r => r.purchase_date ?? r.purchase_date_text, 'date'),
    ledgerColumn({
      hide: true, field: 'purchase_project', headerName: '购买项目', ...contentWidth(104, 150, scale),
      tooltipValueGetter: ({ data }) => data && projectTitle(data.purchase_project_disp, data.purchase_project_custom, data.purchase_project),
    }, r => r.purchase_project),
    ledgerColumn({
      hide: true, field: 'purchase_price', headerName: '购买价格', cellClass: 'ag-right-aligned-cell',
      ...numberColumnWidth(items.map(item => formatMoney(item.purchase_price)), scale, false, 0),
    }, r => r.purchase_price, 'number', formatMoney),
    ledgerColumn({ hide: true, field: 'status', headerName: '当前状态', ...contentWidth(88, 104, scale) }, r => statusLabels[r.status]),
    ledgerColumn({ hide: true, field: 'asset_scope', headerName: '资产归属', ...contentWidth(80, 94, scale) }, r => scopeLabels[r.asset_scope]),
    ledgerColumn({ field: 'in_rental', headerName: '列租赁表', ...contentWidth(92, 108, scale) }, r => flagLabels[r.in_rental]),
    ledgerColumn({
      colId: 'sync', headerName: '同步/待办', ...contentWidth(96, 112, scale),
      cellRenderer: IssueTag,
    }, r => issue(r.i8_sync_status) ? syncLabels[r.i8_sync_status] : null),
    ledgerColumn({ hide: true, field: 'remark', headerName: '备注', ...contentWidth(180, 440, scale, 2), ...previewColumn }, r => r.remark),
    {
      colId: 'actions', headerName: '操作', ...contentWidth(96, 108, scale), pinned: 'right',
      valueGetter: layoutCallback(p => p.data), valueFormatter: () => '',
      cellRenderer: rowActions<EquipmentItem>((row, lifetime) => {
        const disabled = !writableRef.current || row.status === 'scrapped';
        return [
          { text: '调拨', disabled, onClick: () => setDialog({ kind: 'transfer', items: [row] }) },
          { text: '更多', menu: true, onClick: event => {
            const anchor = event.currentTarget;
            if (anchor instanceof HTMLButtonElement) setMenu(previous => previous?.anchor === anchor ? null : { id: row.id, anchor, signal: lifetime.signal });
          } },
        ];
      }),
    },
  ], [category, items, scale, scoped]);

  const pending = problems.data;
  const retryable = pending && pending.equipment.length + pending.transfers.length > 0;
  return (
    <div className="equipment-sheet" ref={sheet}>
      <div data-page-chrome className="equipment-toolbar equipment-workspace-bar wb-toolbar">
        <Segmented value={tab} options={options(tabs)} onChange={value => {
          setTab(value as keyof typeof tabs);
          setScope({ kind: 'all' });
          setSearch('');
          setDrawer(false);
          setInspectedId(null);
          setSelected([]);
          setDestination(null);
          setHistoryItem(null);
        }} />
        <div className="equipment-actions equipment-toolbar-actions wb-toolbar-actions">
          <Button htmlType="button" onClick={() => setDialog({ kind: 'locations' })}>非系统项目维护</Button>
          {retryable && (
            <Button htmlType="button" disabled={!writable || action.busy} onClick={() => setDialog({ kind: 'retry-sync' })}>
              一键补同步 i8
            </Button>
          )}
          <Button htmlType="button" type={listTab ? 'default' : 'primary'} loading={action.busy} disabled={action.busy} onClick={() => void action.run(() => exportEquipment('distribution'), false)}>
            导出分布 Excel
          </Button>
          {listTab && <>
            <Button htmlType="button" type={selectedRows.length ? 'default' : 'primary'} disabled={!writable} onClick={() => setDialog({ kind: 'create', category })}>
              {category === 'equipment' ? '新增设备' : '新增周转材料'}
            </Button>
          </>}
        </div>
      </div>
      {tab === 'transfers' && historyItem && (
        <div className="equipment-history-scope">
          {historyItem.code}
          <Button htmlType="button" size="small" type="text" onClick={() => setHistoryItem(null)}>查看全部调拨</Button>
        </div>
      )}
      {receipt && (
        <div className="equipment-receipt" role="status">
          {receipt}{' '}<Button htmlType="button" type="text" size="small" onClick={() => setReceipt('')}>收起</Button>
        </div>
      )}
      {action.error && <div className="notice" role="alert">{action.error}</div>}
      {problems.error && <LoadState query={problems} />}
      {listTab && <>
        <LoadState query={list} />
        {list.data && <div className="equipment-dist-work">
          <div className="equipment-dist-shell">
            <aside className="equipment-dist-rail" inert={drawerOpen}>{rail}</aside>
            <div className="equipment-dist-main" inert={drawerOpen}>
              <div className="equipment-dist-search">
                <div className="equipment-dist-switch">
                  <Button htmlType="button" onClick={() => setProjectsOpen(true)}>切换项目</Button>
                  <strong>{scope.kind === 'project' ? scope.name : scope.kind === 'all' ? '全部' + categoryLabels[category] : '待核 / 待同步'}</strong>
                </div>
                <Input allowClear aria-label="搜索设备或项目" placeholder="搜编号、名称、规格、项目"
                  value={search} onChange={event => setSearch(event.target.value)} />
                {!inspected && <Button className="equipment-dist-reset" htmlType="button" onClick={resetFilters}>重置范围与搜索</Button>}
              </div>
              {projectsOpen && <LedgerModal title="切换项目" compact close={() => setProjectsOpen(false)}>{rail}</LedgerModal>}
              {selectedRows.length > 0 && <div className="equipment-bulk-bar">
                已选 {selectedRows.length} {category === 'equipment' ? '台' : '条'}
                <Button htmlType="button" type="text" onClick={() => readyGrid?.api.deselectAll()}>清空勾选</Button>
                <Button htmlType="button" type="primary" disabled={!writable} onClick={() => setDialog({ kind: 'transfer', items: selectedRows })}>
                  批量调拨 ({selectedRows.length})
                </Button>
              </div>}
              <BusinessGrid
                key={category}
                table={'equipment-' + category}
                label={tabs[tab]}
                rows={rows}
                columns={columns}
                rowId={rowId}
                domLayout="normal"
                scale={scale}
                measurement={distributionMeasurement}
                singleLine
                className="equipment-grid-slot"
                gridClassName="equipment-distribution-grid"
                grid={{
                  ...headerFilters,
                  rowBuffer: 3,
                  selectionColumnDef: { width: 36 * scale },
                  suppressCellFocus: false,
                  rowSelection: {
                    mode: 'multiRow', enableClickSelection: false, selectAll: 'filtered',
                    isRowSelectable: ({ data }) => !!data && data.status !== 'scrapped',
                  },
                  onGridReady: ({ api }) => api.setGridAriaProperty('label', tabs[tab]),
                  rowClassRules: {
                    'equipment-inspected-row': ({ data }) => !!data && data.id === inspectedId,
                    'equipment-flash-row': ({ data }) => !!data && flashIds.current.has(data.id),
                    'equipment-linked-row': ({ data }) => !!data && linkedIds.current.has(data.id),
                  },
                  onFirstDataRendered: ({ api }) => { setReadyGrid({ category, api }); inspectVisible(api); },
                  onRowDataUpdated: ({ api }) => inspectVisible(api),
                  onRowClicked: ({ data, event }) => {
                    if (!data || (event?.target instanceof Element && event.target.closest('button, .ag-selection-checkbox, .ag-checkbox, [col-id="actions"]'))) return;
                    setInspectedId(data.id);
                    if (inspector.current && getComputedStyle(inspector.current).position === 'absolute') {
                      returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
                      setDrawer(true);
                    }
                  },
                  onSelectionChanged: event => updateSelection(event.api),
                  onFilterChanged: event => { updateSelection(event.api); inspectVisible(event.api); },
                }}
              />
            </div>
            {drawerOpen && <div className="equipment-dist-backdrop" aria-hidden="true" onClick={() => setDrawer(false)} />}
            <aside ref={inspector} className="equipment-dist-inspector" aria-label="设备详情" data-open={drawerOpen}>
              {inspected ? <DistributionInspector key={inspected.id} item={inspected} edits={edits}
                transfers={transfers.data?.items} transferState={<LoadState query={transfers} />}
                openDialog={setDialog} rental={() => rental(inspected)} history={() => history(inspected)}
                close={() => setDrawer(false)} /> : <div className="equipment-dist-empty">
                  <p>暂无匹配设备</p>
                  <Button htmlType="button" onClick={resetFilters}>重置范围与搜索</Button>
                </div>}
            </aside>
          </div>
          <DelegatedCellPreview key={category + '-preview'} sheet={sheet} active={enabled && visible && !dialog} />
        </div>}
      </>}
      {tab === 'transfers' && <>
        <LoadState query={transfers} />
        {transfers.data && (
          <ReadGrid table="equipment-transfers" label="调拨记录" rows={transferRows} columns={transferColumns}
            rowId={rowId} domLayout="normal" scale={scale} className="equipment-grid-slot" grid={{ ...headerFilters, onGridReady: event => { transferGrid.current = event.api; event.api.setGridAriaProperty('label', tabs.transfers); } }} />
        )}
      </>}
      {tab === 'scraps' && <>
        <LoadState query={scraps} />
        {scraps.data && (
          <ReadGrid table="equipment-scraps" label="报废记录" rows={scraps.data.items} columns={scrapColumns}
            rowId={rowId} domLayout="normal" scale={scale} className="equipment-grid-slot" grid={{ ...headerFilters, onGridReady: ({ api }) => api.setGridAriaProperty('label', tabs.scraps) }} />
        )}
      </>}
      {menu && listTab && visible && enabled && <Dropdown open trigger={['click']} onOpenChange={open => { if (!open) setMenu(null); }}
        menu={{ items: [...moreActions, { key: 'scrap', label: '登记报废', danger: true,
          disabled: !writable || rows.find(row => row.id === menu.id)?.status === 'scrapped' }], onClick: ({ key }) => {
          const row = readyGrid && !readyGrid.api.isDestroyed() ? readyGrid.api.getRowNode(String(menu.id))?.data : undefined;
          if (!row) { setMenu(null); return; }
          if (key === 'rental') rental(row);
          if (key === 'sync') openSync(row.id);
          if (key === 'transfers') history(row);
          if (key === 'scrap' && writable && row.status !== 'scrapped') setDialog({ kind: 'scrap', item: row });
          setMenu(null);
        } }}><MenuAnchor anchor={menu.anchor} /></Dropdown>}
      {dialog && (
        <EquipmentDialog key={dialog.kind} state={dialog} close={() => setDialog(null)}
          done={msg => { setReceipt(msg); setDialog(null); }} />
      )}
    </div>
  );
}
