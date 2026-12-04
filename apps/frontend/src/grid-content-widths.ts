import type { ColDef, ColumnResizedEvent, GridApi } from 'ag-grid-community';
import { collectTextFonts, textMeasurementContext } from './appearance-ready';

type ColumnWidth = { id: string } & (
  | { kind: 'bounded'; width: number; expand?: boolean; pinned?: boolean }
  | { kind: 'demand'; minimum: number; typical: number; preferred: number; pinned?: boolean }
);

export function allocateColumnWidths(columns: readonly ColumnWidth[], available: number) {
  const base = columns.map(column => column.kind === 'bounded' ? column.width : column.minimum);
  const typical = columns.map(column => column.kind === 'demand' ? column.typical - column.minimum : 0);
  const longer = columns.map(column => column.kind === 'demand' ? column.preferred - column.typical : 0);
  const typicalNeed = typical.reduce((sum, width) => sum + width, 0);
  const longerNeed = longer.reduce((sum, width) => sum + width, 0);
  const extra = Math.max(0, Math.floor(available) - base.reduce((sum, width) => sum + width, 0));
  const toTypical = typicalNeed ? Math.min(1, extra / typicalNeed) : 0;
  const toLongest = longerNeed ? Math.max(0, Math.min(1, (extra - typicalNeed) / longerNeed)) : 0;
  const candidates = columns.filter(column => column.kind === 'demand').filter(column => !column.pinned);
  const withText = candidates.filter(column => column.preferred > column.minimum);
  const fillColumns = candidates.length
    ? (withText.length ? withText : candidates)
    : columns.filter(column => column.kind === 'bounded' && column.expand && !column.pinned);
  const fill = new Set(fillColumns.map(column => column.id));
  const surplus = fill.size ? Math.max(0, extra - typicalNeed - longerNeed) / fill.size : 0;
  let allocated = 0;
  let rounded = 0;
  return new Map(columns.map((column, index) => {
    allocated += typical[index]! * toTypical + longer[index]! * toLongest + (fill.has(column.id) ? surplus : 0);
    const next = Math.round(allocated);
    const width = base[index]! + next - rounded;
    rounded = next;
    return [column.id, width];
  }));
}

type Font = { size?: number; weight?: number; tabular?: boolean };
export interface WidthMeasure {
  text: (value: unknown, font?: Font) => number;
  buttons: (labels: readonly string[], options?: { padding?: number; gap?: number; scalePadding?: boolean; border?: number }) => number;
  px: (width: number) => number;
}
type Sample<T> = (row: T, measure: WidthMeasure, pinned: boolean) => number;
type ColumnContentOptions = { expand?: boolean; compact?: boolean };
interface ColumnContent<T> extends ColumnContentOptions {
  kind: ColumnWidth['kind'];
  sample?: Sample<T>;
  minimum?: (measure: WidthMeasure) => number;
}
export interface ColumnWidthData<T> {
  rows: readonly T[];
  totals?: readonly T[];
  readableTextWidth?: number;
  fullRows?: readonly T[];
  retainBy?: (row: T) => string | number;
}

export function contentColumn<T>(kind: ColumnContent<T>['kind'], sample?: Sample<T>, minimum?: ColumnContent<T>['minimum'],
  options?: ColumnContentOptions) {
  return { initialWidth: 100, initialFlex: 0, suppressAutoSize: true, context: { columnContent: { kind, sample, minimum, ...options } } };
}

function columnContent<T>(definition: ColDef<T>): ColumnContent<T> | undefined {
  return definition.context?.columnContent;
}

const horizontalInsets = (css: CSSStyleDeclaration) =>
  [css.paddingLeft, css.paddingRight, css.borderLeftWidth, css.borderRightWidth].reduce((sum, value) => sum + (parseFloat(value) || 0), 0);

function countSample<T>(counts: Map<T, number>, value: T) {
  counts.set(value, (counts.get(value) ?? 0) + 1);
}

function percentile95(samples: Map<number, number>, count: number) {
  let rank = Math.ceil(count * .95);
  for (const [width, frequency] of [...samples].sort(([left], [right]) => left - right)) {
    rank -= frequency;
    if (rank <= 0) return width;
  }
  return 0;
}

