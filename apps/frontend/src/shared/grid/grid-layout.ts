import { createElement, Fragment, useLayoutEffect, useRef, useState } from 'react';
import { createPortal, flushSync } from 'react-dom';
import type { ReactNode, RefObject } from 'react';
import type { ColDef, ColGroupDef, GridApi, IRowNode } from 'ag-grid-community';
import { textMeasurementContext } from '@/shared/ui/appearance-ready';
import { fitRetryEvents, gridTextEditor } from './grid-content-widths';

export interface TextGridColumn<T> {
  id: string;
  text: (row: T, pinned?: boolean) => string;
  wrap: boolean;
  fixedHeight?: boolean;
  className?: string;
  render?: (row: T, pinned: boolean) => ReactNode;
  signature?: (row: T, pinned: boolean) => string;
  remeasureOnValueChange?: boolean;
  span?: (row: T, pinned: boolean) => number;
}

const sizingKeys = ['width','initialWidth','minWidth','maxWidth','flex','initialFlex'] as const;
function initialSizing<T>(columns:(ColDef<T>|ColGroupDef<T>)[], prepared: boolean):(ColDef<T>|ColGroupDef<T>)[]{
  return columns.map(column=>{
    if('children'in column)return {...column,children:initialSizing(column.children, prepared)};
    const {width,flex,...rest}=column;
    if (prepared) {
      delete rest.autoHeight;
      delete rest.autoHeaderHeight;
      if (rest.wrapText || rest.cellRenderer || rest.cellRendererSelector) rest.suppressAutoSize ??= true;
    }
    return {...rest,...(width===undefined?{}:{initialWidth:width}),...(flex===undefined?{}:{initialFlex:flex??0})};
  });
}
function retainSizing<T>(columns:(ColDef<T>|ColGroupDef<T>)[], previous:(ColDef<T>|ColGroupDef<T>)[]):(ColDef<T>|ColGroupDef<T>)[] {
  const old=new Map(previous.flatMap(column=>'children'in column?[]:[[column.colId??column.field,column] as const]));
  return columns.map(column=>{
    if('children'in column){const group=previous.find(item=>'children'in item&&item.groupId===column.groupId&&item.headerName===column.headerName);return {...column,children:retainSizing(column.children,group&&'children'in group?group.children:[])};}
    const prior=old.get(column.colId??column.field);if(!prior)return column;
    const next={...column};for(const key of sizingKeys){delete next[key];const value=prior[key];if(typeof value==='number')next[key]=value;else if(key==='flex'&&value===null)next.flex=null;}
    return next;
  });
}
export function useRetainedGridColumns<T>(columns: (ColDef<T>|ColGroupDef<T>)[], root: RefObject<HTMLElement | null>, layoutKey: string|number = '', prepared = false) {
  const [displayed, setDisplayed] = useState(()=>initialSizing(columns, prepared));
  const applied = useRef({ columns, layoutKey, prepared });
  useLayoutEffect(() => {
    if (applied.current.columns === columns && applied.current.layoutKey === layoutKey && applied.current.prepared === prepared) return;
    const node = root.current; let frame = 0;
    const publish = () => {
      if (node?.contains(document.activeElement) && document.activeElement?.matches('input:not([type=checkbox]):not([type=radio]),select,textarea')) return;
      const changed = applied.current.layoutKey !== layoutKey;
      const next = initialSizing(columns, prepared);
      setDisplayed(previous => changed ? next : retainSizing(next, previous));
      applied.current = { columns, layoutKey, prepared };
      node?.removeEventListener('focusout', released);
    };
    const released = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(publish); };
    node?.addEventListener('focusout', released); publish();
    return () => { cancelAnimationFrame(frame); node?.removeEventListener('focusout', released); };
  }, [columns, root, layoutKey, prepared]);
  return displayed;
}

type RowHeights = Map<string, number>;
type HeightColumn<T> = Omit<TextGridColumn<T>, 'span'> & { width: (row: T, pinned: boolean) => number };
const maxCachedCellHeights = 65_536;

