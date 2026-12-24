import { useMemo } from 'react';
import type { ComponentProps, RefObject } from 'react';
import Button from 'antd/es/button';
import { AgGridReact } from 'ag-grid-react';
import type { AgGridReactProps } from 'ag-grid-react';
import type { ColDef, ColGroupDef } from 'ag-grid-community';
import { pageGridGeometry } from './grid';
import { useRetainedGridColumns, useTextGridLayout } from './grid-layout';
import type { TextGridColumn } from './grid-layout';
import type { ColumnWidthData } from './grid-content-widths';
import { initialLayoutColumns, rendererLayoutColumns } from './grid-render-layout';
import { useGridWidths } from './grid-widths';
import { GridColumnSettingsTrigger, useGridColumnSettings } from './grid-column-settings';
import { useFirstReadGrid } from '@/shared/ui/read-region';

export type GridMeasurement<T> = TextGridColumn<T>[] | {
  signature?: (row: T, column: string, pinned: boolean) => string;
  textOnly?: readonly string[];
  fixedHeight?: readonly string[];
  remeasureOnValueChange?: readonly string[];
};
const details = Symbol('grid-presentation');

export function useGridPresentation<T>({table, columns, context, measurement, scale, rowMinimum, contentWidths, columnSettings = true, ...layout}: {
  columns: (ColDef<T> | ColGroupDef<T>)[]; context?: unknown; measurement?: GridMeasurement<T>;
  root: RefObject<HTMLDivElement | null>; active: boolean;
  table: string; rows: T[]; totals: T[]; rowId: (row: T) => string; scope: string; identity: string; scale: number;
  rowMinimum?: number;
  contentWidths?: ColumnWidthData<T>;
  columnSettings?: boolean;
}) {
  const widths = useGridWidths(table, layout.root, scale, layout.active, contentWidths ? { content: contentWidths } : undefined);
  const settings = useGridColumnSettings<T>(table, columns, { enabled: columnSettings, savedWidths: widths.savedWidths });
  const retained = useRetainedGridColumns(columns, layout.root, contentWidths?.fullRows ? widths.layoutKey : `${widths.layoutKey}:${layout.scope}:${layout.rows.length ? 'content' : 'empty'}`);
  const materialized=useMemo(()=>widths.columns(retained),[retained,widths.columns]);
  const configured=useMemo(()=>settings.applyColumns(materialized,scale,widths.savedWidths),[settings.applyColumns,materialized,scale,widths.savedWidths]);
  const definitions = useMemo(() => initialLayoutColumns(configured), [configured]);
  const prepared = useMemo(() => {
    if (Array.isArray(measurement)) return measurement;
    const fixedHeight = new Set(measurement?.fixedHeight);
    const remeasure = new Set(measurement?.remeasureOnValueChange);
    return rendererLayoutColumns(definitions, context, measurement?.signature).map(column => {
      if (fixedHeight.has(column.id)) return { ...column, fixedHeight: true };
      if (remeasure.has(column.id)) column.remeasureOnValueChange = true;
      if (!measurement?.textOnly?.includes(column.id)) return column;
      const {render: _render, signature: _signature, ...text} = column;
      return text;
    });
  }, [definitions, context, measurement]);
  const geometry = {...pageGridGeometry(scale),...(rowMinimum===undefined?{}:{rowHeight:rowMinimum})};
  const preparation = useTextGridLayout({...layout, columns: prepared, minimum: geometry.rowHeight, headerMinimum: geometry.headerHeight,fit:widths.fit});
  return {state: preparation.state, visible: !preparation.concealed && preparation.state !== 'preparing' && preparation.state !== 'error',
    [details]: {root: layout.root, definitions, context, geometry, preparation, widths, settings, rows: layout.rows, totals: layout.totals, active: layout.active}};
}

export function PreparedGrid<T>({presentation, grid, errorClassName, scrollClassName, attachRoot = true, ...container}: Omit<ComponentProps<'div'>, 'ref' | 'children'> & {
  presentation: ReturnType<typeof useGridPresentation<T>>;
  grid: Omit<AgGridReactProps<T>, 'columnDefs' | 'rowHeight' | 'headerHeight' | 'context'>;
  errorClassName?: string;
  scrollClassName?: string;
  attachRoot?: boolean;
}) {
  const {visible} = presentation, {root, definitions, context, geometry, preparation, widths, settings, rows, totals} = presentation[details];
  useFirstReadGrid(preparation.state === 'error' ? 'error' : preparation.state === 'ready' && visible ? 'ready' : 'preparing');
  const {onGridReady, rowData = rows, ...options} = grid;
  const containerClassName = `${container.className ?? ''} grid-has-col-settings`.trim();
  const surface = <div {...container} className={containerClassName} ref={attachRoot ? root : undefined} inert={!visible || container.inert} style={{...container.style, visibility: visible ? container.style?.visibility : 'hidden'}}
      data-layout-state={preparation.state} data-layout-error={preparation.error || undefined} aria-busy={preparation.state !== 'ready'}>
      <AgGridReact<T> {...options} autoSizeStrategy={widths.strategy} columnDefs={definitions} rowData={rowData} pinnedBottomRowData={totals} context={context} rowHeight={geometry.rowHeight} headerHeight={geometry.headerHeight}
        onGridReady={event => { widths.attach(event.api); settings.attach(event.api); preparation.attach(event.api); onGridReady?.(event); }} />
      <GridColumnSettingsTrigger rootRef={root} settings={settings} widths={widths} />
    </div>;
  return <>
    {scrollClassName ? <div className={scrollClassName}>{surface}</div> : surface}
    {preparation.measurement}
    {preparation.error && <p className={errorClassName} role="alert">{preparation.error}<Button onClick={preparation.retry}>重试表格加载</Button></p>}
  </>;
}
