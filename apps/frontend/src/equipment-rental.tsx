import { layoutCallback } from './grid-layout-callback';
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { DragEvent } from 'react';
import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import dayjs from 'dayjs';
import type { ColDef, ICellRendererParams } from 'ag-grid-community';
import { BusinessGrid } from './business-grid';
import { rowsInOrder, useGridRowDrag } from './use-grid-row-drag';
import { equipmentApi as api, exportEquipment } from './equipment-api';
import type { Billing, Choice, Pending, RentGroup, RentalLine } from './equipment-api';
import { equipmentFlashDuration, scrollToEquipmentTarget, whenEquipmentTargetReady } from './equipment-navigation';
import type { RentalTarget } from './equipment-navigation';
import { contentWidth } from './grid';
import {
  DateField,
  decimalInput,
  formatNum,
  formatMoney,
  invalidateRentalConsumers,
  LedgerModal,
  LoadState,
  options,
  rowId,
  useAccess,
  useLedgerAction,
  useLedgerQuery,
} from './equipment-ui';
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query';

const billing = { normal: '正常计租', skip_month: '仅本月不收', stopped: '从本月起停收', blank: '留空' };
const choices: Record<Exclude<Pending, 'none'>, [Choice, string][]> = {
  transfer_attribution: [
    ['from_project', '归调出'],
    ['to_project', '归调入'],
  ],
  new_purchase_start: [
    ['this_month', '当月起收'],
    ['next_month', '次月起收'],
  ],
  scrap_stop: [
    ['stop_this_month', '本月停收'],
    ['charge_this_month', '本月照收'],
  ],
};
type Editable = 'quantity' | 'custom_unit_price' | 'distribution_note';
type RentalActions = {
  locked: boolean;
  act: (fn: () => Promise<unknown>) => Promise<void>;
  goToDistribution: (ids: readonly number[]) => void;
};
const RentalContext = createContext<{
  errors: Record<string, string>;
  setCellError: (lineId: number, field: Editable, message: string) => void;
} | null>(null);
const cellKey = (lineId: number, field: Editable) => `${lineId}:${field}`;
type Cell = ICellRendererParams<RentalLine, unknown, RentalActions>;
function EditCell({ data, context, api: grid, node, field }: { field: Editable } & Cell) {
  const [draft, setDraft] = useState<string | null>(null);
  const { errors, setCellError } = useContext(RentalContext)!;
  const editor = useRef<HTMLDivElement>(null);
  const error = data && errors[cellKey(data.id, field)];
  const client = useQueryClient();
  const write = useMutation({
    mutationKey: ['equipment-rental-edit', data?.month],
    mutationFn: async (input: { id: number; value: string }) => {
      await api.patchLine(input.id, { [field]: input.value || null });
      try {
        await Promise.all([
          invalidateRentalConsumers(client),
          client.invalidateQueries({ queryKey: ['equipment-ledger', 'rental'] }, { throwOnError: true }),
        ]);
      } catch {
        throw new Error('修改已保存，月租表重读失败。请重新读取后核对。');
      }
    },
  });
  // constraint: shared grid measurement waits for editable controls to lose focus.
  useLayoutEffect(() => {
    if (!error || !grid) return;
    const frame = requestAnimationFrame(() => {
      const content = editor.current;
      const cell = content?.closest('.ag-cell');
      const row = cell?.closest('.ag-row');
      const focused = document.activeElement;
      if (!content || !cell || !row || grid.isDestroyed() ||
        !focused?.matches('input, select, textarea') || !row.closest('.business-grid')?.contains(focused)) return;
      const cellStyle = getComputedStyle(cell);
      const rowStyle = getComputedStyle(row);
      const insets = [cellStyle.paddingTop, cellStyle.paddingBottom, cellStyle.borderTopWidth, cellStyle.borderBottomWidth,
        rowStyle.borderTopWidth, rowStyle.borderBottomWidth].reduce((sum, value) => sum + (parseFloat(value) || 0), 0);
      const height = Math.ceil(content.getBoundingClientRect().height + insets);
      if (height <= (node.rowHeight ?? 0)) return;
      node.setRowHeight(height);
      grid.onRowHeightChanged();
    });
    return () => cancelAnimationFrame(frame);
  }, [error, grid, node]);
  const busy = write.isPending;
  if (!data) return null;
  const row = data,
    numeric = field !== 'distribution_note',
    current = numeric ? decimalInput(row[field] ?? '') : row[field] ?? '',
    shown = field === 'custom_unit_price' ? row.unit_price : current;
  const label = { quantity: '数量', custom_unit_price: '租赁单价', distribution_note: '分布' }[field];
  const price = field === 'custom_unit_price';
  const format = price ? formatMoney : formatNum;
  const setError = (message: string) => setCellError(row.id, field, message);
  async function save() {
    if (busy || draft === null || context.locked) return;
    const value = draft.trim();
    if (value === current) {
      setDraft(null);
      setError('');
      return;
    }
    if (
      field !== 'distribution_note' &&
      ((field === 'quantity' && Number(value) <= 0) ||
        (value !== '' && !(price ? /^\d+(\.\d{1,2})?$/ : /^\d+(\.\d{1,4})?$/).test(value)))
    ) {
      setError(price ? '请输入有效单价（最多两位小数）' : '请输入有效数量（最多四位小数）');
      return;
    }
    setError('');
    try {
      await write.mutateAsync({ id: row.id, value });
      setDraft(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : '保存失败，请核对后重试');
    }
  }
  return (
    <div ref={editor} className="equipment-edit-cell">
      <Input
        size="small"
        aria-label={row.name + ' ' + label}
        value={draft ?? (numeric && shown ? format(shown) : shown ?? '')}
        inputMode={numeric ? 'decimal' : undefined}
        title={field === 'custom_unit_price' ? '清空自定单价后按原值的 5% 计价' : label}
        disabled={context.locked || busy}
        onFocus={() => {
          if (draft === null) setDraft(current);
        }}
        placeholder={price ? (row.unit_price === null ? '原值 × 5%' : formatMoney(row.unit_price)) : ''}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={() => void save()}
        onPressEnter={(e) => e.currentTarget.blur()}
      />
      {error && (
        <span role="alert">
          {error}{' '}
          <Button
            size="small"
            onClick={() => {
              setDraft(null);
              setError('');
            }}
          >
            取消修改
          </Button>
        </span>
      )}
    </div>
  );
}
function Quantity(p: Cell) {
  return p.node.rowPinned ? null : <EditCell {...p} field="quantity" />;
}
function Price(p: Cell) {
  return p.node.rowPinned ? null : <EditCell {...p} field="custom_unit_price" />;
}
function Note(p: Cell) {
  return p.node.rowPinned ? null : <EditCell {...p} field="distribution_note" />;
}
function Decision({ data: r, context, node }: Cell) {
  if (node.rowPinned || !r) return null;
  const meta = JSON.parse(r.pending_meta_json || '{}');
  return (
    <div className="equipment-billing">
      {r.pending_action_type === 'transfer_attribution' && (
        <span>
          {meta.from_project} → {meta.to_project} · {meta.transfer_date}（25 日起建议归调出，此前归调入）
        </span>
      )}
      {r.pending_action_type !== 'none' && (
        <div className="equipment-actions">
          {choices[r.pending_action_type].map(([value, label]) => (
            <Button
              key={value}
              size="small"
              disabled={context.locked}
              onClick={() => void context.act(() => api.resolve(r.id, value))}
            >
              {label}
            </Button>
          ))}
        </div>
      )}
      <Select
        size="small"
        aria-label={r.name + ' 本月计租'}
        value={r.billing_status}
        disabled={context.locked}
        options={options(billing)}
        popupMatchSelectWidth={false}
        onChange={(v: Billing) => void context.act(() => api.patchLine(r.id, { billing_status: v }))}
      />
    </div>
  );
}
function EquipmentName({ data, context, node }: Cell) {
  const id = data?.equipment_id;
  if (node.rowPinned || !data || id == null) return data?.name;
  return <button type="button" className="equipment-row-link" title="定位到设备分布"
    onClick={() => context.goToDistribution([id])}>{data.name}</button>;
}