export function planGridRowHeights<T>(rows: readonly T[], columns: readonly HeightColumn<T>[], pinned: boolean,
  rowId: (row: T) => string, minimum: number, cache: Map<string, number>) {
  type CellJob = { key: string; text: string; column: HeightColumn<T>; width: number; row: T; ids: string[] };
  const jobs: CellJob[] = [];
  const heights: RowHeights = new Map();
  const planners = columns.map(column => {
    const byWidth = new Map<number, Map<string, number | CellJob>>();
    return (row: T) => {
      const width = column.width(row, pinned);
      const text = column.render && column.signature ? undefined : column.text(row, pinned);
      const signature = column.signature?.(row, pinned) ?? text ?? '';
      let byValue = byWidth.get(width);
      if (!byValue) byWidth.set(width, byValue = new Map());
      const known = byValue.get(signature);
      if (known !== undefined) return known;
      const key = JSON.stringify([column.id, column.className, column.wrap, Boolean(column.render), pinned, width, signature]);
      const cached = cache.get(key);
      if (cached !== undefined) {
        byValue.set(signature, cached);
        return cached;
      }
      const job = { key, width, text: text ?? column.text(row, pinned), column, row, ids: [] };
      byValue.set(signature, job);
      jobs.push(job);
      return job;
    };
  });
  if (planners.length) for (const row of rows) {
    let id: string | undefined, height = minimum;
    for (const plan of planners) {
      const cell = plan(row);
      if (typeof cell === 'number') height = Math.max(height, cell);
      else cell.ids.push(id ??= rowId(row));
    }
    if (height > minimum) heights.set(id ?? rowId(row), height);
  }
  return { heights, jobs, complete(job: CellJob, height: number) {
    if (cache.size >= maxCachedCellHeights) {
      const oldest = cache.keys().next();
      if (!oldest.done) cache.delete(oldest.value);
    }
    cache.set(job.key, height);
    if (height > minimum) for (const id of job.ids) heights.set(id, Math.max(height, heights.get(id) ?? minimum));
  } };
}

export function plainTextFitsLine(text: string, available: number, fontSize: number, measure: (text: string) => number) {
  if (/[\r\n]/.test(text)) return false;
  if (text.length * fontSize * 2 <= available && /^[\x20-\x7e\u3400-\u9fff]*$/.test(text)) return true;
  return measure(text) <= available;
}

export function applyGridRowHeights<T>(grid: GridApi<T>, rowId: (row: T) => string, minimum: number,
  previous: { minimum: number; rows: RowHeights }, rows: RowHeights, totals: RowHeights) {
  let changed = false;
  const apply = (node: IRowNode<T>, sizes: RowHeights) => {
    if (node.data) {
      const height = sizes.get(rowId(node.data)) ?? minimum;
      if (Math.abs((node.rowHeight ?? 0) - height) >= .1) { node.setRowHeight(height); changed = true; }
    }
  };
  if (previous.minimum !== minimum || previous.rows.size !== rows.size
      || (previous.rows !== rows && [...rows].some(([id, height]) => previous.rows.get(id) !== height))) {
    grid.forEachNode(node => apply(node, rows));
  }
  for (let i = 0; i < grid.getPinnedBottomRowCount(); i++) {
    const node = grid.getPinnedBottomRow(i);
    if (node) apply(node, totals);
  }
  if (changed) grid.onRowHeightChanged();
}