function createMeasure(scale: number, body: CSSStyleDeclaration, context: CanvasRenderingContext2D) {
  const px = (width: number) => width * scale;
  const fonts = collectTextFonts();
  const family = body.fontFamily, defaultSize = body.fontSize;
  const metrics = new Map<string, { font: string; widths: Map<unknown, number | null>; digitWidth?: number }>();
  let collecting = true, pending = false, currentFont = '';
  const text: WidthMeasure['text'] = (value, { size, weight = 400, tabular } = {}) => {
    const key = `${weight}:${size ?? ''}:${tabular ? 1 : 0}`;
    let metric = metrics.get(key);
    if (!metric) {
      const font = `${weight} ${size === undefined ? defaultSize : px(size) + 'px'} ${family}`;
      metrics.set(key, metric = { font, widths: new Map() });
    }
    const {font, widths} = metric;
    const label = typeof value === 'object' && value !== null || typeof value === 'function' ? String(value) : value ?? '';
    const cached = widths.get(label);
    if (typeof cached === 'number') return cached;
    const content = String(label);
    const digitsReady = !collecting || !tabular || fonts.add('0123456789', weight);
    if (collecting && (cached === null || !fonts.add(content, weight) || !digitsReady)) {
      widths.set(label, null);
      pending = true;
      return 0;
    }
    if (currentFont !== font) { context.font = font; currentFont = font; }
    let width = 0;
    const digitWidth = tabular ? metric.digitWidth ??= Math.max(...Array.from('0123456789', digit => context.measureText(digit).width)) : 0;
    for (const line of content.split(/\r?\n/)) {
      const digits = tabular ? line.match(/\d/g)?.length ?? 0 : 0;
      const measured = digits
        ? context.measureText(line.replace(/\d/g, '')).width + digitWidth * digits
        : context.measureText(line).width;
      width = Math.max(width, measured);
    }
    widths.set(label, width);
    return width;
  };
  const buttons: WidthMeasure['buttons'] = (labels, { padding = 8, gap = 4, scalePadding = true, border = 2 } = {}) =>
    labels.reduce((sum, label) => sum + text(label, { size: 12 }) + (scalePadding ? px(2 * padding) : 2 * padding) + border, 0)
      + px(gap) * Math.max(0, labels.length - 1);
  return {
    measure: { text, buttons, px },
    sample(read: () => number) {
      pending = false;
      const width = read();
      return pending ? undefined : width;
    },
    async finish() { await fonts.load(); collecting = false; currentFont = ''; },
  };
}

