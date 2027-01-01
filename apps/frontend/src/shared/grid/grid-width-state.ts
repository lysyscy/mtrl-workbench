import { preferenceChannels } from './grid-preferences';
import type { GridStorage } from './grid-preferences';
import type { ColDef, ColGroupDef, ColumnResizedEvent, ColumnState, GridApi } from 'ag-grid-community';

type Widths = Record<string, number>;
export function gridWidthKey(owner: string, table: string) {
  return `mtrl:grid-widths:v1:${JSON.stringify([owner, table])}`;
}
function readGridWidths(text: string): Widths {
  const saved: unknown = JSON.parse(text);
  if (!saved || typeof saved !== 'object' || !('version' in saved) || saved.version !== 1 || !('widths' in saved) || !saved.widths || typeof saved.widths !== 'object' || Array.isArray(saved.widths)) throw new Error('无效的列宽设置');
  return Object.fromEntries(Object.entries(saved.widths).filter(([id, width]) => id && typeof width === 'number' && Number.isFinite(width) && width > 0 && width <= 10000));
}
const widthChannels = preferenceChannels<Widths>({
  empty: () => ({}),
  parse: readGridWidths,
  serialize: widths => JSON.stringify({ version: 1, widths }),
  errors: {
    read: '浏览器未能读取列宽设置，当前使用自动列宽。',
    save: '列宽仅本次有效，浏览器未能保存。',
    reset: '已恢复自动列宽，但浏览器未能清除旧设置，刷新后可能恢复旧列宽。',
  },
});

export function gridWidthPreferences(owner: string, table: string, storage: GridStorage) {
  return widthChannels(gridWidthKey(owner, table), storage);
}

export interface ColumnSizing {
  scale: number;
  savedWidths: Readonly<Record<string, number>>;
  dragging?: string | null;
}

export function sizeColumn<T>(column: ColDef<T>, { scale, savedWidths, dragging }: ColumnSizing): ColDef<T> {
  const id = column.colId ?? String(column.field);
  const saved = savedWidths[id];
  const manual = saved !== undefined || id === dragging;
  const next = { ...column };
  if (column.resizable !== false) {
    next.context = { ...column.context, manualWidthBounds: { manual } };
    if (manual) {
      delete next.minWidth;
      delete next.maxWidth;
    }
  }
  if (!column.pinned) return next;
  const flex = column.flex ?? column.initialFlex;
  if (flex !== undefined) next.suppressAutoSize ??= true;
  if (flex && flex > 0) {
    delete next.initialFlex;
    next.flex = null;
    next.initialWidth = saved !== undefined ? saved * scale
      : column.width ?? column.initialWidth ?? column.minWidth ?? Math.round(120 * scale);
  }
  return next;
}

