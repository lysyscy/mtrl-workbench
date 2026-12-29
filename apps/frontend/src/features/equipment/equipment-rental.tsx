import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { FocusEvent, ReactNode } from 'react';
import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
import Input from 'antd/es/input';
import Dropdown from 'antd/es/dropdown';
import dayjs from 'dayjs';
import type { ColDef, GridApi, GridReadyEvent, ICellRendererParams } from 'ag-grid-community';
import { BusinessGrid } from '@/shared/grid/business-grid';
import { rowsInOrder, useGridRowDrag } from '@/shared/grid/use-grid-row-drag';
import { equipmentApi as api, exportEquipment } from './equipment-api';
import type { Billing, Choice, Pending, RentalLine } from './equipment-api';
import { equipmentFlashDuration, whenEquipmentTargetReady } from './equipment-navigation';
import type { RentalTarget } from './equipment-navigation';
import { ProjectAdjustmentMenu, RentalAdjustmentDialogs, RentalConfirmationDialog } from './equipment-rental-dialogs';
import type { RentalAdjustment } from './equipment-rental-dialogs';
import { ProjectSignals, RentalProjectQueue } from './equipment-rental-queue';
import type { QueueProps } from './equipment-rental-queue';
import {
  activeRentalProject, canEditRentalQuantity, cellErrorMessage, findEquipmentRentalLine, reconcileCellStates,
  reconcileEditingRow, rentalCellKey, rentalGroupKey, rentalProject, rentalQueue, reorderRentalProjects,
  rentalEquipmentIds, visibleRentalLines, parsePendingMeta, groupPendingRentalLines, suggestedPendingBatch, suggestedPendingChoice,
} from './equipment-rental-model';
import type {
  RentalBucket, RentalCellDrafts, RentalCellDraft, RentalInlineField, RentalEditField, RentalEditingRow,
  RentalProject, RentalQueueMode,
} from './equipment-rental-model';
import { pageGridGeometry } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { EllipsisText } from '@/shared/grid/grid-text';
import {
  DateField, formatNum, formatMoney, invalidateRentalConsumers, LedgerModal,
  LoadState, rowId, useAccess, useLedgerAction, useLedgerQuery,
} from './equipment-ui';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { useQueryClient } from '@tanstack/react-query';

const billing = { normal: '正常计租', skip_month: '本月不计租', stopped: '从租赁表删除', blank: '暂不计租' };
const regularBilling: readonly Billing[] = ['normal', 'skip_month', 'blank'];
const choices: Record<Exclude<Pending, 'none'>, [Choice, string][]> = {
  transfer_attribution: [['from_project', '归调出'], ['to_project', '归调入']],
  new_purchase_start: [['this_month', '当月起收'], ['next_month', '次月起收']],
  scrap_stop: [['stop_this_month', '本月停收'], ['charge_this_month', '本月照收']],
};
const rowSelector = (id: number) => '.ag-row[row-id="' + id + '"]';
const subtotalId = -1;

type RentalActions = {
  locked: boolean;
  editing: RentalEditingRow | null;
  cells: RentalCellDrafts;
  activeKey: string | null;
  uncertain: boolean;
  start: (row: RentalLine, field: RentalEditField) => void;
  change: (row: RentalLine, field: RentalInlineField, draft: string) => void;
  saveCell: (row: RentalLine, field: RentalInlineField, retry?: boolean) => void;
  cancelCell: (lineId: number, field: RentalInlineField) => void;
  adjustLine: (row: RentalLine) => void;
  act: (fn: () => Promise<unknown>) => Promise<void>;
  goToDistribution: (ids: readonly number[]) => void;
};
const RentalContext = createContext<RentalActions | null>(null);
type Cell = ICellRendererParams<RentalLine>;

