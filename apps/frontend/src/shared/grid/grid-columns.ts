import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { flushSync } from 'react-dom';
import type { RefObject } from 'react';
import type { ColDef, ColGroupDef, GridApi, SizeColumnsToContentStrategy } from 'ag-grid-community';
import { bindGridColumns, gridWidthPreferences } from './grid-width-state';
import { bindContentColumnWidths } from './grid-content-widths';
import type { ColumnWidthData } from './grid-content-widths';
import { GridWidthOwner } from './grid-width-owner';
import { useRetainedGridColumns } from './grid-layout';
import {
  applyColumnSettingsToDefs, extractColumnMeta, gridColumnSettingsStore, hasGroupedHeaders,
  isColumnSettingsCustomized, reconcileColumnSettings, reorderColumnWithinGroup, setColumnPin, toggleColumnVisibility,
} from './grid-column-settings-state';
import type { ColumnPinState, ColumnSettingEntry } from './grid-column-settings-state';

const storage = () => window.localStorage;

export function useGridColumns<T>({ table, columns, root, scale, active, content, columnSettings = true, prepared }: {
  table: string;
  columns: (ColDef<T> | ColGroupDef<T>)[];
  root: RefObject<HTMLElement | null>;
  scale: number;
  active: boolean;
  content?: ColumnWidthData<T> | undefined;
  columnSettings?: boolean;
  prepared?: { scope: string; hasRows: boolean } | undefined;
}) {
  const owner = useContext(GridWidthOwner);
  const preferences = useMemo(() => gridWidthPreferences(owner, table, storage), [owner, table]);
  const store = useMemo(() => gridColumnSettingsStore(owner, table, storage), [owner, table]);
  const revision = useSyncExternalStore(preferences.subscribe, preferences.getSnapshot);
  useSyncExternalStore(store.subscribe, store.getSnapshot);
  const savedWidths = preferences.getValue();
  const savedEntries = store.getValue();
  const [layoutRevision, setLayoutRevision] = useState(0);
  const [dragging, setDragging] = useState<string | null>(null);
  const layoutKey = `${scale}:${layoutRevision}`;
  const scope = prepared && !content?.fullRows ? `${layoutKey}:${prepared.scope}:${prepared.hasRows ? 'content' : 'empty'}` : layoutKey;
  const retained = useRetainedGridColumns(columns, root, scope, !!prepared);
  const enabled = columnSettings && !hasGroupedHeaders(retained);
  const metas = useMemo(() => enabled ? extractColumnMeta(retained) : [], [enabled, retained]);
  const entries = useMemo(() => reconcileColumnSettings(metas, savedEntries), [metas, savedEntries]);
  const definitions = useMemo(() => applyColumnSettingsToDefs(retained, enabled ? entries : null, {
    scale, savedWidths, dragging,
  }), [retained, enabled, entries, scale, savedWidths, dragging]);

  useEffect(() => {
    const reload = (event: StorageEvent) => {
      if (event.key === store.key) store.reloadFromStorage();
    };
    window.addEventListener('storage', reload);
    return () => window.removeEventListener('storage', reload);
  }, [store]);

  function commit(next: ColumnSettingEntry[]) {
    if (!enabled) return;
    if (isColumnSettingsCustomized(metas, next)) store.save(next);
    else store.reset();
  }
  const settings = {
    enabled, metas, entries, error: store.getError(),
    customized: isColumnSettingsCustomized(metas, entries),
    toggleVisible: (id: string) => commit(toggleColumnVisibility(entries, id)),
    setPin: (id: string, pin: ColumnPinState) => commit(setColumnPin(entries, id, pin)),
    reorder: (pin: ColumnPinState, from: string, to: string, position?: 'before' | 'after') =>
      commit(reorderColumnWithinGroup(entries, pin, from, to, position)),
    reset: () => { if (enabled) store.reset(); },
  };

  const current = useRef({ scale, active, layoutKey, dragging, content });
  current.current = { scale, active, layoutKey, dragging, content };
  const binding = useRef<ReturnType<typeof bindGridColumns> | null>(null);
  const cleanup = useRef<(() => void) | null>(null);
  const contentBinding = useRef<ReturnType<typeof bindContentColumnWidths<T>> | null>(null);
  const strategy = useMemo<SizeColumnsToContentStrategy>(() => ({
    type: 'fitCellContents', skipHeader: true,
    get columnLimits() {
      return Object.entries(preferences.getValue()).map(([colId, width]) => {
        const pixels = width * current.current.scale;
        return { colId, minWidth: pixels, maxWidth: pixels };
      });
    },
  }), [preferences]);
  const attach = useCallback((api: GridApi) => {
    cleanup.current?.();
    const controller = bindGridColumns(api, {
      preferences, scale: () => current.current.scale, layoutKey: () => current.current.layoutKey,
      activeDragId: () => current.current.dragging, dragFinished: () => setDragging(null),
      onReset: () => setLayoutRevision(n => n + 1),
    });
    binding.current = controller;
    const node = root.current;
    const fitted = node && current.current.content ? bindContentColumnWidths<T>(api, node,
      () => ({ ...current.current, layoutKey: current.current.layoutKey + ':' + preferences.getSnapshot() }),
      id => Object.hasOwn(preferences.getValue(), id)) : null;
    contentBinding.current = fitted;
    const capture = (event: PointerEvent) => {
      if (event.button !== 0 || !(event.target instanceof Element)) return;
      const id = event.target.closest('.ag-header-cell-resize')?.closest('.ag-header-cell')?.getAttribute('col-id');
      if (!id) return;
      controller.beginDrag(id);
      flushSync(() => setDragging(id));
    };
    node?.addEventListener('pointerdown', capture, true);
    let width = node?.clientWidth ?? 0;
    const resize = node && !fitted ? new ResizeObserver(() => {
      const next = node.clientWidth;
      if (!next || next === width) return;
      width = next;
      setLayoutRevision(n => n + 1);
    }) : null;
    if (node) resize?.observe(node);
    cleanup.current = () => {
      node?.removeEventListener('pointerdown', capture, true);
      resize?.disconnect();
      fitted?.dispose();
      controller.dispose();
    };
    api.addEventListener('gridPreDestroyed', cleanup.current);
  }, [root, preferences]);
  useEffect(() => () => cleanup.current?.(), []);
  useLayoutEffect(() => { contentBinding.current?.schedule(); },
    [active, scale, layoutRevision, revision, content?.rows, content?.totals, content?.fullRows, content?.readableTextWidth]);
  const fit = useCallback((includeFlex = false) => {
    binding.current?.fit(includeFlex);
    return contentBinding.current?.fit() ?? true;
  }, []);
  const widths = { custom: Object.keys(savedWidths).length > 0, error: preferences.getError(), reset: preferences.reset };
  return { definitions, attach, strategy, fit, widths, settings, key: preferences.key };
}