function rentalColumns(scale: number): ColDef<RentalLine>[] {
  return [
    {
      colId: 'sequence', headerName: '序号', ...contentWidth(61, 68, scale), rowDrag: p => !p.node?.rowPinned,
      valueGetter: layoutCallback(p => p.node?.rowPinned ? null : (p.node?.rowIndex ?? 0) + 1),
    },
    {
      field: 'name', headerName: '名称', ...contentWidth(84, 140, scale, 1), cellRenderer: EquipmentName,
      tooltipValueGetter: p => p.data?.source_row ? '租赁底稿行 ' + p.data.source_row : p.value,
    },
    { field: 'spec', headerName: '规格型号', ...contentWidth(70, 115, scale, 0.6) },
    { field: 'unit', headerName: '单位', ...contentWidth(42, 56, scale) },
    { field: 'quantity', headerName: '数量', ...contentWidth(55, 72, scale), cellRenderer: Quantity },
    { field: 'unit_price', headerName: '租赁单价(元)', ...contentWidth(81, 94, scale), cellRenderer: Price },
    { field: 'amount', headerName: '金额(元)', ...contentWidth(78, 106, scale),
      cellClass: 'ag-right-aligned-cell', valueFormatter: ({ value }) => formatMoney(value) },
    { field: 'category_label', headerName: '类别', ...contentWidth(80, 96, scale) },
    { field: 'distribution_note', headerName: '分布', ...contentWidth(62, 102, scale, 0.7), cellRenderer: Note },
    { colId: 'billing', headerName: '本月计租', ...contentWidth(155, 178, scale), autoHeight: true, cellRenderer: Decision },
  ];
}
const groupKey = (group: RentGroup) => group.project_id === null ? 'name:' + group.project_name : 'id:' + group.project_id;
const projectAnchor = (group: RentGroup) => 'equipment-rental-' + encodeURIComponent(groupKey(group));
const subtotalId = -1;