function Note({ data: row, node, api: grid }: Cell) {
  const field = 'distribution_note';
  const actions = useContext(RentalContext);
  const editor = useRef<HTMLDivElement>(null);
  const expanded = useRef(false);
  const cell = row && actions?.cells[rentalCellKey(row.id, field)];
  const saving = !!row && actions?.activeKey === rentalCellKey(row.id, field);
  const error = cellErrorMessage(cell);
  useLayoutEffect(() => {
    if (!grid) return;
    const lineId = row?.id;
    const adjust = () => {
      if (grid.isDestroyed()) return;
      const content = editor.current;
      if (error && content) {
        const cellElement = content.closest('.ag-cell');
        if (!cellElement) return;
        const style = getComputedStyle(cellElement);
        const height = Math.ceil(content.getBoundingClientRect().height + parseFloat(style.paddingTop) + parseFloat(style.paddingBottom) + 1);
        if (height <= (node.rowHeight ?? 0)) return;
        expanded.current = true;
        node.setRowHeight(height);
        grid.onRowHeightChanged();
        return;
      }
      if (!expanded.current) return;
      expanded.current = false;
      grid.resetRowHeights();
      if (lineId == null) return;
      const rowElement = content?.closest(rowSelector(lineId));
      const alerts = rowElement?.querySelectorAll('.equipment-edit-cell:has([role="alert"])');
      if (!alerts?.length) return;
      let max = 0;
      for (const box of alerts) {
        const cellElement = box.closest('.ag-cell');
        if (!cellElement) continue;
        const style = getComputedStyle(cellElement);
        max = Math.max(max, Math.ceil(box.getBoundingClientRect().height + parseFloat(style.paddingTop) + parseFloat(style.paddingBottom) + 1));
      }
      if (max > (node.rowHeight ?? 0)) {
        node.setRowHeight(max);
        grid.onRowHeightChanged();
      }
    };
    const frame = requestAnimationFrame(adjust);
    return () => cancelAnimationFrame(frame);
  }, [error, grid, node, row?.id, actions?.uncertain]);
  useEffect(() => () => {
    if (!expanded.current || !grid || grid.isDestroyed()) return;
    expanded.current = false;
    requestAnimationFrame(() => { if (!grid.isDestroyed()) grid.resetRowHeights(); });
  }, [grid]);
  if (node.rowPinned || !row || !actions) return null;
  const editing = Boolean(grid) && !actions.locked && actions.editing?.lineId === row.id;
  const inputLabel = row.name + ' 分布';
  if (editing || error || (grid && saving)) {
    return <div ref={editor} className="equipment-edit-cell">
      <Input size="small" aria-label={inputLabel} data-editor-field={field}
        value={cell?.draft ?? row.distribution_note ?? ''}
        disabled={actions.locked || saving}
        onFocus={() => { if (!editing) actions.start(row, field); }}
        onChange={event => actions.change(row, field, event.target.value)}
        onBlur={() => { if (grid) actions.saveCell(row, field); }}
        onPressEnter={event => {
          if (!event.nativeEvent.isComposing && event.keyCode !== 229) event.currentTarget.blur();
        }}
      />
      {error && !actions.uncertain && <span role="alert">
        {error}
        <Button size="small" disabled={actions.locked} onMouseDown={event => event.preventDefault()}
          onClick={() => actions.saveCell(row, field, true)}>重试</Button>
        <Button size="small" onMouseDown={event => event.preventDefault()}
          onClick={() => actions.cancelCell(row.id, field)}>取消修改</Button>
      </span>}
    </div>;
  }
  const shown = row.distribution_note ? <EllipsisText text={row.distribution_note} /> : '—';
  return actions.locked || !grid ? shown
    : <button type="button" className="equipment-cell-edit" aria-label={'编辑' + inputLabel}
      onClick={() => actions.start(row, field)}>{shown}</button>;
}

function Decision({ data: row, node, api: grid }: Cell) {
  const actions = useContext(RentalContext);
  if (node.rowPinned || !row || !actions) return null;
  const pending = row.pending_action_type;
  const meta = parsePendingMeta(row);
  const label = row.name + ' 本月计租';
  const status = pending === 'none' ? billing[row.billing_status] : `待定·${pending === 'transfer_attribution' ? '调拨' : pending === 'new_purchase_start' ? '新购起收' : '报废停收'}${meta.queue.length ? ` +${meta.queue.length}` : ''}`;
  const menu = [
    ...(pending === 'none' ? [] : [
      {
        key: 'pending',
        label: <span className="equipment-dropdown-note">{pending === 'transfer_attribution' ? `${meta.from_project ?? '未知'} → ${meta.to_project ?? '未知'} · ${meta.transfer_date ?? '日期未明'}` : pending === 'new_purchase_start' ? `购入 ${meta.purchase_date ?? '日期未明'}` : `报废 ${meta.scrap_date ?? '日期未明'}`}</span>,
        disabled: true,
      },
      ...choices[pending].map(([value, text]) => ({ key: value, label: text + (suggestedPendingChoice(row) === value ? '（建议）' : '') })),
      { type: 'divider' as const },
    ]),
    ...regularBilling.map(value => ({ key: value, label: billing[value], disabled: value === row.billing_status })),
    { type: 'divider' as const },
    { key: 'stopped', label: billing.stopped, danger: true, disabled: row.billing_status === 'stopped' },
  ];
  const onClick = ({ key }: { key: string }) => {
    if (key in billing) void actions.act(() => api.patchLine(row.id, { billing_status: key as Billing }));
    else void actions.act(() => api.resolve(row.id, key as Choice));
  };
  const tag = <span className={'equipment-status-tag equipment-status-' + (pending === 'none' ? row.billing_status : 'pending')} aria-label={label}>{status}</span>;
  return actions.locked || !grid ? tag : <Dropdown trigger={['click']} menu={{ items: menu, onClick }}><button type="button" className="equipment-cell-edit equipment-status-trigger">{tag}</button></Dropdown>;
}