export function bindGridColumns(api: GridApi, options: {
  preferences: ReturnType<typeof gridWidthPreferences>;
  scale: () => number;
  layoutKey: () => string;
  activeDragId: () => string | null;
  dragFinished: () => void;
  onReset: () => void;
}) {
  const { preferences } = options;
  let layout = options.layoutKey();
  let drag: { colId: string; width: number; flex: number | null } | null = null;
  const pinned = new Map<string, number | undefined>();
  for (const { colId, pinned: side } of api.getColumnState()) {
    if (side) pinned.set(colId, undefined);
  }

  function apply(state: ColumnState[], applyOrder = false) {
    if (state.length && !api.isDestroyed()) api.applyColumnState({ state, applyOrder });
  }

  function beginDrag(colId: string) {
    const column = api.getColumn(colId);
    if (!column) return;
    drag = { colId, width: column.getActualWidth(), flex: column.getFlex() ?? null };
    if (drag.flex) apply([{ ...drag, flex: null }]);
  }

  function restoreDrag() {
    if (!drag) return;
    apply([drag]);
    drag = null;
    options.dragFinished();
  }

  function resized(event: ColumnResizedEvent) {
    if (event.source !== 'uiColumnResized' || !event.finished) return;
    const target = drag && api.getColumn(drag.colId);
    if (drag && target && Math.abs(target.getActualWidth() - drag.width) < .1) {
      restoreDrag();
      return;
    }
    drag = null;
    const widths = { ...preferences.getValue() };
    for (const column of target ? [target] : event.columns ?? (event.column ? [event.column] : [])) {
      const { minWidth, maxWidth } = column.getColDef();
      if (minWidth !== undefined && minWidth === maxWidth) continue;
      widths[column.getColId()] = column.getActualWidth() / options.scale();
    }
    preferences.save(widths);
    options.dragFinished();
  }

  function fit(includeFlex = false) {
    if (api.isDestroyed()) return;
    const widths = preferences.getValue();
    const columns = api.getAllDisplayedColumns().filter(column =>
      !Object.hasOwn(widths, column.getColId()) && (includeFlex || !column.getFlex()) && !column.getColDef().suppressAutoSize);
    if (columns.length) api.autoSizeColumns(columns, true);
  }

  function boundsReady(columns: (ColDef | ColGroupDef)[]): boolean {
    return columns.every(column => {
      if ('children' in column) return boundsReady(column.children);
      const id = column.colId ?? String(column.field);
      return !column.context?.manualWidthBounds ||
        column.context.manualWidthBounds.manual === (id === options.activeDragId() || Object.hasOwn(preferences.getValue(), id));
    });
  }

  function columnsLoaded() {
    if (api.isDestroyed() || !boundsReady(api.getGridOption('columnDefs') ?? [])) return;
    const widths = preferences.getValue();
    const state = api.getColumnState();
    const unpinned = new Set(pinned.keys());
    for (const { colId, pinned: side, width } of state) {
      if (!side) continue;
      unpinned.delete(colId);
      if (!pinned.has(colId)) {
        const definition = api.getColumn(colId)?.getColDef();
        pinned.set(colId, definition?.flex === null && !Object.hasOwn(widths, colId) ? width ?? undefined : undefined);
      }
    }
    if (layout !== options.layoutKey()) {
      layout = options.layoutKey();
      const retained = state.map(({ width: _width, flex: _flex, ...rest }) => {
        const width = pinned.get(rest.colId);
        return width === undefined || Object.hasOwn(widths, rest.colId) ? rest : { ...rest, width };
      });
      api.resetColumnState();
      apply(retained, true);
      fit();
    }

    const changes: ColumnState[] = [];
    for (const colId of unpinned) {
      pinned.delete(colId);
      if (Object.hasOwn(widths, colId) || colId === options.activeDragId()) continue;
      const flex = api.getColumn(colId)?.getColDef().initialFlex;
      if (flex && flex > 0) changes.push({ colId, flex });
    }
    for (const [colId, width] of Object.entries(widths)) {
      const column = api.getColumn(colId);
      if (!column || colId === options.activeDragId()) continue;
      const { minWidth, maxWidth } = column.getColDef();
      if (minWidth !== undefined && minWidth === maxWidth) continue;
      const target = Math.max(minWidth ?? 20, Math.min(maxWidth ?? Infinity, width * options.scale()));
      if (Math.abs(column.getActualWidth() - target) >= .1 || column.getFlex()) {
        changes.push({ colId, width: target, flex: null });
      }
    }
    apply(changes);
  }

  const unsubscribe = preferences.subscribe(reset => { if (reset) options.onReset(); });
  api.addEventListener('columnResized', resized);
  api.addEventListener('dragCancelled', restoreDrag);
  api.addEventListener('newColumnsLoaded', columnsLoaded);
  columnsLoaded();
  return { fit, reset: preferences.reset, beginDrag, dispose() {
    unsubscribe();
    if (api.isDestroyed()) return;
    api.removeEventListener('columnResized', resized);
    api.removeEventListener('newColumnsLoaded', columnsLoaded);
    api.removeEventListener('dragCancelled', restoreDrag);
  }};
}
