import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import type { RefObject } from 'react';
import type { ColDef, ColGroupDef, GridApi, SizeColumnsToContentStrategy } from 'ag-grid-community';
import { bindGridWidths, gridWidthPreferences } from './grid-width-state';
import { bindContentColumnWidths } from './grid-content-widths';
import type { ColumnWidthData } from './grid-content-widths';
import { GridWidthOwner } from './grid-width-owner';
import { manualGridColumns, widthModeColumns } from './grid-manual-widths';

export function useGridWidths<T = unknown>(table: string, root: RefObject<HTMLElement | null>, scale: number, active: boolean,
  { content, resetOnContainerResize = !content }: { content?: ColumnWidthData<T>; resetOnContainerResize?: boolean } = {}) {
  const owner = useContext(GridWidthOwner),[layoutRevision,setLayoutRevision]=useState(0),[dragging,setDragging]=useState<string|null>(null);
  const preferences=useMemo(()=>gridWidthPreferences(owner,table,()=>window.localStorage),[owner,table]);
  const revision=useSyncExternalStore(preferences.subscribe,preferences.getSnapshot);
  const manualIds=useMemo(()=>new Set([...Object.keys(preferences.getWidths()),...(dragging?[dragging]:[])]),[preferences,revision,dragging]);
  const current = useRef({scale, active,layoutKey:`${scale}:${layoutRevision}`,dragging,content});
  current.current = {scale, active,layoutKey:`${scale}:${layoutRevision}`,dragging,content};
  const binding = useRef<ReturnType<typeof bindGridWidths> | null>(null), cleanup = useRef<(() => void) | null>(null);
  const contentBinding = useRef<ReturnType<typeof bindContentColumnWidths<T>> | null>(null);
  const strategy = useMemo<SizeColumnsToContentStrategy>(() => ({
    type: 'fitCellContents', skipHeader: true,
    get columnLimits() {
      return Object.entries(preferences.getWidths()).map(([colId, width]) => {
        const pixels = width * current.current.scale;
        return {colId, minWidth:pixels, maxWidth:pixels};
      });
    },
  }), [preferences]);
  const attach = useCallback((api: GridApi) => {
    cleanup.current?.();
    const controller = bindGridWidths(api, {owner, table, storage: () => window.localStorage, scale: () => current.current.scale,
      layoutKey:()=>current.current.layoutKey,
      activeDragId:()=>current.current.dragging,
      dragFinished:()=>setDragging(null),
      changed: (_custom, _error, reset) => {if(reset)setLayoutRevision(n=>n+1);}});
    binding.current = controller;
    const node = root.current;
    const fitted = node && current.current.content ? bindContentColumnWidths<T>(api, node, () => ({...current.current, layoutKey: current.current.layoutKey + ':' + preferences.getSnapshot()}),
      id => Object.hasOwn(preferences.getWidths(), id)) : null;
    contentBinding.current = fitted;
    const capture=(event:PointerEvent)=>{
      if(event.button!==0)return;
      const target=event.target instanceof Element?event.target:null;
      const id=target?.closest('.ag-header-cell-resize')?.closest('.ag-header-cell')?.getAttribute('col-id');
      if(id){
        controller.beginDrag(id);
        const column=api.getColumn(id);
        if(column?.getFlex())api.applyColumnState({state:[{colId:id,width:column.getActualWidth(),flex:null}]});
        flushSync(()=>setDragging(id));
      }
    };
    node?.addEventListener('pointerdown',capture,true);
    let width=node?.clientWidth??0;
    const resize = node && resetOnContainerResize ? new ResizeObserver(() => {
      const next = node.clientWidth;
      if (!next || next === width) return;
      width = next;
      setLayoutRevision(n => n + 1);
    }) : null;
    if(node)resize?.observe(node);
    cleanup.current = () => {node?.removeEventListener('pointerdown',capture,true);resize?.disconnect();fitted?.dispose();controller.dispose();};
    api.addEventListener('gridPreDestroyed', cleanup.current);
  }, [owner, table, root, resetOnContainerResize, preferences]);
  useEffect(() => () => cleanup.current?.(), []);
  useLayoutEffect(() => { binding.current?.apply(); }, [scale, active,layoutRevision]);
  useLayoutEffect(() => { contentBinding.current?.schedule(); }, [active, scale, layoutRevision, revision, content?.rows, content?.totals, content?.fullRows, content?.readableTextWidth]);
  const fit = useCallback((includeFlex = false) => {
    binding.current?.fit(includeFlex);
    return contentBinding.current?.fit();
  }, []);
  const columns=useCallback(<T,>(definitions:(ColDef<T>|ColGroupDef<T>)[])=>widthModeColumns(manualGridColumns(definitions),manualIds),[manualIds]);
  return {attach, strategy,columns,savedWidths:preferences.getWidths(),custom:Object.keys(preferences.getWidths()).length>0,error:preferences.getError(),layoutKey:current.current.layoutKey, reset: () => binding.current?.reset(),fit};
}