function RentalPendingBand({ project, actions }: { project: RentalProject; actions: RentalActions }) {
  const [expanded, setExpanded] = useState(true);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const groups = useMemo(() => groupPendingRentalLines(project.group.lines), [project.group.lines]);
  useEffect(() => { setExpanded(true); setOpenGroups({}); }, [project.key]);
  const suggested = suggestedPendingBatch(project.group.lines);
  const resolve = (items: { line_id: number; choice: Choice }[]) => {
    const [single] = items;
    void actions.act(() => (items.length === 1 && single ? api.resolve(single.line_id, single.choice) : api.resolveBatch(items)));
  };
  return <div className="equipment-pending-band">
    <div className="equipment-pending-bar"><strong>{project.pendingCount} 项待定（{groups.length} 组）</strong><Button size="small" type="link" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>{expanded ? '收起' : '展开处理'}</Button>{suggested.length > 0 && !actions.locked && <Button type="primary" size="small" onClick={() => resolve(suggested)}>{suggested.length === project.pendingCount ? '按建议一键处理' : '按建议处理调拨'}（{suggested.length} 项）</Button>}</div>
    {expanded && <div className="equipment-pending-groups">{groups.map(group => {
      const groupOpen = Boolean(openGroups[group.key]);
      return <div className="equipment-pending-group" key={group.key}>
        <span className="equipment-pending-summary"><b>{group.kind === 'transfer_attribution' ? '调拨' : group.kind === 'new_purchase_start' ? '新购起收' : '报废停收'}</b> {group.lines.length} 台 · {group.name}{group.spec ? ` · ${group.spec}` : ''} · {group.summary}{group.hasQueue && <em>含串行待办</em>}{group.lines.length > 1 && <Button size="small" type="link" aria-expanded={groupOpen} onClick={() => setOpenGroups(prev => ({ ...prev, [group.key]: !prev[group.key] }))}>{groupOpen ? '收起逐台' : '展开逐台'}</Button>}</span>
        {choices[group.kind].map(([choice, text]) => <Button key={choice} size="small" disabled={actions.locked} type={group.suggestedChoice === choice ? 'primary' : 'default'} onClick={() => resolve(group.lines.map(line => ({ line_id: line.id, choice })))}>{text}{group.suggestedChoice === choice ? '（建议）' : ''}</Button>)}
        {groupOpen && <div className="equipment-pending-sublist">{group.lines.map((line, index) => <div className="equipment-pending-subitem" key={line.id}><span>#{index + 1} · {line.name}{line.spec ? ` ${line.spec}` : ''} · 单价 {formatMoney(line.unit_price)}</span><span className="equipment-actions">{choices[group.kind].map(([choice, text]) => <Button key={choice} size="small" disabled={actions.locked} onClick={() => resolve([{ line_id: line.id, choice }])}>{text}</Button>)}</span></div>)}</div>}
      </div>;
    })}</div>}
  </div>;
}

function EquipmentName({ data, node, api: grid }: Cell) {
  const actions = useContext(RentalContext);
  if (node.rowPinned || !data) return data?.name;
  const ids = rentalEquipmentIds(data);
  if (!ids.length || !grid || !actions) return <EllipsisText text={data.name} />;
  const title = ids.length === 1 ? '定位到设备分布' : `定位到设备分布（${ids.length} 台）`;
  return <button type="button" className="equipment-row-link" title={title}
    onClick={() => actions.goToDistribution(ids)}><EllipsisText text={data.name} /></button>;
}
function NumericCell({ data, node, api: grid, value, field }: Cell & { field: 'quantity' | 'unit_price' }) {
  const actions = useContext(RentalContext);
  const text = field === 'quantity' ? formatNum(value) : formatMoney(value);
  if (node.rowPinned || !data) return text;
  const writable = Boolean(grid && actions && !actions.locked);
  const editable = field === 'unit_price' || canEditRentalQuantity(data);
  return writable && editable ? <button type="button" className="equipment-cell-edit equipment-cell-edit-num" aria-label={`调整 ${data.name} ${field === 'quantity' ? '数量与单价' : '单价'}`} onClick={() => actions?.adjustLine(data)}>{text}</button> : text;
}

const rentalColumns: ColDef<RentalLine>[] = [
  {
    colId: 'sequence', headerName: '序号', wrapText: false, rowDrag: p => !p.node?.rowPinned,
    ...contentColumn<RentalLine>('bounded', (row, measure) => measure.text(row.row_sort_order + 1, { tabular: true }) + measure.px(37),
      measure => measure.px(60)),
    valueGetter: layoutCallback(p => p.node?.rowPinned ? null : (p.node?.rowIndex ?? 0) + 1),
  },
  {
    field: 'name', headerName: '名称', cellRenderer: EquipmentName,
    ...contentColumn<RentalLine>('demand', undefined, measure => measure.px(84)),
    tooltipValueGetter: p => p.data?.source_row ? '租赁底稿行 ' + p.data.source_row : p.value,
  },
  {
    field: 'spec', headerName: '规格型号',
    ...contentColumn<RentalLine>('demand', undefined, measure => measure.px(66)),
    cellRenderer: ({ value }: Cell) => typeof value === 'string' ? <EllipsisText text={value} /> : null,
  },
  { field: 'unit', headerName: '单位', ...contentColumn<RentalLine>('bounded') },
  {
    field: 'quantity', headerName: '数量', cellClass: 'money', cellRenderer: (p: Cell) => <NumericCell {...p} field="quantity" />,
    valueFormatter: ({ value, node }) => node?.rowPinned ? '' : formatNum(value),
    ...contentColumn<RentalLine>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(formatNum(row.quantity), { tabular: true }) + measure.px(12),
      measure => measure.px(49)),
  },
  {
    field: 'unit_price', headerName: '租赁单价(元)', cellClass: 'money', cellRenderer: (p: Cell) => <NumericCell {...p} field="unit_price" />,
    valueFormatter: ({ value, node }) => node?.rowPinned ? '' : formatMoney(value),
    ...contentColumn<RentalLine>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(formatMoney(row.unit_price), { tabular: true }) + measure.px(12),
      measure => measure.px(82)),
  },
  {
    field: 'amount', headerName: '金额(元)', cellClass: 'money',
    ...contentColumn<RentalLine>('bounded', (row, measure, pinned) => measure.text(formatMoney(row.amount), { weight: pinned ? 600 : 400, tabular: true }) + measure.px(3)),
    valueFormatter: ({ value }) => formatMoney(value),
  },
  { field: 'category_label', headerName: '类别', ...contentColumn<RentalLine>('bounded') },
  {
    field: 'distribution_note', headerName: '分布', cellRenderer: Note,
    ...contentColumn<RentalLine>('demand', (row, measure, pinned) => pinned ? 0 : measure.text(row.distribution_note), measure => measure.px(72)),
  },
  {
    colId: 'billing', headerName: '本月计租', cellRenderer: Decision,
    ...contentColumn<RentalLine>('bounded', undefined, measure => Math.max(
      measure.text('待定·新购起收 +99') + measure.px(16),
      measure.buttons(['当月起收', '次月起收']), measure.px(168),
    )),
  },
];

type RentalJump = { target: RentalTarget; projectKey: string; lineId: number | null };
function ProjectGrid({ project, month, only, scale, actions, adjustments, adjustingLine, finishEditing, jump, located, clearJump }: {
  project: RentalProject;
  month: string;
  only: boolean;
  scale: number;
  actions: RentalActions;
  adjustments: ReactNode;
  adjustingLine: boolean;
  finishEditing: () => void;
  jump: RentalJump | null;
  located: (target: RentalTarget) => void;
  clearJump: (target: RentalTarget) => void;
}) {
  const { group } = project;
  const root = useRef<HTMLElement>(null);
  const gridApi = useRef<GridApi<RentalLine> | null>(null);
  const [naturalHeight, setNaturalHeight] = useState(0);
  const { rowHeight, headerHeight } = pageGridGeometry(scale);
  const drag = useGridRowDrag<RentalLine>({
    disabled: actions.locked || only || actions.editing !== null || project.savingCount > 0,
    sourceId: row => row.id,
    targetId: (_source, target) => target.id === subtotalId ? null : target.id,
    orderFor: () => group.lines.map(row => row.id),
    save: (_, __, ids) => actions.act(() => api.reorder(month, group.project_id, group.project_name, ids)),
  });
  const order = drag.preview?.order;
  const rows = useMemo(() => {
    const ordered = rowsInOrder(group.lines, order, row => row.id);
    return visibleRentalLines(ordered, only, actions.editing?.lineId, actions.cells);
  }, [group.lines, order, only, actions.editing?.lineId, actions.cells]);
  const totals = useMemo(() => {
    const [line] = group.lines;
    return line ? [{
      ...line, id: subtotalId, name: '合计', amount: group.subtotal,
      equipment_id: null, equipment_ids: [], spec: null, unit: null, category_label: '', source_row: null,
    }] : [];
  }, [group.lines, group.subtotal]);
  const contentWidths = useMemo(() => ({ rows: group.lines, totals, retainBy: rowId }), [group.lines, totals]);
  const measurement = useMemo(() => ({
    fixedHeight: ['name', 'spec'],
    signature(row: RentalLine, column: string) {
      return column === 'distribution_note' ? cellErrorMessage(actions.cells[rentalCellKey(row.id, column)]) ?? '' : '';
    },
  }), [actions.cells]);

  const updateHeight = useCallback(() => {
    const grid = gridApi.current;
    const surface = root.current?.querySelector('.business-grid');
    if (!grid || grid.isDestroyed() || !surface) return;
    const last = grid.getDisplayedRowAtIndex(grid.getDisplayedRowCount() - 1);
    const body = (last?.rowTop ?? 0) + (last?.rowHeight ?? 0);
    const header = surface.querySelector<HTMLElement>('.ag-header')?.getBoundingClientRect().height
      ?? grid.getGridOption('headerHeight') ?? headerHeight;
    const pinned = surface.querySelector<HTMLElement>('.ag-grid-pinned-bottom-rows, .ag-floating-bottom')?.getBoundingClientRect().height
      ?? grid.getPinnedBottomRow(0)?.rowHeight ?? 0;
    const scrollbar = surface.querySelector<HTMLElement>('.ag-body-horizontal-scroll')?.getBoundingClientRect().height ?? 0;
    const style = getComputedStyle(surface);
    const borders = (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.borderBottomWidth) || 0);
    setNaturalHeight(Math.ceil(header + body + pinned + scrollbar + borders));
  }, [headerHeight]);
  const updateHeightRef = useRef(updateHeight);
  updateHeightRef.current = updateHeight;
  const onGridReady = useCallback(({ api: grid }: GridReadyEvent<RentalLine>) => {
    gridApi.current = grid;
    const observer = new ResizeObserver(() => updateHeightRef.current());
    for (const selector of ['.ag-body-horizontal-scroll', '.ag-grid-scrolling-rows', '.ag-header', '.ag-grid-pinned-bottom-rows']) {
      const element = root.current?.querySelector(selector);
      if (element) observer.observe(element);
    }
    grid.addEventListener('gridPreDestroyed', () => {
      observer.disconnect();
      gridApi.current = null;
    });
    updateHeightRef.current();
  }, []);

  useEffect(() => {
    const section = root.current;
    const editing = actions.editing;
    if (!section || !editing) return;
    const frame = requestAnimationFrame(() => {
      const grid = gridApi.current;
      if (!grid || grid.isDestroyed()) return;
      grid.ensureColumnVisible(editing.field);
      const control = section.querySelector<HTMLElement>(rowSelector(editing.lineId)
        + ' [data-editor-field="' + editing.field + '"]' + (editing.field === 'billing' ? ' input' : ''));
      control?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [actions.editing]);

  useEffect(() => {
    const section = root.current;
    if (!section || !jump) return;
    let flash: HTMLElement | undefined;
    let timer = 0;
    let scrolled = false;
    const stop = whenEquipmentTargetReady(section, () => {
      if (jump.lineId === null) {
        flash = section.querySelector('h2') ?? undefined;
      } else {
        const grid = gridApi.current;
        if (!grid || grid.isDestroyed() || !section.querySelector('.business-grid[data-layout-state="ready"]:not([inert])')) return false;
        const line = grid.getRowNode(String(jump.lineId));
        if (!line) return false;
        if (!scrolled) {
          grid.ensureColumnVisible('name');
          grid.ensureNodeVisible(line, 'middle');
          scrolled = true;
        }
        flash = section.querySelector<HTMLElement>(rowSelector(jump.lineId)) ?? undefined;
      }
      if (!flash) return false;
      flash.classList.add('equipment-flash-row');
      timer = window.setTimeout(() => {
        flash?.classList.remove('equipment-flash-row');
        clearJump(jump.target);
      }, equipmentFlashDuration);
      located(jump.target);
      return true;
    });
    return () => {
      stop();
      window.clearTimeout(timer);
      flash?.classList.remove('equipment-flash-row');
    };
  }, [jump, located, clearJump]);

  function leaveRow(event: FocusEvent<HTMLElement>) {
    const editing = actions.editing;
    if (adjustingLine || !editing || !(event.target instanceof Element) || !event.target.closest(rowSelector(editing.lineId))) return;
    const next = event.relatedTarget instanceof Element ? event.relatedTarget : null;
    if (next?.closest(rowSelector(editing.lineId)) || next?.closest('.ant-select-dropdown')) return;
    finishEditing();
  }

  return <section ref={root} className="equipment-project" onBlur={leaveRow}>
    <header className="equipment-project-header">
      <div className="equipment-project-title-row">
        <div className="equipment-project-title"><h2>{group.project_name}</h2><ProjectSignals project={project} /></div>
        {adjustments}
      </div>
      <div className="equipment-project-summary">
        <span>本项目小计 <strong>{group.subtotal === null ? '未计租' : formatMoney(group.subtotal) + ' 元'}</strong></span>
        {only && <span>当前筛选显示 {rows.length} / {group.lines.length} 条</span>}
        <span className="equipment-project-unit">金额单位：元</span>
      </div>
    </header>
    {project.pendingCount > 0 && <RentalPendingBand project={project} actions={actions} />}
    {rows.length ? <div className="equipment-project-grid" style={{ flexBasis: naturalHeight || headerHeight + rowHeight * (rows.length + totals.length) + 2 }}>
      <RentalContext.Provider value={actions}>
        <BusinessGrid
          table="equipment-rental"
          scope={month + ':' + project.key}
          rows={rows}
          totals={totals}
          columns={rentalColumns}
          rowId={rowId}
          label={group.project_name + '租赁明细'}
          domLayout="normal"
          scale={scale}
          style={{ height: '100%' }}
          contentWidths={contentWidths}
          measurement={measurement}
          grid={{ ...drag.grid, onGridReady, onModelUpdated: updateHeight, rowBuffer: 5 }}
        />
      </RentalContext.Provider>
    </div> : <p className="equipment-project-empty">{only ? '没有待定项' : '暂无租赁明细'}</p>}
  </section>;
}

export function Rental({ target, scale, goToDistribution }: {
  target: RentalTarget | null;
  scale: number;
  goToDistribution: (ids: readonly number[]) => void;
}) {
  const [month, setMonth] = useState(dayjs().format('YYYY-MM'));
  const [only, setOnly] = useState(false);
  const [search, setSearch] = useState('');
  const [mode, setMode] = useState<RentalQueueMode>('triage');
  const [folded, setFolded] = useState<RentalBucket[]>(['零额与未计租']);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [queueOpen, setQueueOpen] = useState(false);
  const [jump, setJump] = useState<RentalJump | null>(null);
  const [jumpNotice, setJumpNotice] = useState('');
  const [confirmation, setConfirmation] = useState<'confirm' | 'unconfirm' | null>(null);
  const [adjustment, setAdjustment] = useState<RentalAdjustment | null>(null);
  const adjustingLineRef = useRef(false);
  adjustingLineRef.current = adjustment?.kind === 'line';
  const [editingRow, setEditingRow] = useState<RentalEditingRow | null>(null);
  const resolved = useRef<RentalTarget | null>(null);
  const client = useQueryClient();
  const query = useLedgerQuery(['rental', month], async () => {
    const result = await api.rental(month);
    await invalidateRentalConsumers(client);
    return result;
  });
  const action = useLedgerAction();
  const { enabled, writable } = useAccess();
  const data = query.data;
  const baseLocked = !writable || query.isError || action.busy;
  const monthLocked = Boolean(data?.month_exists && data.status === 'confirmed');
  const saves = useCellSaveQueue<RentalCellDraft, void>({
    enabled: enabled && Boolean(data?.month_exists),
    canWrite: !baseLocked && !monthLocked,
    async write(draft, signal) {
      await api.patchLine(draft.lineId, { [draft.field]: draft.draft.trim() || null }, signal);
    },
    async read() {
      await Promise.all([
        invalidateRentalConsumers(client),
        client.invalidateQueries({ queryKey: ['equipment-ledger', 'rental'] }, { throwOnError: true }),
      ]);
    },
    acknowledge: (current, submitted) => current.revision === submitted.revision ? undefined : current,
    saved: () => '',
    describe: draft => `${draft.name ?? '#' + draft.lineId} 分布：`,
    recoverInterrupted: true,
  });
  const { drafts, activeKey, uncertain, update } = saves;
  const savingCells = saves.busy;
  const locked = baseLocked || monthLocked || uncertain;
  const canConfirm = !baseLocked && !uncertain && !savingCells && !query.isFetching && data?.month === month;
  const canReorder = !locked && !savingCells && (data?.projects.length ?? 0) > 1;

  useEffect(() => {
    if (!data || uncertain || savingCells) return;
    update(current => reconcileCellStates(current, data.projects));
    setEditingRow(previous => reconcileEditingRow(previous, data.projects));
  }, [data, uncertain, savingCells, update]);
  useEffect(() => {
    if (!target) {
      setJumpNotice('');
      setJump(null);
    } else if (!enabled && resolved.current === target) {
      setJump(null);
    }
  }, [enabled, target]);

  function cancelCell(lineId: number, field: RentalInlineField) {
    update(current => {
      const next = { ...current };
      delete next[rentalCellKey(lineId, field)];
      return next;
    });
  }

  const projects = useMemo(() => data?.projects.map(group => rentalProject(group, drafts, activeKey)) ?? [], [data, drafts, activeKey]);
  const queue = rentalQueue(projects, search, only);
  const project = activeRentalProject(projects, selectedKey, only, editingRow?.projectKey);
  const projectKey = project?.key;
  const projectBucket = project?.bucket;
  useEffect(() => {
    if (projectKey) setSelectedKey(projectKey);
    if (projectBucket) setFolded(previous => previous.filter(bucket => bucket !== projectBucket));
  }, [projectKey, projectBucket]);

  function saveCell(row: RentalLine, field: RentalInlineField, retry = false) {
    const key = rentalCellKey(row.id, field);
    const draft = drafts[key];
    if (!draft || key === activeKey || locked) return;
    if (!draft.error && draft.draft.trim() === (row[field] ?? '')) {
      cancelCell(row.id, field);
      return;
    }
    saves.save(key, retry);
  }

  function finishEditing() {
    const row = project?.group.lines.find(line => line.id === editingRow?.lineId);
    if (row) saveCell(row, 'distribution_note', false);
    setEditingRow(null);
  }
  const actions: RentalActions = {
    locked, editing: editingRow?.projectKey === projectKey ? editingRow : null, cells: drafts, activeKey, uncertain,
    start(row, field) {
      if (locked || !projectKey) return;
      if (editingRow?.lineId !== row.id) finishEditing();
      setEditingRow({ projectKey, lineId: row.id, field });
    },
    change(row, field, draft) {
      if (!projectKey) return;
      const key = rentalCellKey(row.id, field);
      update(current => ({
        ...current,
        [key]: { projectKey, lineId: row.id, field, name: row.name, draft, revision: (current[key]?.revision ?? 0) + 1, error: '' },
      }));
    },
    saveCell,
    cancelCell,
    adjustLine(row) {
      adjustingLineRef.current = true;
      setAdjustment({ kind: 'line', line: row });
    },
    act: fn => {
      finishEditing();
      return action.run(async () => { await fn(); });
    },
    goToDistribution(ids) {
      finishEditing();
      goToDistribution(ids);
    },
  };

  function changeMonth(next: string) {
    if (uncertain || savingCells) return;
    setEditingRow(null);
    saves.update(() => ({}));
    saves.clearFeedback();
    setMonth(next);
    setSelectedKey(null);
    setJump(null);
    setJumpNotice('');
    resolved.current = target;
  }

  function selectProject(key: string) {
    finishEditing();
    setSelectedKey(key);
    setQueueOpen(false);
    setJump(null);
    setJumpNotice('');
    resolved.current = target;
  }

  function moveProject(source: string, destination: string, after: boolean) {
    if (!canReorder || !data) return;
    const next = reorderRentalProjects(data.projects, source, destination, after);
    if (!next) return;
    const queryKey = ['equipment-ledger', 'rental', month];
    void action.run(async () => {
      await client.cancelQueries({ queryKey, exact: true });
      client.setQueryData(queryKey, { ...data, projects: next });
      try {
        await api.reorderProjects(month, next);
      } catch (error) {
        client.setQueryData(queryKey, data);
        throw error;
      }
    });
  }

  useEffect(() => {
    if (!enabled || !target || !data || resolved.current === target) return;
    const linked = findEquipmentRentalLine(data.projects, target.equipmentId);
    const group = linked?.group ?? data.projects.find(item => target.projectId !== null
      ? item.project_id === target.projectId : item.project_name === target.projectName);
    if (!group) {
      resolved.current = target;
      setJumpNotice('本月租赁表未找到对应设备或项目。');
      return;
    }
    setJumpNotice('');
    setOnly(false);
    setSearch('');
    setQueueOpen(false);
    const key = rentalGroupKey(group);
    setSelectedKey(key);
    const lineId = linked?.line.id ?? null;
    setJump(previous => previous?.target === target && previous.projectKey === key && previous.lineId === lineId
      ? previous : { target, projectKey: key, lineId });
  }, [data, enabled, target]);

  const located = useCallback((request: RentalTarget) => { resolved.current = request; }, []);
  const clearJump = useCallback((request: RentalTarget) => {
    setJump(previous => previous?.target === request ? null : previous);
  }, []);
  const queueProps: QueueProps = {
    projects: queue, positions: new Map(projects.map((item, index) => [item.key, index + 1])),
    current: projectKey, mode, setMode, query: search, search: setSearch,
    folded, toggle: bucket => setFolded(previous => previous.includes(bucket)
      ? previous.filter(item => item !== bucket) : [...previous, bucket]),
    select: selectProject, canReorder, move: moveProject,
  };

  const confirmationVisible = Boolean(data?.confirmation_available && data.line_count > 0 && writable);

  return (
    <div className="equipment-sheet">
      {uncertain && <div role="alert" className="equipment-actions">
        {saves.error || saves.feedback}
        <Button onClick={() => void saves.reread()}>重读核对</Button>
        <Button disabled={!saves.verified} onClick={() => saves.confirm()}>确认已核对</Button>
      </div>}
      <div data-page-chrome className="equipment-toolbar wb-toolbar">
        <DateField
          month
          clearable={false}
          label="租赁月份"
          value={month}
          onChange={v => {
            if (v && v !== month) changeMonth(v);
          }}
        />
        <Checkbox checked={only} onChange={e => { finishEditing(); setOnly(e.target.checked); }}>
          仅看待定项 ({data?.pending_count ?? '…'})
        </Checkbox>
        {data?.confirmation_available && data.line_count > 0 && data.status === 'confirmed' && (
          <span role="status">
            已确认锁定{data.confirmed_by && ' · ' + data.confirmed_by}
            {data.confirmed_at && ' · ' + dayjs(data.confirmed_at).format('MM-DD HH:mm')}
          </span>
        )}
        <div className="equipment-actions wb-toolbar-actions">
          <Button
            htmlType="button"
            type={confirmationVisible ? 'default' : 'primary'}
            disabled={!data || !data.month_exists || action.busy || savingCells}
            onClick={() => {
              finishEditing();
              void action.run(async () => {
                try {
                  await exportEquipment('rental', month);
                } finally {
                  await invalidateRentalConsumers(client);
                }
              }, false);
            }}
          >
            导出租赁 Excel
          </Button>
          {confirmationVisible && (data!.status === 'confirmed'
            ? <Button htmlType="button" danger disabled={!canConfirm} onClick={() => { finishEditing(); setConfirmation('unconfirm'); }}>取消确认（解锁）</Button>
            : <Button htmlType="button" type="primary" disabled={!canConfirm} onClick={() => { finishEditing(); setConfirmation('confirm'); }}>确认本月租赁费</Button>)}
        </div>
      </div>
      <LoadState query={query} />
      {!confirmation && action.error && <p role="alert">{action.error}</p>}
      {confirmation && data && <RentalConfirmationDialog confirmation={confirmation} data={data}
        busy={action.busy} canConfirm={canConfirm} error={action.error} close={() => setConfirmation(null)}
        confirm={() => void action.run(async () => {
          await api.confirmRental(data.month, confirmation);
          setConfirmation(null);
        })} />}
      <RentalAdjustmentDialogs adjustment={adjustment} close={() => setAdjustment(null)} />
      {jumpNotice && <div className="equipment-receipt" role="status">{jumpNotice}</div>}
      {data && !data.month_exists && <div className="equipment-project-empty" role="status">
        <p>{month} 租赁表尚未生成。</p>
        {data.can_open && writable ? (
          <Button type="primary" loading={action.busy} disabled={action.busy}
            onClick={() => void action.run(async () => { await api.openRental(month); })}>
            生成 {month} 租赁表
          </Button>
        ) : (
          <p>{data.open_blocked_reason ?? '该月份暂无租赁数据。'}</p>
        )}
      </div>}
      {data && data.month_exists && <div className="equipment-rental-work">
        <div className="equipment-rental-shell">
          <aside aria-label="项目队列"><RentalProjectQueue {...queueProps} /></aside>
          <div className="equipment-rental-main" role="region" aria-label="月租赁明细">
            <Button className="equipment-queue-choose" onClick={() => { finishEditing(); setQueueOpen(true); }}>
              切换项目（{queue.length}）
            </Button>
            {project ? <ProjectGrid key={month + ':' + project.key} project={project} month={month} only={only} scale={scale}
              actions={actions} adjustingLine={adjustment?.kind === 'line'} finishEditing={finishEditing}
              adjustments={writable && !monthLocked && project.group.lines.length > 0 && <ProjectAdjustmentMenu project={project} month={month}
                disabled={actions.locked || project.savingCount > 0} edit={next => { finishEditing(); setAdjustment(next); }}
                save={request => { void actions.act(() => api.adjustProject(request)); }} />}
              jump={enabled && target && jump?.target === target && jump.projectKey === project.key ? jump : null}
              located={located} clearJump={clearJump} />
              : <p className="equipment-project-empty">{only ? '没有待定项的项目。' : '本月暂无租赁项目。'}</p>}
          </div>
        </div>
      </div>}
      {queueOpen && enabled && <LedgerModal className="equipment-queue-dialog" title="切换项目" layout="scroll-body"
        close={() => setQueueOpen(false)}>
        <RentalProjectQueue {...queueProps} />
      </LedgerModal>}
      {data && data.month_exists && <div className="equipment-total">
        <span>本月总计　{formatMoney(data.grand_total)} 元</span>
        <small>{data.projects.length} 个项目 · {data.line_count} 条 · 零合计项目保留在列表，打印导出时跳过。</small>
      </div>}
    </div>
  );
}