function ProjectGrid({
  group,
  first,
  jumpTarget,
  saving,
  month,
  only,
  context,
  columns,
  scale,
}: {
  group: RentGroup;
  first: boolean;
  jumpTarget: boolean;
  saving: boolean;
  month: string;
  only: boolean;
  context: RentalActions;
  columns: ColDef<RentalLine>[];
  scale: number;
}) {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const setCellError = useCallback((lineId: number, field: Editable, message: string) => {
    const key = cellKey(lineId, field);
    setErrors(previous => {
      if ((previous[key] ?? '') === message) return previous;
      const next = { ...previous };
      if (message) next[key] = message;
      else delete next[key];
      return next;
    });
  }, []);
  const section = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [nearby, setNearby] = useState(first);
  const [focused, setFocused] = useState(false);
  const heights = useRef(new Map<string, number>());
  useLayoutEffect(() => {
    const node = section.current;
    if (!node) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry) setNearby(entry.isIntersecting);
    }, { root: node.closest('.equipment-rental-scroll'), rootMargin: '80px 0px' });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const errorContext = useMemo(() => ({ errors, setCellError }), [errors, setCellError]);
  const measurement = useMemo(() => ({
    signature(row: RentalLine, column: string, pinned: boolean) {
      if (column === 'quantity' || column === 'unit_price' || column === 'distribution_note') {
        if (pinned) return 'subtotal';
        const field = column === 'unit_price' ? 'custom_unit_price' : column;
        return errors[cellKey(row.id, field)] ?? '';
      }
      return JSON.stringify(row);
    },
  }), [errors]);
  const drag = useGridRowDrag<RentalLine>({
    disabled: context.locked || only,
    sourceId: (r) => r.id,
    targetId: (_source, target) => target.id === subtotalId ? null : target.id,
    orderFor: () => group.lines.map((r) => r.id),
    save: (_, __, ids) => context.act(() => api.reorder(month, group.project_id, group.project_name, ids)),
  });
  const order = drag.preview?.order;
  const rows = useMemo(() => {
    const ordered = rowsInOrder(group.lines, order, r => r.id);
    return only ? ordered.filter(r => r.pending_action_type !== 'none') : ordered;
  }, [group.lines, order, only]);
  useEffect(() => {
    const visible = new Set(rows.map(r => r.id));
    setErrors(previous => {
      const entries = Object.entries(previous);
      if (entries.every(([key]) => visible.has(Number(key.split(':', 1)[0])))) return previous;
      return Object.fromEntries(entries.filter(([key]) => visible.has(Number(key.split(':', 1)[0]))));
    });
  }, [rows]);
  const totals = useMemo(() => {
    const [line] = group.lines;
    return line ? [{
      ...line, id: subtotalId, name: '合计', amount: group.subtotal,
      equipment_id: null, spec: null, unit: null, category_label: '', source_row: null,
    }] : [];
  }, [group.lines, group.subtotal]);
  const mounted = nearby || jumpTarget || focused || (saving && body.current !== null) || drag.rowId !== null || Object.keys(errors).length > 0;
  const heightKey = `${scale}:${only}:${rows.length}`;
  useLayoutEffect(() => {
    const node = body.current;
    if (!mounted || !node) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry && entry.contentRect.height > 0) heights.current.set(heightKey, entry.contentRect.height);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [heightKey, mounted]);
  return (
    <section ref={section} className="equipment-project" id={projectAnchor(group)}
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={event => {
        if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
        setFocused(false);
      }}>
      <h2>{group.project_name}</h2>
      {rows.length ? mounted ? <div ref={body}><RentalContext.Provider value={errorContext}><BusinessGrid
        table="equipment-rental"
        scope={month + groupKey(group)}
        rows={rows}
        totals={totals}
        columns={columns}
        rowId={rowId}
        label={group.project_name + '租赁明细'}
        domLayout="autoHeight"
        scale={scale}
        grid={drag.grid}
        context={context}
        measurement={measurement}
      /></RentalContext.Provider></div> : <div aria-hidden="true" style={{ height: heights.current.get(heightKey) ?? (34 + 36 * (rows.length + 1)) * scale }} /> : <p className="equipment-project-empty">{only ? '没有待定项' : '暂无租赁明细'}</p>}
    </section>
  );
}
export function Rental({ target, scale, goToDistribution }: {
  target: RentalTarget | null;
  scale: number;
  goToDistribution: (ids: readonly number[]) => void;
}) {
  const [month, setMonth] = useState(dayjs().format('YYYY-MM')),
    [only, setOnly] = useState(false),
    [jumpNotice, setJumpNotice] = useState('');
  const [jumpProject, setJumpProject] = useState<string | null>(null);
  const [confirmation, setConfirmation] = useState<'confirm' | 'unconfirm' | null>(null);
  const [dropSpot, setDropSpot] = useState<{ key: string; after: boolean } | null>(null);
  const dragSource = useRef<string | null>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const resolved = useRef<RentalTarget | null>(null);
  const columns = useMemo(() => rentalColumns(scale), [scale]);
  const client = useQueryClient();
  const query = useLedgerQuery(['rental', month], async () => {
    const result = await api.rental(month);
    await invalidateRentalConsumers(client);
    return result;
  }),
    action = useLedgerAction(),
    { enabled, writable } = useAccess(),
    data = query.data;
  const savingCells = useIsMutating({ mutationKey: ['equipment-rental-edit', month] }) > 0;
  const locked = !writable || query.isError || action.busy;
  const canConfirm = !locked && !savingCells && !query.isFetching && data?.month === month;
  const canReorder = !locked && !savingCells && (data?.projects.length ?? 0) > 1;
  const context: RentalActions = {
    locked,
    goToDistribution,
    act: (fn) =>
      action.run(async () => {
        await fn();
      }),
  };

  function clearDrag() {
    dragSource.current = null;
    setDropSpot(null);
  }

  function dropAfter(event: DragEvent<HTMLElement>) {
    const bounds = event.currentTarget.getBoundingClientRect();
    return event.clientX > bounds.left + bounds.width / 2;
  }

  function moveProject(source: string, target: string, after: boolean) {
    if (!canReorder || !data || source === target) return;
    const groups = data.projects;
    const moved = groups.find(group => groupKey(group) === source);
    const next = groups.filter(group => groupKey(group) !== source);
    const index = next.findIndex(group => groupKey(group) === target);
    if (!moved || index === -1) return;
    next.splice(index + Number(after), 0, moved);
    if (next.every((group, position) => group === groups[position])) return;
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
    const root = scroll.current;
    if (!enabled || !target || !data || !root || resolved.current === target) return;
    if (only) {
      setOnly(false);
      return;
    }
    const linked = data.projects.find(group => group.lines.some(line => line.equipment_id === target.equipmentId));
    const group = linked ?? data.projects.find(project => target.projectId !== null
      ? project.project_id === target.projectId
      : project.project_name === target.projectName);
    if (!group) {
      resolved.current = target;
      setJumpNotice('本月租赁表未找到对应设备或项目。');
      return;
    }
    setJumpNotice('');
    const line = group.lines.find(row => row.equipment_id === target.equipmentId);
    let flash: HTMLElement | null = null;
    let inView: IntersectionObserver | undefined;
    let resized: ResizeObserver | undefined;
    const gestures = new AbortController();
    let flashTimer = 0;
    function release() {
      resized?.disconnect();
      inView?.disconnect();
      gestures.abort();
      setJumpProject(null);
    }
    if (line) setJumpProject(groupKey(group));
    const stop = whenEquipmentTargetReady(root, () => {
      const project = document.getElementById(projectAnchor(group));
      const row = project?.querySelector<HTMLElement>(line
        ? `.ag-row[row-id="${line.id}"]`
        : 'h2');
      if (!row || (line && !row.closest('.business-grid[data-layout-state="ready"]:not([inert])'))) return false;
      resolved.current = target;
      for (const type of ['wheel', 'pointerdown', 'keydown']) {
        document.addEventListener(type, release, { capture: true, passive: true, signal: gestures.signal });
      }
      const list = project?.parentElement;
      if (list) {
        resized = new ResizeObserver(() => {
          const box = row.getBoundingClientRect(), viewport = root.getBoundingClientRect();
          if (box.bottom < viewport.top || box.top > viewport.bottom) scrollToEquipmentTarget(row, line ? 'center' : 'start');
        });
        resized.observe(list);
      }
      inView = new IntersectionObserver(entries => {
        if (!entries.some(entry => entry.isIntersecting)) return;
        inView?.disconnect();
        flash = row;
        row.classList.add('equipment-flash-row');
        flashTimer = window.setTimeout(() => {
          row.classList.remove('equipment-flash-row');
          release();
        }, equipmentFlashDuration);
      }, { root, threshold: 0.5 });
      inView.observe(row);
      scrollToEquipmentTarget(row, line ? 'center' : 'start');
      return true;
    });
    return () => {
      stop();
      release();
      window.clearTimeout(flashTimer);
      flash?.classList.remove('equipment-flash-row');
    };
  }, [data, enabled, only, target]);

  return (
    <div className="equipment-sheet">
      <div data-page-chrome className="equipment-toolbar">
        <DateField
          month
          clearable={false}
          label="租赁月份"
          value={month}
          onChange={v => {
            if (v) { setMonth(v); setJumpNotice(''); }
          }}
        />
        <Checkbox checked={only} onChange={(e) => setOnly(e.target.checked)}>
          仅看待定项 ({data?.pending_count ?? '…'})
        </Checkbox>
        {data?.confirmation_available && data.line_count > 0 && <>
          {data.status === 'confirmed' && <span role="status">
            已确认{data.confirmed_by && ' · ' + data.confirmed_by}
            {data.confirmed_at && ' · ' + dayjs(data.confirmed_at).format('MM-DD HH:mm')}
          </span>}
          {writable && (data.status === 'confirmed'
            ? <Button disabled={!canConfirm} onClick={() => setConfirmation('unconfirm')}>取消确认</Button>
            : <Button type="primary" disabled={!canConfirm} onClick={() => setConfirmation('confirm')}>确认本月租赁费</Button>)}
        </>}
        <Button
          className="equipment-toolbar-actions"
          disabled={!data || action.busy || savingCells}
          onClick={() => void action.run(async () => {
            try {
              await exportEquipment('rental', month);
            } finally {
              await invalidateRentalConsumers(client);
            }
          }, false)}
        >
          导出租赁 Excel
        </Button>
      </div>
      <LoadState query={query} />
      {!confirmation && action.error && <p role="alert">{action.error}</p>}
      {confirmation && data && (
        <LedgerModal title={confirmation === 'confirm' ? '确认本月租赁费' : '取消本月租赁费确认'}
          layout="scroll-body" busy={action.busy} close={() => setConfirmation(null)}
          footer={<>
            <Button autoFocus disabled={action.busy} onClick={() => setConfirmation(null)}>返回</Button>
            <Button type="primary" loading={action.busy} disabled={!canConfirm} onClick={() => void action.run(async () => {
              await api.confirmRental(data.month, confirmation);
              setConfirmation(null);
            })}>{confirmation === 'confirm' ? '确认并计入报表' : '取消确认'}</Button>
          </>}>
          <p>租赁月份 {data.month}</p>
          {confirmation === 'confirm' ? <>
            <p>本月合计 {data.grand_total === null ? '留空' : formatMoney(data.grand_total) + ' 元'}</p>
            <p>已关联 {data.linked_project_count} 个项目，待确认 {data.pending_count} 条。</p>
            {(data.pending_count > 0 || data.unlinked_positive.length > 0) && <div className="equipment-receipt" role="alert">
              请核对待确认条目和未关联位置。仍可确认，报表只计入已关联项目的金额。
            </div>}
            {data.unlinked_positive.length > 0 && <>
              <p>未关联且小计为正的位置</p>
              <ul>{data.unlinked_positive.map(({ name, amount, line_count }) =>
                <li key={name}>{name} · {formatMoney(amount)} 元 · {line_count} 条</li>
              )}</ul>
            </>}
          </> : <p>取消确认后，过程资料和机械费报表的本月租赁费会留空，累计会扣除本月金额。</p>}
          {action.error && <p role="alert">{action.error}</p>}
        </LedgerModal>
      )}
      {jumpNotice && <div className="equipment-receipt" role="status">{jumpNotice}</div>}
      {!!data?.projects.length && (
        <nav className="equipment-rental-nav" aria-label="项目快速导航" onDragEnd={clearDrag}>
          {data.projects.map(group => {
            const key = groupKey(group);
            const pending = group.lines.filter(line => line.pending_action_type !== 'none').length;
            const zeroTotal = group.subtotal !== null && Number(group.subtotal) === 0;
            return (
              <Button key={key} size="small" shape="round"
                className={group.subtotal === null ? 'equipment-project-pill equipment-project-unbilled' : 'equipment-project-pill'}
                draggable={canReorder}
                data-drop={dropSpot?.key === key ? (dropSpot.after ? 'after' : 'before') : undefined}
                aria-controls={projectAnchor(group)}
                onDragStart={event => {
                  if (!canReorder) { event.preventDefault(); return; }
                  dragSource.current = key;
                  event.dataTransfer.effectAllowed = 'move';
                  event.dataTransfer.setData('text/plain', group.project_name);
                }}
                onDragOver={event => {
                  if (!canReorder || !dragSource.current || dragSource.current === key) {
                    setDropSpot(null);
                    return;
                  }
                  event.preventDefault();
                  event.dataTransfer.dropEffect = 'move';
                  const after = dropAfter(event);
                  setDropSpot(current => current?.key === key && current.after === after ? current : { key, after });
                }}
                onDragLeave={event => {
                  if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
                  setDropSpot(current => current?.key === key ? null : current);
                }}
                onDrop={event => {
                  const source = dragSource.current;
                  if (!source) return;
                  event.preventDefault();
                  clearDrag();
                  moveProject(source, key, dropAfter(event));
                }}
                onClick={() => {
                  const project = document.getElementById(projectAnchor(group));
                  if (project) scrollToEquipmentTarget(project);
                }}>
                {group.project_name}
                {group.subtotal === null ? <span>· 未计租</span> : <span className={zeroTotal ? 'equipment-project-zero' : undefined}>
                  · ¥{formatMoney(group.subtotal)}
                </span>}
                {!!pending && <span className="equipment-nav-pending" aria-label={pending + ' 项待定'}>{pending}</span>}
              </Button>
            );
          })}
        </nav>
      )}
      {data && (
        <div className="equipment-rental-scroll" ref={scroll} tabIndex={0} role="region" aria-label="月租赁明细">
          <div className="equipment-rental-grid">
            {data.projects.map((g, index) => (
              <ProjectGrid
                key={month + groupKey(g)}
                first={index === 0}
                jumpTarget={jumpProject === groupKey(g)}
                saving={savingCells}
                group={g}
                month={month}
                only={only}
                context={context}
                columns={columns}
                scale={scale}
              />
            ))}
          </div>
        </div>
      )}
      {data && (
        <div className="equipment-total">
          本月总计　{formatMoney(data.grand_total)} 元 <small>零合计项目保留在列表，打印导出时跳过。</small>
        </div>
      )}
    </div>
  );
}
