import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import type { ColDef, ColGroupDef, GridApi } from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import type { AgGridReactProps } from 'ag-grid-react';
import Button from 'antd/es/button';
import { gridTheme, contentWidth, pageGridGeometry } from './grid';
import { PreparedGrid, useGridPresentation } from './grid-presentation';
import type { GridMeasurement } from './grid-presentation';
import type { ColumnWidthData } from './grid-content-widths';
import { useGridWidths } from './grid-widths';
import { GridColumnSettingsTrigger, useGridColumnSettings } from './grid-column-settings';
import { useRetainedGridColumns } from './grid-layout';
import { PageActivity } from '@/shared/ui/page-activity';
import { useFirstReadGrid } from '@/shared/ui/read-region';
const businessTheme=gridTheme.withParams({autoHeightMinBodyHeight:36});
const businessColumnDefaults = { sortable: false, resizable: true, suppressMovable: true, wrapHeaderText: true };
const readColumnDefaults={sortable:false,resizable:true,suppressMovable:true,wrapText:true,autoHeight:true,wrapHeaderText:true,autoHeaderHeight:true};
type BusinessGridProps<T>={
  table: string; rows: T[]; columns: (ColDef<T> | ColGroupDef<T>)[]; rowId: (row: T) => string;
  totals?: T[]; label: string; scope?: string; scale?: number; className?: string; style?: CSSProperties;
  domLayout: 'normal' | 'autoHeight'; context?: unknown;
  rowMinimum?: number;
  gridClassName?: string;
  singleLine?: boolean;
  measurement?: GridMeasurement<T>;
  contentWidths?: ColumnWidthData<T>;
  columnSettings?: boolean;
  grid?: Omit<AgGridReactProps<T>, 'columnDefs' | 'rowHeight' | 'headerHeight' | 'context'>;
};
function businessColumns<T>(columns:(ColDef<T>|ColGroupDef<T>)[],scale:number,singleLine=false):(ColDef<T>|ColGroupDef<T>)[]{
  return columns.map(column=>'children'in column?{...column,children:businessColumns(column.children,scale,singleLine)}:
    {...('initialWidth'in column||'width'in column||'minWidth'in column?{}:contentWidth(88,320,scale,1)),wrapText:!singleLine,
      ...(singleLine?{wrapHeaderText:false,autoHeight:false,autoHeaderHeight:false}:{}),...column});
}

function fixedHeightColumns<T>(columns: (ColDef<T> | ColGroupDef<T>)[]): string[] {
  return columns.flatMap(column => {
    if ('children' in column) return fixedHeightColumns(column.children);
    const id = column.colId ?? column.field;
    return id && !column.wrapText && !column.autoHeight ? [id] : [];
  });
}

export function BusinessGrid<T>({ table, rows, columns, rowId, totals, label, scope = table, scale: suppliedScale,
  className = '', style, domLayout, grid = {}, context, rowMinimum, gridClassName='',singleLine=false,measurement, contentWidths, columnSettings = true, initialScroll }: BusinessGridProps<T> & { initialScroll?: 'bottom' }) {
  const root = useRef<HTMLDivElement>(null);
  const api = useRef<GridApi<T> | null>(null), initialScrollApplied = useRef(false);
  const active=useContext(PageActivity);
  const scale = suppliedScale ?? (Number(getComputedStyle(document.documentElement).getPropertyValue('--fscale')) || 1);
  const totalRows = useMemo(() => totals ?? [], [totals]);
  const definitions = useMemo(() => businessColumns(columns,scale,singleLine), [columns, scale,singleLine]);
  const layoutMeasurement = useMemo(() => singleLine && !Array.isArray(measurement)
    ? { ...measurement, fixedHeight: [...measurement?.fixedHeight ?? [], ...fixedHeightColumns(definitions)] }
    : measurement, [definitions, measurement, singleLine]);
  const presentation = useGridPresentation({table, root, active, rows, totals: totalRows, columns: definitions,
    rowId, scale, scope, identity: scope, context, columnSettings, ...(layoutMeasurement===undefined?{}:{measurement:layoutMeasurement}),...(rowMinimum===undefined?{}:{rowMinimum}),
    ...(contentWidths ? { contentWidths } : {})});
  useLayoutEffect(() => {
    if (initialScroll !== 'bottom' || initialScrollApplied.current || !active || !presentation.visible || presentation.state !== 'ready' || !rows.length) return;
    const last = (api.current?.getDisplayedRowCount() ?? 0) - 1;
    if (last >= 0) {
      api.current?.ensureIndexVisible(last, 'bottom');
      initialScrollApplied.current = true;
    }
  }, [active, initialScroll, presentation.state, presentation.visible, rows.length]);
  return <div className={`business-grid-view ${className}`}>
    <PreparedGrid presentation={presentation} className={'business-grid '+gridClassName+(singleLine?' grid-single-line':'')} style={style} role="region" aria-label={label}
      grid={{theme: businessTheme, domLayout, groupHeaderHeight:pageGridGeometry(scale).groupHeaderHeight, getRowId: p => rowId(p.data),
        suppressColumnVirtualisation: true, suppressCellFocus: true,suppressScrollOnNewData:true,animateRows:false,
        defaultColDef: businessColumnDefaults,
        ...grid, onGridReady: event => { api.current = event.api; grid.onGridReady?.(event); }}} />
  </div>;
}