async function measureColumns<T>(api: GridApi<T>, root: HTMLElement, scale: number, data: ColumnWidthData<T>) {
  const grid = root.querySelector<HTMLElement>('.ag-root');
  const context = textMeasurementContext();
  if (!grid || !context) return new Map<string, ColumnWidth>();
  const body = getComputedStyle(grid);
  const sample = grid.querySelector<HTMLElement>('.ag-row:not(.ag-row-pinned) .ag-cell');
  const cellInsets = sample ? horizontalInsets(getComputedStyle(sample)) : 8 * scale + 2;
  const headers = new Map([...grid.querySelectorAll<HTMLElement>('.ag-header-cell[col-id]')].map(element => [element.getAttribute('col-id'), element]));
  const columns = api.getAllDisplayedColumns().flatMap(column => {
    const definition = column.getColDef();
    const content = columnContent(definition);
    if (!content) return [];
    const id = column.getColId();
    const header = headers.get(id);
    const headerCss = header ? getComputedStyle(header) : body;
    const sort = header?.querySelector<HTMLElement>('.ag-sort-ascending-icon');
    const sortIcon = sort?.querySelector<HTMLElement>('.ag-icon');
    const sortSize = sortIcon ? parseFloat(getComputedStyle(sortIcon).fontSize) || 16 : 16;
    const sortPadding = sort ? horizontalInsets(getComputedStyle(sort)) : 4;
    const headerInsets = horizontalInsets(headerCss) + (definition.sortable ? sortSize + sortPadding : 0)
      + (definition.headerComponentParams?.compactReset === false ? 28 * scale : 0);
    const label = definition.headerName ?? id;
    const headerFont = { size: parseFloat(headerCss.fontSize) / scale, weight: Number(headerCss.fontWeight) || 500 };
    return [{ id, content, label, headerFont, headerInsets, field: definition.field, pinned: Boolean(definition.pinned), minWidth: column.getMinWidth() }];
  });
  const { measure, sample: measured, finish } = createMeasure(scale, body, context);
  const pending: (() => void)[] = [];
  const record = (read: () => number, apply: (width: number) => void) => {
    const width = measured(read);
    if (width === undefined) pending.push(() => apply(read()));
    else apply(width);
  };
  const results = columns.map(column => {
    const { id, content, label, headerFont, headerInsets, field, pinned } = column;
    let floor = 0;
    record(() => Math.max(measure.text(label, headerFont) + headerInsets, (content.minimum?.(measure) ?? 0) + cellInsets), width => { floor = width; });
    let widest = 0;
    const samples = content.kind === 'demand' ? new Map<number, number>() : undefined;
    const add = (width: number, count: number) => {
      widest = Math.max(widest, width);
      if (samples && count) samples.set(width, (samples.get(width) ?? 0) + count);
    };
    const read = content.sample;
    if (read) {
      for (const row of data.rows) record(() => read(row, measure, false), width => add(width, 1));
      for (const row of data.totals ?? []) record(() => read(row, measure, true), width => add(width, 0));
    } else if (field) {
      const value = (row: T): unknown => Object.getOwnPropertyDescriptor(row, field)?.value;
      const counts = new Map<unknown, number>();
      for (const row of data.rows) countSample(counts, value(row));
      for (const [raw, count] of counts) record(() => measure.text(raw), width => add(width, count));
      for (const row of data.totals ?? []) record(() => measure.text(value(row), { weight: 600 }), width => add(width, 0));
    }
    return (): ColumnWidth => {
      const headerWidth = Math.max(column.minWidth, Math.ceil(floor));
      const preferred = Math.max(headerWidth, Math.ceil(widest + cellInsets));
      if (!samples) return { id, kind: 'bounded', width: preferred, expand: content.expand ?? false, pinned };
      const typical = Math.max(headerWidth, Math.ceil(percentile95(samples, data.rows.length) + cellInsets));
      const shortTextWidth = !content.compact && typical <= 132 * scale ? typical : headerWidth;
      const minimum = Math.max(shortTextWidth, Math.min(typical, Math.ceil((data.readableTextWidth ?? 0) * scale)));
      return { id, kind: 'demand', minimum, typical, preferred, pinned };
    };
  });
  if (pending.length) {
    await finish();
    for (const complete of pending) complete();
  }
  return new Map(results.map(result => {
    const width = result();
    return [width.id, width];
  }));
}

export const gridTextEditor = 'input:not([type=checkbox]):not([type=radio]), select, textarea';

