import { useCallback, useContext, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import type { Ref, RefObject } from 'react';
import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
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
import { I8ConnectionWaitStatus, useI8ActionWait, useI8Session } from '@/shared/i8/i8-session';
import { MotionAccess } from '@/shared/ui/workspace-motion';
import {
  flagLabels,
  formatMoney,
  issue,
  ledgerColumn,
  LoadState,
  options,
  projectTitle,
  retrySyncFeedback,
  rowId,
  scopeLabels,
  statusLabels,
  syncLabels,
  useAccess,
  useLedgerAction,
  useLedgerQuery,
} from './equipment-ui';

const tabs = { equipment: '工机具分布', transfers: '调拨记录', scraps: '报废记录', turnover: '周转材料' };
const categoryLabels = { equipment: '工机具', turnover: '周转材料' };
const emptyItems: EquipmentItem[] = [];
const moreActions = [
  { key: 'transfers', label: '查看调拨记录' },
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
    ledgerColumn({ field: 'name', headerName: '名称', ...contentWidth(108, 175, scale, 0.7) }, r => r.name),
    ledgerColumn({ field: 'spec', headerName: '规格型号', ...contentWidth(92, 165, scale, 0.5) }, r => r.spec),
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
      colId: 'sync', headerName: '同步状态', ...contentWidth(80, 98, scale),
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
    ledgerColumn({ field: 'name', headerName: '名称', ...contentWidth(108, 175, scale, 0.7) }, r => r.name),
    ledgerColumn({ field: 'spec', headerName: '规格型号', ...contentWidth(92, 165, scale, 0.5) }, r => r.spec),
    ledgerColumn({ field: 'quantity', headerName: '数量', ...contentWidth(60, 76, scale) }, r => r.quantity, 'number'),
    ledgerColumn({
      field: 'original_project', headerName: '原所在项目', ...contentWidth(108, 155, scale),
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
  const [only, setOnly] = useState(false);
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
  const [receiptTone, setReceiptTone] = useState<'status' | 'alert'>('status');
  const [retrying, setRetrying] = useState(false);
  const [retryCount, setRetryCount] = useState(0);
  const cancelledWait = useRef(false);
  const [destination, setDestination] = useState<DistributionTarget | null>(null);
  const [readyGrid, setReadyGrid] = useState<{ category: ItemCategory; api: GridApi<EquipmentItem> } | null>(null);
  const sheet = useRef<HTMLDivElement>(null);
  const resolved = useRef<readonly number[] | null>(null);
  const highlighted = useRef<DistributionTarget | null>(null);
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
  const { readNotice } = useI8Session();
  const { waiting, cancelWaiting, runWhenReady } = useI8ActionWait(tab);
  const listTab = tab === 'equipment' || tab === 'turnover';
  const category: ItemCategory = tab === 'turnover' ? 'turnover' : 'equipment';
  const list = useLedgerQuery(['list'], () => api.list({ include_scrapped: true }), listTab || !!targetIds);
  const transfers = useLedgerQuery(['transfers'], () => api.transfers({}), tab === 'transfers');
  const scraps = useLedgerQuery(['scraps'], () => api.scraps({}), tab === 'scraps');
  const problems = useLedgerQuery(['sync-issues'], api.issues);
  const items = useMemo(() => (list.data?.items ?? emptyItems).filter(r =>
    r.item_category === category && (r.status !== 'scrapped' || destination?.ids.has(r.id))
  ), [list.data, category, destination]);
  const issues = useMemo(() => items.filter(r => issue(r.i8_sync_status)), [items]);
  const rows = only ? issues : items;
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
    if (matches.some(item => !issue(item.i8_sync_status))) setOnly(false);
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

  const openSync = useCallback((id: number) => setDialog({ kind: 'sync', id }), []);
  const removeTransfer = useCallback((transfer: TransferRow) => setDialog({ kind: 'delete-transfer', transfer }), []);
  const { transferColumns, scrapColumns } = useHistoryColumns(scale, writableRef, openSync, removeTransfer);
  function updateSelection(grid: GridApi<EquipmentItem>) {
    const visible: EquipmentItem[] = [];
    grid.forEachNodeAfterFilter(node => {
      if (node.isSelected() && node.data) visible.push(node.data);
    });
    setSelected(visible);
  }

  const columns = useMemo<ColDef<EquipmentItem>[]>(() => [
    ledgerColumn({ field: 'code', headerName: '工机具编号', ...contentWidth(165, 225, scale), ...previewColumn }, r => r.code),
    ledgerColumn({ field: 'name', headerName: '名称', ...contentWidth(108, 175, scale, 0.7), ...previewColumn }, r => r.name),
    ledgerColumn({ field: 'spec', headerName: '规格型号', ...contentWidth(92, 165, scale, 0.5), ...previewColumn }, r => r.spec),
    ledgerColumn({ field: 'unit', headerName: '单位', ...contentWidth(52, 66, scale) }, r => r.unit),
    ...(category === 'turnover' ? [
      ledgerColumn<EquipmentItem>({ field: 'quantity', headerName: '数量', ...contentWidth(60, 76, scale) }, r => r.quantity, 'number'),
    ] : []),
    ledgerColumn({ field: 'purchase_date', headerName: '购买日期', ...contentWidth(96, 110, scale) }, r => r.purchase_date ?? r.purchase_date_text, 'date'),
    ledgerColumn({
      field: 'purchase_project', headerName: '购买项目', ...contentWidth(104, 150, scale),
      tooltipValueGetter: ({ data }) => data && projectTitle(data.purchase_project_disp, data.purchase_project_custom, data.purchase_project),
    }, r => r.purchase_project),
    ledgerColumn({
      field: 'purchase_price', headerName: '购买价格', cellClass: 'ag-right-aligned-cell',
      ...numberColumnWidth(items.map(item => formatMoney(item.purchase_price)), scale, false, 0),
    }, r => r.purchase_price, 'number', formatMoney),
    ledgerColumn({
      field: 'current_project', headerName: '当前所在项目', ...contentWidth(108, 155, scale),
      tooltipValueGetter: ({ data }) => data && projectTitle(data.current_project_disp, data.current_project_custom, data.current_project),
    }, r => r.current_project),
    ledgerColumn({ field: 'status', headerName: '当前状态', ...contentWidth(88, 104, scale) }, r => statusLabels[r.status]),
    ledgerColumn({ field: 'asset_scope', headerName: '资产归属', ...contentWidth(80, 94, scale) }, r => scopeLabels[r.asset_scope]),
    ledgerColumn({ field: 'in_rental', headerName: '列租赁表', ...contentWidth(72, 86, scale) }, r => flagLabels[r.in_rental]),
    ledgerColumn({
      colId: 'sync', headerName: '同步/待办', ...contentWidth(80, 98, scale),
      cellRenderer: IssueTag,
    }, r => issue(r.i8_sync_status) ? syncLabels[r.i8_sync_status] : null),
    ledgerColumn({ field: 'remark', headerName: '备注', ...contentWidth(180, 440, scale, 2), ...previewColumn }, r => r.remark),
    {
      colId: 'actions', headerName: '操作', ...contentWidth(196, 218, scale), pinned: 'right',
      valueGetter: layoutCallback(p => p.data), valueFormatter: () => '',
      cellRenderer: rowActions<EquipmentItem>((row, lifetime) => {
        const disabled = !writableRef.current || row.status === 'scrapped';
        return [
          { text: '调拨', disabled, onClick: () => setDialog({ kind: 'transfer', items: [row] }) },
          { text: '编辑', disabled, onClick: () => setDialog({ kind: 'edit', item: row }) },
          { text: '报废', disabled, danger: true, onClick: () => setDialog({ kind: 'scrap', item: row }) },
          { text: '更多', menu: true, onClick: event => {
            const anchor = event.currentTarget;
            if (anchor instanceof HTMLButtonElement) setMenu(previous => previous?.anchor === anchor ? null : { id: row.id, anchor, signal: lifetime.signal });
          } },
        ];
      }),
    },
  ], [category, items, scale]);

  const pending = problems.data;
  const retryable = pending && pending.equipment.length + pending.transfers.length > 0;
  return (
    <div className="equipment-sheet" ref={sheet}>
      <div data-page-chrome className="equipment-toolbar equipment-workspace-bar">
        <Segmented value={tab} options={options(tabs)} onChange={value => {
          setTab(value as keyof typeof tabs);
          setSelected([]);
          setDestination(null);
          setHistoryItem(null);
        }} />
        <div className="equipment-actions equipment-toolbar-actions">
          {listTab && <Checkbox checked={only} onChange={event => setOnly(event.target.checked)}>
            仅看异常/待同步{issues.length ? ' (' + issues.length + ')' : ''}
          </Checkbox>}
          {retryable && (
            <Button loading={retrying} disabled={!writable || action.busy} onClick={() => {
              const linked = new Set(pending.transfers.map(t => t.equipment_id));
              const equipmentIds = pending.equipment.filter(i => !linked.has(i.id)).map(i => i.id);
              const transferIds = pending.transfers.map(t => t.id);
              const totalCount = equipmentIds.length + transferIds.length;
              if (!totalCount) {
                setReceiptTone('status');
                setReceipt('当前没有需要补同步的设备或调拨记录。');
                return;
              }
              void action.run(async () => {
                setReceipt('');
                setReceiptTone('status');
                cancelledWait.current = false;
                setRetryCount(totalCount);
                setRetrying(true);
                try {
                  const r = await runWhenReady(choice => api.retry({
                    equipment_ids: equipmentIds,
                    transfer_ids: transferIds,
                  }, choice));
                  if (!r) {
                    if (cancelledWait.current) {
                      setReceiptTone('status');
                      setReceipt('已取消本次 i8 补同步等待。');
                    } else {
                      setReceiptTone('alert');
                      setReceipt(readNotice() || 'i8 连接未就绪，本次补同步未执行，请检查 i8 连接状态后重试。');
                    }
                    return;
                  }
                  const feedback = retrySyncFeedback([...r.equipment, ...r.transfers], 'i8 补同步结果：');
                  setReceiptTone(feedback.alert ? 'alert' : 'status');
                  setReceipt(feedback.text);
                } finally {
                  setRetrying(false);
                }
              });
            }}>
              {retrying ? (waiting ? '正在连接 i8…' : `正在补同步 i8 (${retryCount})…`) : '一键补同步 i8'}
            </Button>
          )}
          {listTab && <>
            <Button disabled={!writable || !selectedRows.length} onClick={() => setDialog({ kind: 'transfer', items: selectedRows })}>
              批量调拨{selectedRows.length ? ' (' + selectedRows.length + ')' : ''}
            </Button>
            <Button type="primary" disabled={!writable} onClick={() => setDialog({ kind: 'create', category })}>
              {category === 'equipment' ? '新增设备' : '新增周转材料'}
            </Button>
          </>}
          <Button onClick={() => setDialog({ kind: 'locations' })}>非系统项目维护</Button>
          <Button disabled={action.busy} onClick={() => void action.run(() => exportEquipment('distribution'), false)}>
            导出分布 Excel
          </Button>
        </div>
      </div>
      {tab === 'transfers' && historyItem && (
        <div className="equipment-history-scope">
          {historyItem.code}
          <Button size="small" type="text" onClick={() => setHistoryItem(null)}>查看全部调拨</Button>
        </div>
      )}
      {waiting && <div className="equipment-sync-wait">
        <I8ConnectionWaitStatus />
        <Button onClick={() => { cancelledWait.current = true; cancelWaiting(); }}>取消等待</Button>
      </div>}
      {retrying && !waiting && (
        <div className="equipment-receipt" role="status">
          正在向 i8 补同步 {retryCount} 项，请稍候…
        </div>
      )}
      {receipt && !retrying && (
        <div className={receiptTone === 'alert' ? 'equipment-receipt equipment-receipt-alert' : 'equipment-receipt'} role={receiptTone}>
          {receipt}{' '}<Button type="text" size="small" onClick={() => setReceipt('')}>收起</Button>
        </div>
      )}
      {action.error && <div className="equipment-receipt equipment-receipt-alert" role="alert">{action.error}</div>}
      {problems.error && <LoadState query={problems} />}
      {listTab && <>
        <LoadState query={list} />
        {list.data && <>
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
              suppressCellFocus: false,
              rowSelection: {
                mode: 'multiRow', enableClickSelection: false, selectAll: 'filtered',
                isRowSelectable: ({ data }) => !!data && data.status !== 'scrapped',
              },
              rowClassRules: {
                'equipment-flash-row': ({ data }) => !!data && flashIds.current.has(data.id),
                'equipment-linked-row': ({ data }) => !!data && linkedIds.current.has(data.id),
              },
              onFirstDataRendered: ({ api }) => setReadyGrid({ category, api }),
              onSelectionChanged: event => updateSelection(event.api),
              onFilterChanged: event => updateSelection(event.api),
            }}
          />
          <DelegatedCellPreview key={category + '-preview'} sheet={sheet} active={enabled && visible && !dialog} />
        </>}
      </>}
      {tab === 'transfers' && <>
        <LoadState query={transfers} />
        {transfers.data && (
          <ReadGrid table="equipment-transfers" label="调拨记录" rows={transferRows} columns={transferColumns}
            rowId={rowId} domLayout="normal" scale={scale} className="equipment-grid-slot" grid={{ ...headerFilters, onGridReady: event => { transferGrid.current = event.api; } }} />
        )}
      </>}
      {tab === 'scraps' && <>
        <LoadState query={scraps} />
        {scraps.data && (
          <ReadGrid table="equipment-scraps" label="报废记录" rows={scraps.data.items} columns={scrapColumns}
            rowId={rowId} domLayout="normal" scale={scale} className="equipment-grid-slot" grid={headerFilters} />
        )}
      </>}
      {menu && listTab && visible && enabled && <Dropdown open trigger={['click']} onOpenChange={open => { if (!open) setMenu(null); }}
        menu={{ items: moreActions, onClick: ({ key }) => {
          const row = readyGrid && !readyGrid.api.isDestroyed() ? readyGrid.api.getRowNode(String(menu.id))?.data : undefined;
          if (!row) { setMenu(null); return; }
          if (key === 'rental') goToRental({ equipmentId: row.id, projectId: row.current_project_id, projectName: row.current_project });
          if (key === 'sync') openSync(row.id);
          if (key === 'transfers') { setTab('transfers'); setHistoryItem(row); setSelected([]); }
          setMenu(null);
        } }}><MenuAnchor anchor={menu.anchor} /></Dropdown>}
      {dialog && (
        <EquipmentDialog key={dialog.kind} state={dialog} close={() => setDialog(null)}
          done={msg => { setReceipt(msg); setDialog(null); }} />
      )}
    </div>
  );
}