export function ReadGrid<T>({table,rows,columns,rowId,totals,label,scale:suppliedScale,className='',style,domLayout,grid={},context,singleLine=false,fitOnFirstRender=false,contentWidths,columnSettings=true}:BusinessGridProps<T> & {fitOnFirstRender?: boolean}) {
  const root=useRef<HTMLDivElement>(null),[api,setApi]=useState<GridApi<T>|null>(null);
  const active=useContext(PageActivity);
  const scale=suppliedScale??(Number(getComputedStyle(document.documentElement).getPropertyValue('--fscale'))||1);
  const widths=useGridWidths(table,root,scale,active,contentWidths ? { content: contentWidths } : undefined),[ready,setReady]=useState(false),[error,setError]=useState(''),[rendered,setRendered]=useState(0),[retry,setRetry]=useState(0);
  useFirstReadGrid(error ? 'error' : ready ? 'ready' : 'preparing');
  const totalRows=useMemo(()=>totals??[],[totals]);
  const definitions=useMemo(()=>businessColumns(columns,scale,singleLine),[columns,scale,singleLine]);
  const settings=useGridColumnSettings<T>(table,definitions,{enabled:columnSettings,savedWidths:widths.savedWidths});
  const defaults=useMemo(()=>singleLine?{...readColumnDefaults,wrapText:false,autoHeight:false,wrapHeaderText:false,autoHeaderHeight:false}:readColumnDefaults,[singleLine]);
  const retained=useRetainedGridColumns(definitions,root,widths.layoutKey);
  const activeWidths=useMemo(()=>widths.columns(retained),[retained,widths.columns]);
  const materialized=useMemo(()=>settings.applyColumns(activeWidths,scale,widths.savedWidths),[settings.applyColumns,activeWidths,scale,widths.savedWidths]);
  useEffect(()=>{if(api&&!rows.length)setRendered(n=>n||1);},[api,rows.length]);
  useEffect(()=>{
    const node=root.current;if(!active||!node||!api||!rendered||ready)return;let cancelled=false,frame=0;
    const nextFrame=()=>new Promise<void>(resolve=>{frame=requestAnimationFrame(()=>resolve());});
    void (async()=>{try {
      await widths.fit(fitOnFirstRender);
      if(cancelled||api.isDestroyed())return;
      api.resetRowHeights();
      const renderedRows=()=>{
        if(domLayout!=='autoHeight')return true;
        const ids=new Set([...node.querySelectorAll('.ag-row[row-id]')].map(row=>row.getAttribute('row-id')));
        const viewport=node.querySelector<HTMLElement>('.ag-body-horizontal-scroll-viewport');
        const scrollbar=node.querySelector<HTMLElement>('.ag-body-horizontal-scroll');
        const needsScroll=Boolean(api.getGridOption('alwaysShowHorizontalScroll'))||Boolean(viewport&&viewport.scrollWidth>viewport.clientWidth+1);
        return rows.every(row=>ids.has(rowId(row)))&&(!rows.length||!scrollbar||api.getGridOption('suppressHorizontalScroll')||!needsScroll||scrollbar.offsetHeight>0);
      };
      do { await nextFrame(); if(cancelled||api.isDestroyed())return; } while(!api.isAnimationFrameQueueEmpty()||!renderedRows());
      setReady(true);setError('');
    } catch(failure) {if(!cancelled)setError(failure instanceof Error?failure.message:'表格尺寸准备失败，请重试。');}})();
    return()=>{cancelled=true;cancelAnimationFrame(frame);};
  },[api,rendered,retry,active,ready,rows,rowId,domLayout,widths.fit,fitOnFirstRender]);
  const {onGridReady,onFirstDataRendered,...options}=grid;
  return <div className={`business-grid-view ${className}`}>
    <div ref={root} className={'business-grid grid-has-col-settings'+(singleLine?' grid-single-line':'')} role="region" aria-label={label} data-layout-state={error?'error':ready?'ready':'preparing'} inert={!ready} style={{...style,visibility:ready?style?.visibility:'hidden'}}>
      <AgGridReact<T> theme={businessTheme} {...pageGridGeometry(scale)} defaultColDef={defaults} suppressCellFocus suppressColumnVirtualisation
        suppressScrollOnNewData animateRows={false} {...options} domLayout={domLayout} context={context} columnDefs={materialized} rowData={rows} pinnedBottomRowData={totalRows} getRowId={p=>rowId(p.data)} {...(fitOnFirstRender ? {} : {autoSizeStrategy:widths.strategy})}
        onGridReady={e=>{widths.attach(e.api);settings.attach(e.api);setApi(e.api);onGridReady?.(e);}} onFirstDataRendered={e=>{setRendered(n=>n||1);onFirstDataRendered?.(e);}}/>
      <GridColumnSettingsTrigger rootRef={root} settings={settings} widths={widths} />
    </div>{error&&<p role="alert">{error}<Button onClick={()=>setRetry(n=>n+1)}>重试表格加载</Button></p>}
  </div>;
}