export function bindContentColumnWidths<T>(api: GridApi<T>, root: HTMLElement, view: () => {
  active: boolean;
  scale: number;
  layoutKey: string;
  content: ColumnWidthData<T> | undefined;
  dragging: string | null;
}, isManual: (id: string) => boolean) {
  type Snapshot = {
    data: ColumnWidthData<T>; key: string; columns: unknown[];
    promise: Promise<Map<string, ColumnWidth>>;
  };
  let snapshot: Snapshot | undefined;
  let fullSnapshot: Snapshot | undefined;
  let applied: { snapshot: Snapshot; widths: Map<string, ColumnWidth> } | undefined;
  let frame = 0;
  let disposed = false;
  let deferred = false;
  const editing = () => api.getEditingCells().length > 0 ||
    root.contains(document.activeElement) && document.activeElement?.matches(gridTextEditor);
  async function fit() {
    const { active, scale, layoutKey: key, content: data, dragging } = view();
    if (disposed || !active || !data || dragging || api.isDestroyed() || !root.clientWidth) return;
    if (editing()) { deferred = true; return; }
    deferred = false;
    const displayed = api.getAllDisplayedColumns();
    const columns = displayed.map(column => column.getColDef());
    const matches = (entry: Snapshot | undefined) => entry && entry.key === key
      && entry.data.rows === data.rows && entry.data.totals === data.totals
      && entry.data.fullRows === data.fullRows && entry.data.readableTextWidth === data.readableTextWidth
      && entry.columns.length === columns.length && columns.every((column, index) => column === entry.columns[index]);
    if (fullSnapshot && (fullSnapshot.data.rows !== data.fullRows || fullSnapshot.key !== key)) {
      fullSnapshot = undefined;
    }
    if (!snapshot || !matches(snapshot)) {
      snapshot = fullSnapshot && matches(fullSnapshot) ? fullSnapshot : { data, key, columns, promise: measureColumns(api, root, scale, data) };
    }
    const requested = snapshot;
    if (data.rows === data.fullRows) fullSnapshot = requested;
    const measured = await requested.promise;
    const current = view();
    if (disposed || snapshot !== requested || api.isDestroyed() || !current.active || current.dragging
        || current.layoutKey !== key || current.content?.rows !== data.rows || current.content?.totals !== data.totals
        || current.content?.fullRows !== data.fullRows || current.content?.readableTextWidth !== data.readableTextWidth) return;
    if (editing()) { deferred = true; return; }
    const currentColumns = api.getAllDisplayedColumns();
    if (currentColumns.length !== columns.length || currentColumns.some((column, index) => column.getColDef() !== columns[index])) return;

    if (applied?.snapshot !== requested) {
      const prior = applied;
      const retain = data.retainBy;
      const previous = prior?.snapshot.data.rows;
      if (retain && prior?.snapshot.key === key && previous?.length === data.rows.length
          && previous.every((row, index) => retain(row) === retain(data.rows[index]!))) {
        for (const [id, column] of measured) {
          const old = prior.widths.get(id);
          if (column.kind === 'demand' && old?.kind === 'demand') {
            column.minimum = old.minimum;
            column.typical = old.typical;
            column.preferred = old.preferred;
          }
          if (column.kind === 'bounded' && old?.kind === 'bounded') column.width = Math.max(column.width, old.width);
        }
      }
      applied = { snapshot: requested, widths: measured };
    }
    const grid = root.querySelector<HTMLElement>('.ag-root');
    if (!grid?.clientWidth) return;
    const scrollbar = grid.querySelector<HTMLElement>('.ag-body-vertical-scroll:not(.ag-invisible):not(.ag-hidden)');
    const widths = allocateColumnWidths(api.getAllDisplayedColumns().map(column => {
      const id = column.getColId();
      return (!isManual(id) && measured.get(id)) || { id, kind: 'bounded', width: column.getActualWidth() };
    }), grid.clientWidth - (scrollbar?.offsetWidth ?? 0));
    const changes = api.getAllDisplayedColumns().flatMap(column => {
      const id = column.getColId(), newWidth = widths.get(id);
      return newWidth !== undefined && newWidth !== column.getActualWidth() && !isManual(id)
        ? [{ key: id, newWidth }] : [];
    });
    if (changes.length) api.setColumnWidths(changes);
  }
  const schedule = () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => { void fit(); });
  };
  const resized = (event: ColumnResizedEvent<T>) => { if (event.finished && event.source === 'uiColumnResized') schedule(); };
  const afterEdit = () => { if (deferred) schedule(); };
  const releaseEditor = (event: FocusEvent) => {
    if (event.target instanceof Element && event.target.matches(gridTextEditor)
        && !(event.relatedTarget instanceof Element && root.contains(event.relatedTarget) && event.relatedTarget.matches(gridTextEditor))) afterEdit();
  };
  const events = ['firstDataRendered', 'newColumnsLoaded', 'columnVisible', 'gridSizeChanged', 'dragCancelled'] as const;
  for (const event of events) api.addEventListener(event, schedule);
  api.addEventListener('columnResized', resized);
  api.addEventListener('cellEditingStopped', afterEdit);
  root.addEventListener('focusout', releaseEditor);
  const scrollbar = root.querySelector('.ag-body-vertical-scroll');
  const observer = new ResizeObserver(schedule);
  if (scrollbar) observer.observe(scrollbar);
  schedule();
  return { fit, schedule, dispose: () => {
    disposed = true;
    cancelAnimationFrame(frame);
    observer.disconnect();
    root.removeEventListener('focusout', releaseEditor);
    if (!api.isDestroyed()) {
      for (const event of events) api.removeEventListener(event, schedule);
      api.removeEventListener('columnResized', resized);
      api.removeEventListener('cellEditingStopped', afterEdit);
    }
  } };
}