export function useTextGridLayout<T>({ root, active, rows, totals, columns, rowId, minimum, headerMinimum, scope, identity, fit }: {
  root: RefObject<HTMLElement | null>; active: boolean; rows: T[]; totals: T[];
  scope: string; identity: string; columns: TextGridColumn<T>[]; rowId: (row: T) => string; minimum: number; headerMinimum: number;
  fit?: () => boolean | Promise<boolean>;
}) {
  const [measurement, setMeasurement] = useState<{ owner: symbol; content: ReactNode } | null>(null);
  const [api, attach] = useState<GridApi<T> | null>(null);
  const [state, setState] = useState<'preparing' | 'updating' | 'ready' | 'error'>('preparing');
  const [error, setError] = useState(''), [retry, setRetry] = useState(0);
  const configured = useRef<GridApi<T> | null>(null), rowSize = useRef({minimum,rowId});
  rowSize.current = {minimum,rowId};
  const ready = useRef(false);
  const heights = useRef({ minimum, rows: new Map<string, number>(), totals: new Map<string, number>() });
  const fitted = useRef('');
  type CellMeasurements = {
    key: string; grid: GridApi<T>; sizes: Map<string, number>;
    plainRows: WeakMap<T[], { key: string; columns: TextGridColumn<T>[]; rowId: (row: T) => string; heights: RowHeights }>;
  };
  const currentSizes = useRef<CellMeasurements | null>(null);
  const headerSize = useRef({ grid: api, key: '', height: headerMinimum });
  const prepared = useRef<{ grid: GridApi<T>; rows: T[]; totals: T[]; columns: TextGridColumn<T>[]; rowId: (row: T) => string; geometry: string; scope: string; identity: string; errors:string } | null>(null);
  const appliedScope = useRef(scope), appliedIdentity = useRef(identity);
  useLayoutEffect(() => {
    const node = root.current;
    if (!api || !node || !active) return;
    const grid = api;
    if (configured.current !== grid) {
      ready.current = false;
      fitted.current = '';
      heights.current = { minimum, rows: new Map(), totals: new Map() };
      setState('preparing');
      grid.setGridOption('getRowHeight', p => p.data
        ? (p.node.rowPinned ? heights.current.totals : heights.current.rows).get(rowSize.current.rowId(p.data)) ?? rowSize.current.minimum
        : rowSize.current.minimum);
      configured.current = grid;
    }
    let disposed = false, version = 0, frame = 0, pendingEdit = false, pendingFit = false;
    const cancelled = (run: number) => disposed || run !== version || grid.isDestroyed();
    const editable = () => grid.getEditingCells().length > 0 || node.contains(document.activeElement) && document.activeElement?.matches(gridTextEditor);
    const waitForEditor = () => {
      if (!editable()) return false;
      pendingEdit = true;
      return true;
    };
    const geometryStamp = () => {
      const css = getComputedStyle(node!.querySelector('.ag-root') ?? node!);
      return `${node!.clientWidth}:${grid.getGridOption('domLayout') === 'autoHeight' ? 'natural' : node!.clientHeight}:${css.fontFamily}:${css.fontSize}:${css.fontWeight}:${css.lineHeight}:${minimum}:${headerMinimum}:${grid.getAllDisplayedColumns().map(c => `${c.getColId()}:${c.getActualWidth()}:${c.getColDef().headerName ?? ''}`).join('|')}`;
    };
    const schedule = () => { if (ready.current) setState('updating'); version++; cancelAnimationFrame(frame); frame = requestAnimationFrame(() => { void prepare(version); }); };
    async function prepare(run: number) {
      if (cancelled(run) || !node!.clientWidth) return;
      const previous = prepared.current;
      const errors=[...node!.querySelectorAll('.ag-row [role=alert],.ag-row .has-error,.ag-row .process-cell-error')].map(element=>element.textContent).join('\n');
      const layoutChanged=!previous||previous.grid!==grid||previous.scope!==scope||previous.identity!==identity||previous.geometry!==geometryStamp();
      const wrapping = columns.filter(column => !column.fixedHeight && (column.wrap || column.render));
      const priorColumns = new Map(previous?.columns.map(column => [column.id, column]));
      const changedColumns = previous?.columns !== columns && (wrapping.some(column => {
        const prior = priorColumns.get(column.id);
        return !prior || prior.fixedHeight || prior.wrap !== column.wrap || Boolean(prior.render) !== Boolean(column.render) || prior.className !== column.className;
      }) || previous?.columns.some(column => !column.fixedHeight && (column.wrap || column.render) && !wrapping.some(item => item.id === column.id)));
      const sameRows=(current:T[],old:T[])=>current===old || current.length===old.length&&current.every((row,index)=>row===old[index] || rowId(row)===rowId(old[index]!));
      const proseChanged=(current:T[],old:T[],pinned:boolean)=>current.some((row,index)=>{
        if(row===old[index])return false;
        return wrapping.some(column=>{
          if (!column.wrap) return false;
          const prior=priorColumns.get(column.id);if(!prior)return true;
          if (column.remeasureOnValueChange) {
            const previousValue = (prior.signature ?? prior.text)(old[index]!, pinned);
            return previousValue !== (column.signature ?? column.text)(row, pinned);
          }
          const before=prior.text(old[index]!,pinned),after=column.text(row,pinned);
          return before!==after&&!(/^[\d\s,.%¥￥()+−+—-]*$/.test(before)&&/^[\d\s,.%¥￥()+−+—-]*$/.test(after));
        });
      });
      if (previous&&!layoutChanged&&!changedColumns&&previous.errors===errors&&sameRows(rows,previous.rows)&&sameRows(totals,previous.totals)
          &&(rows===previous.rows||!proseChanged(rows,previous.rows,false))&&(totals===previous.totals||!proseChanged(totals,previous.totals,true))) {
        const now = performance.now();
        node!.dataset.layoutTiming = JSON.stringify({started:now,applied:now,measured:0,reused:true,minimum,rows:rows.length,width:node!.clientWidth});
        prepared.current={...previous,rows,totals,columns,rowId};
        setState('ready'); setError(''); return;
      }
      if (waitForEditor()) return;
      pendingEdit = false;
      const started = performance.now();
      const owner = Symbol();
      const clearMeasurement = () => setMeasurement(current => current?.owner === owner ? null : current);
      let host: HTMLDivElement | undefined;
      try {
        if (layoutChanged && fitted.current !== `${scope}:${identity}:${geometryStamp()}`) {
          const success = await fit?.();
          if (cancelled(run)) return;
          pendingFit = success === false;
          if (pendingFit) return;
          if (!node!.clientWidth || waitForEditor()) return;
          fitted.current = `${scope}:${identity}:${geometryStamp()}`;
        }
        const displayed = grid.getAllDisplayedColumns();
        const gridRoot = node!.querySelector<HTMLElement>('.ag-root');
        const viewport = node!.querySelector<HTMLElement>('.ag-grid-viewport,.ag-body-viewport');
        if (!gridRoot || !viewport) throw new Error('表格尺寸准备失败，请重试。');
        const getHost = () => {
          if (host) return host;
          host = document.createElement('div');
          host.className = 'ag-row grid-layout-measure';
          host.ariaHidden = 'true';
          host.inert = true;
          Object.assign(host.style, { display: 'block', position: 'fixed', left: '-100000px', top: '0', height: 'auto', width: 'max-content', visibility: 'hidden', pointerEvents: 'none', contain: 'layout style' });
          gridRoot.append(host);
          return host;
        };
        const plannedWidths = displayed.map(column => column.getActualWidth());
        const widthById = new Map(displayed.map((column, index) => [column.getColId(), plannedWidths[index]!]));
        const heightColumns = wrapping.flatMap(column => {
          const width = widthById.get(column.id);
          if (width === undefined) return [];
          const start = column.span ? displayed.findIndex(item => item.getColId() === column.id) : -1;
          return [{ ...column, width: (row: T, pinned: boolean) => {
            const span = Math.max(1, Math.floor(column.span?.(row, pinned) ?? 1));
            if (span === 1) return width;
            let sum = 0;
            for (let index = start; index < Math.min(start + span, plannedWidths.length); index++) sum += plannedWidths[index]!;
            return sum;
          } }];
        });
        const css = getComputedStyle(gridRoot);
        const appearanceKey = JSON.stringify([identity, css.font, css.fontFamily, css.fontSize, css.lineHeight, minimum]);
        let measurements = currentSizes.current;
        if (measurements?.key !== appearanceKey || measurements.grid !== grid) {
          currentSizes.current = measurements = { key: appearanceKey, grid, sizes: new Map(), plainRows: new WeakMap() };
        }
        const widthKey = JSON.stringify([...widthById]);
        const plain = heightColumns.every(column => !column.render);
        const published = plain ? measurements.plainRows.get(rows) : undefined;
        const body = published?.key === widthKey && published.columns === columns && published.rowId === rowId
          ? undefined : planGridRowHeights(rows, heightColumns, false, rowId, minimum, measurements.sizes);
        const footer = planGridRowHeights(totals, heightColumns, true, rowId, minimum, measurements.sizes);
        let measured = 0, yieldedAt = performance.now();
        const plans = [[body, false], [footer, true]] as const;
        const geometry = new Map<string, { padding: number; fontSize: number; font: string; fits: boolean }>();
        let rowBorder = 0;
        function readGeometry() {
          const target = getHost();
          const rowCss = getComputedStyle(target);
          rowBorder = (parseFloat(rowCss.borderTopWidth) || 0) + (parseFloat(rowCss.borderBottomWidth) || 0);
        }
        type HeightJob = ReturnType<typeof planGridRowHeights<T>>['jobs'][number];
        function createCell(job: HeightJob, weight: number) {
          const cell = document.createElement('div');
          cell.className = `ag-cell ag-cell-not-inline-editing ${job.column.wrap ? 'ag-cell-wrap-text' : ''} ${job.column.className ?? ''}`;
          cell.setAttribute('col-id', job.column.id);
          Object.assign(cell.style, { position: 'relative', height: 'auto', minHeight: '0', width: `${job.width}px`, fontWeight: String(weight) });
          if (!job.column.render) {
            const text = document.createElement('div');
            text.className = job.column.className ?? '';
            text.textContent = job.text;
            cell.append(text);
          }
          return cell;
        }
        for (const [plan, pinned] of plans) {
          if (!plan?.jobs.length) continue;
          const target = getHost();
          const weight = pinned ? 600 : 400;
          readGeometry();
          const context = textMeasurementContext();
          const samples = new Map<string, HTMLDivElement>();
          for (const job of plan.jobs) if (!job.column.render && !samples.has(job.column.id)) {
            const cell = createCell(job, weight);
            target.append(cell);
            samples.set(job.column.id, cell);
          }
          for (const [id, cell] of samples) {
            const cellCss = getComputedStyle(cell);
            const textCss = getComputedStyle(cell.firstElementChild!);
            const padding = (parseFloat(cellCss.paddingLeft) || 0) + (parseFloat(cellCss.paddingRight) || 0)
              + (parseFloat(cellCss.borderLeftWidth) || 0) + (parseFloat(cellCss.borderRightWidth) || 0);
            const lineHeight = parseFloat(textCss.lineHeight) + (parseFloat(cellCss.paddingTop) || 0) + (parseFloat(cellCss.paddingBottom) || 0)
              + (parseFloat(cellCss.borderTopWidth) || 0) + (parseFloat(cellCss.borderBottomWidth) || 0) + rowBorder;
            geometry.set(id, { padding, fontSize: parseFloat(textCss.fontSize),
              font: `${textCss.fontStyle} ${textCss.fontWeight} ${textCss.fontSize} ${textCss.fontFamily}`,
              fits: Math.ceil(lineHeight) <= minimum && textCss.letterSpacing === 'normal' && textCss.wordSpacing === '0px' });
          }
          target.replaceChildren();
          const plainJobs: HeightJob[] = [], richJobs: HeightJob[] = [];
          let currentFont = '';
          for (const job of plan.jobs) {
            if (job.column.render) {
              richJobs.push(job);
              continue;
            }
            const style = geometry.get(job.column.id);
            if (context && style?.fits && plainTextFitsLine(job.text, job.width - style.padding, style.fontSize, text => {
              if (currentFont !== style.font) { context.font = style.font; currentFont = style.font; }
              return context.measureText(text).width;
            })) plan.complete(job, minimum);
            else plainJobs.push(job);
          }
          for (const [jobs, batchSize, rich] of [[plainJobs, 128, false], [richJobs, 16, true]] as const) {
            for (let start = 0; start < jobs.length; start += batchSize) {
              const batch = jobs.slice(start, start + batchSize);
              const elements = batch.map(job => createCell(job, weight));
              target.append(...elements);
              if (rich) {
                flushSync(() => setMeasurement({ owner, content: createElement(Fragment, null, ...batch.map((job, index) => createPortal(
                  createElement('div', { className: 'ag-cell-wrapper', style: { width: '100%', height: 'auto' } },
                    createElement('span', { className: 'ag-cell-value', style: { width: '100%' } }, job.column.render?.(job.row, pinned))),
                  elements[index]!, job.key))) }));
                if (cancelled(run)) return;
              }
              elements.forEach((cell, index) => plan.complete(batch[index]!, Math.ceil(cell.getBoundingClientRect().height + rowBorder)));
              measured += batch.length;
              if (rich) flushSync(clearMeasurement);
              target.replaceChildren();
              if (performance.now() - yieldedAt > 8 && start + batchSize < jobs.length) {
                await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
                yieldedAt = performance.now();
              }
              if (cancelled(run)) return;
            }
          }
        }
        const nextRows = body?.heights ?? published!.heights;
        const headerKey = JSON.stringify([css.font, css.fontSize, css.fontFamily, css.lineHeight, headerMinimum,
          displayed.map(column => {
            const definition = column.getColDef();
            return [column.getColId(), widthById.get(column.getColId()), definition.headerName, definition.wrapHeaderText];
          })]);
        const cachedHeader = headerSize.current.grid === grid && headerSize.current.key === headerKey;
        let header = cachedHeader ? headerSize.current.height : headerMinimum;
        if (!cachedHeader && displayed.some(column => column.getColDef().wrapHeaderText !== false)) {
          const target = getHost();
          const headers = [...node!.querySelectorAll<HTMLElement>('.ag-header-cell')].map(element => ({
            element, width: widthById.get(element.getAttribute('col-id')!) ?? element.offsetWidth,
          }));
          const clones = headers.map(({element, width}) => {
            const clone = element.cloneNode(true) as HTMLElement;
            Object.assign(clone.style, { position: 'relative', height: 'auto', minHeight: '0', width: `${width}px` });
            for (const label of clone.querySelectorAll<HTMLElement>('.ag-header-cell-label,.ag-header-cell-comp-wrapper')) Object.assign(label.style, { height: 'auto', minHeight: '0' });
            return clone;
          });
          target.append(...clones);
          for (const clone of clones) header = Math.max(header, Math.ceil(clone.getBoundingClientRect().height));
          target.replaceChildren();
        }
        headerSize.current = { grid, key: headerKey, height: header };
        if (cancelled(run) || waitForEditor()) return;
        // constraint: AG Grid applies these heights before the next animation frame can be canceled.
        prepared.current = null;
        const previousHeights = heights.current;
        heights.current = { minimum, rows: nextRows, totals: footer.heights };
        if (Math.abs((grid.getGridOption('headerHeight') ?? headerMinimum) - header) >= .5) grid.setGridOption('headerHeight', header);
        applyGridRowHeights(grid, rowId, minimum, previousHeights, nextRows, footer.heights);
        await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
        if (cancelled(run)) return;
        if (grid.getGridOption('domLayout') === 'autoHeight') {
          const expected = rows.map(rowId);
          const mounted = () => {
            const ids = new Set([...node!.querySelectorAll('.ag-row[row-id]')].map(row => row.getAttribute('row-id')));
            const center = node!.querySelector<HTMLElement>('.ag-body-horizontal-scroll-viewport');
            const horizontal = node!.querySelector<HTMLElement>('.ag-body-horizontal-scroll');
            const needsHorizontal = Boolean(grid.getGridOption('alwaysShowHorizontalScroll')) || Boolean(center && center.scrollWidth > center.clientWidth + 1);
            const scrollbarReady = !rows.length || !horizontal || Boolean(grid.getGridOption('suppressHorizontalScroll')) || (!needsHorizontal || horizontal.offsetHeight > 0);
            return scrollbarReady && grid.isAnimationFrameQueueEmpty() && expected.every(id => ids.has(id));
          };
          while (!mounted()) {
            await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
            if (cancelled(run)) return;
          }
        }
        if (scope !== appliedScope.current) viewport.scrollTop = 0;
        const finalColumns = grid.getAllDisplayedColumns();
        if (finalColumns.length !== displayed.length || finalColumns.some((column, i) => column.getColId() !== displayed[i]!.getColId() || column.getActualWidth() !== plannedWidths[i])) {
          prepared.current = null;
          schedule(); return;
        }
        if (plain) {
          measurements.plainRows.set(rows, { key: widthKey, columns, rowId, heights: nextRows });
        }
        appliedScope.current = scope; appliedIdentity.current = identity;
        node!.dataset.layoutTiming = JSON.stringify({ started, applied: performance.now(), measured, reused: false, minimum, rows: rows.length, width: node!.clientWidth });
        prepared.current = { grid, rows, totals, columns, rowId, geometry: geometryStamp(), scope, identity, errors };
        ready.current = true; setState('ready'); setError('');
      } catch (failure) {
        if (!cancelled(run)) { setError(failure instanceof Error ? failure.message : '表格尺寸准备失败，请重试。'); setState(ready.current ? 'ready' : 'error'); }
      } finally { clearMeasurement(); host?.remove(); }
    }
    let width = node.clientWidth, height = node.clientHeight, font = getComputedStyle(node).font;
    const resize = new ResizeObserver(() => { const next = node.clientWidth, nextHeight = node.clientHeight; const changed = next !== width || grid.getGridOption('domLayout') !== 'autoHeight' && nextHeight !== height; width = next; height = nextHeight; if (next && changed) schedule(); });
    resize.observe(node);
    const appearance = new MutationObserver(() => { const next = getComputedStyle(node).font; if (next !== font) { font = next; schedule(); } });
    appearance.observe(document.documentElement, { attributes: true, attributeFilter: ['style', 'class'] });
    const resized = (event: { finished?: boolean }) => { if (event.finished) schedule(); };
    const retryFit = () => { if (pendingFit) schedule(); };
    for (const event of fitRetryEvents) grid.addEventListener(event, retryFit);
    grid.addEventListener('columnResized', resized);
    grid.addEventListener('columnVisible', schedule);
    grid.addEventListener('columnPinned', schedule);
    grid.addEventListener('columnMoved', schedule);
    const afterEdit = () => { if (pendingEdit) schedule(); };
    grid.addEventListener('cellEditingStopped', afterEdit);
    node.addEventListener('focusout', afterEdit);
    schedule();
    return () => {
      disposed = true;
      cancelAnimationFrame(frame);
      resize.disconnect();
      appearance.disconnect();
      for (const event of fitRetryEvents) grid.removeEventListener(event, retryFit);
      grid.removeEventListener('columnResized', resized);
      grid.removeEventListener('columnVisible', schedule);
      grid.removeEventListener('columnPinned', schedule);
      grid.removeEventListener('columnMoved', schedule);
      grid.removeEventListener('cellEditingStopped', afterEdit);
      node.removeEventListener('focusout', afterEdit);
    };
  }, [api, active, root, rows, totals, columns, rowId, minimum, headerMinimum, scope, identity, retry,fit]);
  return { attach, state, error, measurement: measurement?.content ?? null, concealed: ready.current && appliedIdentity.current !== identity, retry: () => setRetry(n => n + 1) };
}
