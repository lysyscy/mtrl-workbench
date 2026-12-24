import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { DragEvent, RefObject } from 'react';
import type { ColDef, ColGroupDef, GridApi } from 'ag-grid-community';
import Button from 'antd/es/button';
import Popover from 'antd/es/popover';
import { GridWidthOwner } from './grid-width-owner';
import {
  applyColumnSettingsToDefs,
  extractColumnMeta,
  gridColumnSettingsStore,
  hasGroupedHeaders,
  isColumnSettingsCustomized,
  reconcileColumnSettings,
  reorderColumnWithinGroup,
  setColumnPin,
  toggleColumnVisibility,
  visibleConfigurableCount,
} from './grid-column-settings-state';
import type { ColumnMeta, ColumnPinState, ColumnSettingEntry } from './grid-column-settings-state';

export interface GridColumnSettingsController<T = unknown> {
  enabled: boolean;
  hasGroups: boolean;
  metas: readonly ColumnMeta[];
  entries: readonly ColumnSettingEntry[];
  customized: boolean;
  error: string;
  attach: (api: GridApi<T>) => void;
  applyColumns: (
    columns: readonly (ColDef<T> | ColGroupDef<T>)[],
    scale: number,
    savedWidths: Readonly<Record<string, number>>,
  ) => (ColDef<T> | ColGroupDef<T>)[];
  toggleVisible: (colId: string) => void;
  setPin: (colId: string, pin: ColumnPinState) => void;
  reorder: (pinGroup: ColumnPinState, fromColId: string, toColId: string, position?: 'before' | 'after') => void;
  reset: () => void;
}

export function useGridColumnSettings<T = unknown>(
  table: string,
  rawColumns: readonly (ColDef<T> | ColGroupDef<T>)[],
  { enabled = true, savedWidths }: { enabled?: boolean; savedWidths: Readonly<Record<string, number>> },
): GridColumnSettingsController<T> {
  const owner = useContext(GridWidthOwner);
  const store = useMemo(() => gridColumnSettingsStore(owner, table, () => window.localStorage), [owner, table]);
  const savedEntries = useSyncExternalStore(store.subscribe, store.getEntries);
  const apiRef = useRef<GridApi<T> | null>(null);
  const actualWidthsRef = useRef<Map<string, number>>(new Map());
  const pendingFlexRestoreRef = useRef<string[]>([]);
  const savedWidthsRef = useRef(savedWidths);
  savedWidthsRef.current = savedWidths;

  const hasGroups = useMemo(() => hasGroupedHeaders(rawColumns), [rawColumns]);
  const active = enabled && !hasGroups;
  const metas = useMemo(() => (active ? extractColumnMeta(rawColumns) : []), [active, rawColumns]);
  const metaById = useMemo(() => new Map(metas.map(meta => [meta.colId, meta])), [metas]);

  const entries = useMemo(
    () => (active ? reconcileColumnSettings(metas, savedEntries) : []),
    [active, metas, savedEntries],
  );
  const customized = useMemo(
    () => (active ? isColumnSettingsCustomized(metas, entries) : false),
    [active, metas, entries],
  );

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === store.key) store.reloadFromStorage();
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, [store]);

  const entriesSignature = useMemo(
    () => entries.map(entry => `${entry.colId}:${entry.hide ? 1 : 0}:${entry.pinned ?? ''}`).join('|'),
    [entries],
  );
  const appliedSignatureRef = useRef<string>('');

  useLayoutEffect(() => {
    const api = apiRef.current;
    const toRestore = new Set(pendingFlexRestoreRef.current);
    pendingFlexRestoreRef.current = [];
    if (!active || !api || api.isDestroyed()) return;
    if (appliedSignatureRef.current === entriesSignature && toRestore.size === 0) return;
    appliedSignatureRef.current = entriesSignature;

    const lockedLeft = metas.filter(meta => meta.locked && meta.defaultPinned === 'left').map(meta => ({ colId: meta.colId }));
    const lockedCenter = metas.filter(meta => meta.locked && meta.defaultPinned === null).map(meta => ({ colId: meta.colId }));
    const lockedRight = metas.filter(meta => meta.locked && meta.defaultPinned === 'right').map(meta => ({ colId: meta.colId }));

    const buildEntry = (entry: ColumnSettingEntry) => {
      const base: { colId: string; hide: boolean; pinned: ColumnPinState; flex?: number | null } = {
        colId: entry.colId,
        hide: entry.hide,
        pinned: entry.pinned,
      };
      if (toRestore.has(entry.colId) && !Object.hasOwn(savedWidthsRef.current, entry.colId)) {
        const meta = metaById.get(entry.colId);
        if (meta?.originalFlex) base.flex = meta.originalFlex;
      }
      return base;
    };

    const left = entries.filter(entry => entry.pinned === 'left').map(buildEntry);
    const center = entries.filter(entry => entry.pinned === null).map(buildEntry);
    const right = entries.filter(entry => entry.pinned === 'right').map(buildEntry);
    const state = [...lockedLeft, ...left, ...lockedCenter, ...center, ...right, ...lockedRight];

    if (state.length) {
      queueMicrotask(() => {
        if (!api.isDestroyed()) api.applyColumnState({ state, applyOrder: true });
      });
    }
  }, [active, entries, entriesSignature, metas, metaById]);

  const attach = useCallback((api: GridApi<T>) => {
    apiRef.current = api;
    api.addEventListener('gridPreDestroyed', () => {
      if (apiRef.current === api) apiRef.current = null;
    });
  }, []);

  const commit = useCallback((next: ColumnSettingEntry[]) => {
    if (!isColumnSettingsCustomized(metas, next)) {
      store.reset();
    } else {
      store.save(next);
    }
  }, [metas, store]);

  const toggleVisible = useCallback((colId: string) => {
    if (!active) return;
    const next = toggleColumnVisibility(entries, colId);
    commit(next);
  }, [active, commit, entries]);

  const setPin = useCallback((colId: string, pin: ColumnPinState) => {
    if (!active) return;
    const current = entries.find(item => item.colId === colId);
    if (!current || current.pinned === pin) return;
    const api = apiRef.current;
    if (pin !== null && api && !api.isDestroyed()) {
      const col = api.getColumn(colId);
      const width = col?.getActualWidth();
      if (width && width > 0) actualWidthsRef.current.set(colId, width);
    } else if (pin === null) {
      actualWidthsRef.current.delete(colId);
      pendingFlexRestoreRef.current.push(colId);
    }
    const next = setColumnPin(entries, colId, pin);
    commit(next);
  }, [active, commit, entries]);

  const reorder = useCallback((pinGroup: ColumnPinState, fromColId: string, toColId: string, position?: 'before' | 'after') => {
    if (!active) return;
    const next = reorderColumnWithinGroup(entries, pinGroup, fromColId, toColId, position);
    commit(next);
  }, [active, commit, entries]);

  const reset = useCallback(() => {
    if (!active) return;
    for (const entry of entries) {
      if (entry.pinned !== null) {
        const meta = metaById.get(entry.colId);
        if (meta && meta.defaultPinned === null && meta.originalFlex) {
          pendingFlexRestoreRef.current.push(entry.colId);
        }
      }
    }
    actualWidthsRef.current.clear();
    store.reset();
  }, [active, entries, metaById, store]);

  const applyColumns = useCallback(
    (
      columns: readonly (ColDef<T> | ColGroupDef<T>)[],
      scale: number,
      currentSavedWidths: Readonly<Record<string, number>>,
    ) => applyColumnSettingsToDefs(columns, active ? entries : null, {
      scale,
      savedWidths: currentSavedWidths,
      actualWidths: actualWidthsRef.current,
    }),
    [active, entries],
  );

  return {
    enabled: active,
    hasGroups,
    metas,
    entries,
    customized,
    error: store.getError(),
    attach,
    applyColumns,
    toggleVisible,
    setPin,
    reorder,
    reset,
  };
}

interface WidthsSummary {
  custom: boolean;
  error: string;
  reset: () => void;
}

const PIN_SECTIONS: readonly { pin: ColumnPinState; title: string }[] = [
  { pin: 'left', title: '固定在左侧' },
  { pin: null, title: '不固定' },
  { pin: 'right', title: '固定在右侧' },
];

function MoreVerticalIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className="gcs-icon">
      <circle cx="8" cy="3.2" r="1.35" fill="currentColor" stroke="none" />
      <circle cx="8" cy="8" r="1.35" fill="currentColor" stroke="none" />
      <circle cx="8" cy="12.8" r="1.35" fill="currentColor" stroke="none" />
    </svg>
  );
}

function GripIcon() {
  return (
    <svg viewBox="0 0 12 16" aria-hidden="true" className="gcs-grip-icon">
      <circle cx="3.8" cy="3.5" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="8.2" cy="3.5" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="3.8" cy="8" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="8.2" cy="8" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="3.8" cy="12.5" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="8.2" cy="12.5" r="1.1" fill="currentColor" stroke="none" />
    </svg>
  );
}

function PinLeftIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className="gcs-action-icon">
      <path d="M3 2.5v11M13 8H6.5M9.5 5L6.5 8l3 3" />
    </svg>
  );
}

function PinRightIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className="gcs-action-icon">
      <path d="M13 2.5v11M3 8h6.5M6.5 5l3 3-3 3" />
    </svg>
  );
}

function UnpinIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" className="gcs-action-icon">
      <path d="M3 8h10M8 3v10" />
    </svg>
  );
}

function ResetWidthIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className="gcs-reset-icon">
      <path d="M3 10a9 9 0 1 1 2.6 8.4M3 4v6h6" />
    </svg>
  );
}

function ColumnSettingsPanel<T>({
  settings,
  widths,
}: {
  settings: GridColumnSettingsController<T>;
  widths: WidthsSummary;
}) {
  const [search, setSearch] = useState('');
  const [dragging, setDragging] = useState<{ colId: string; pin: ColumnPinState } | null>(null);
  const [dropTarget, setDropTarget] = useState<{ colId: string; position: 'before' | 'after' } | null>(null);

  const labelById = useMemo(
    () => new Map(settings.metas.map(meta => [meta.colId, meta.label])),
    [settings.metas],
  );
  const showSearch = settings.entries.length > 12;
  const query = search.trim().toLowerCase();
  const visibleCount = useMemo(() => visibleConfigurableCount(settings.entries), [settings.entries]);
  const widthResetDisabled = !widths.custom && !widths.error;

  if (!settings.enabled) {
    return (
      <div className="grid-col-settings-panel grid-col-settings-panel--widths-only" data-page-chrome>
        <Button
          type="text"
          size="small"
          className="gcs-width-reset-btn"
          disabled={widthResetDisabled}
          title={widths.error || '恢复自动列宽（保留排序、筛选和勾选）'}
          onClick={() => widths.reset()}
        >
          <ResetWidthIcon />
          <span>恢复自动列宽</span>
        </Button>
        {widths.error && <p className="gcs-error" role="status">{widths.error}</p>}
      </div>
    );
  }

  const filteredByPin = (pin: ColumnPinState) =>
    settings.entries.filter(entry => {
      if (entry.pinned !== pin) return false;
      if (!query) return true;
      const label = (labelById.get(entry.colId) ?? entry.colId).toLowerCase();
      return label.includes(query);
    });

  const handleDragStart = (event: DragEvent<HTMLDivElement>, entry: ColumnSettingEntry) => {
    if (query) {
      event.preventDefault();
      return;
    }
    setDragging({ colId: entry.colId, pin: entry.pinned });
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', entry.colId);
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>, entry: ColumnSettingEntry) => {
    if (!dragging || dragging.pin !== entry.pinned || dragging.colId === entry.colId) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    const rect = event.currentTarget.getBoundingClientRect();
    const position: 'before' | 'after' = event.clientY < rect.top + rect.height / 2 ? 'before' : 'after';
    setDropTarget(prev => (prev?.colId === entry.colId && prev.position === position ? prev : { colId: entry.colId, position }));
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>, entry: ColumnSettingEntry) => {
    event.preventDefault();
    if (!dragging || dragging.pin !== entry.pinned || dragging.colId === entry.colId) {
      setDragging(null);
      setDropTarget(null);
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    const position: 'before' | 'after' = event.clientY < rect.top + rect.height / 2 ? 'before' : 'after';
    settings.reorder(entry.pinned, dragging.colId, entry.colId, position);
    setDragging(null);
    setDropTarget(null);
  };

  const handleDragEnd = () => {
    setDragging(null);
    setDropTarget(null);
  };

  const totalMatched = PIN_SECTIONS.reduce((sum, section) => sum + filteredByPin(section.pin).length, 0);

  return (
    <div className="grid-col-settings-panel" data-page-chrome>
      <div className="gcs-header">
        <span className="gcs-title">列设置</span>
        <button
          type="button"
          className="gcs-reset-link"
          disabled={!settings.customized}
          onClick={() => settings.reset()}
        >
          重置
        </button>
      </div>

      {showSearch && (
        <div className="gcs-search">
          <input
            type="search"
            value={search}
            onChange={event => setSearch(event.target.value)}
            placeholder="搜索列..."
            aria-label="搜索列"
          />
        </div>
      )}

      <div className="gcs-list">
        {totalMatched === 0 ? (
          <div className="gcs-empty">未找到匹配列</div>
        ) : (
          PIN_SECTIONS.map(section => {
            const items = filteredByPin(section.pin);
            if (!items.length) return null;
            return (
              <div key={section.pin ?? 'center'} className="gcs-group">
                <div className="gcs-group-title">{section.title}</div>
                {items.map(entry => {
                  const label = labelById.get(entry.colId) ?? entry.colId;
                  const isLastVisible = !entry.hide && visibleCount <= 1;
                  const isDragging = dragging?.colId === entry.colId;
                  const indicator = dropTarget?.colId === entry.colId ? dropTarget.position : undefined;
                  return (
                    <div
                      key={entry.colId}
                      className="gcs-row"
                      draggable={!query}
                      data-dragging={isDragging || undefined}
                      data-drop={indicator}
                      onDragStart={event => handleDragStart(event, entry)}
                      onDragOver={event => handleDragOver(event, entry)}
                      onDrop={event => handleDrop(event, entry)}
                      onDragEnd={handleDragEnd}
                    >
                      <span
                        className="gcs-grip"
                        aria-hidden="true"
                        data-disabled={Boolean(query) || undefined}
                        title={query ? '清空搜索后可拖拽排序' : '拖拽调整同组列序'}
                      >
                        <GripIcon />
                      </span>
                      <label className="gcs-check-label" title={isLastVisible ? '至少保留一列' : label}>
                        <input
                          type="checkbox"
                          checked={!entry.hide}
                          disabled={isLastVisible}
                          onChange={() => settings.toggleVisible(entry.colId)}
                        />
                        <span className="gcs-col-name">{label}</span>
                      </label>
                      <span className="gcs-pin-actions">
                        {entry.pinned !== 'left' && (
                          <button
                            type="button"
                            className="gcs-pin-btn"
                            aria-label={`将${label}固定到左侧`}
                            title="固定到左侧"
                            onClick={() => settings.setPin(entry.colId, 'left')}
                          >
                            <PinLeftIcon />
                          </button>
                        )}
                        {entry.pinned !== null && (
                          <button
                            type="button"
                            className="gcs-pin-btn"
                            aria-label={`取消固定${label}`}
                            title="取消固定"
                            onClick={() => settings.setPin(entry.colId, null)}
                          >
                            <UnpinIcon />
                          </button>
                        )}
                        {entry.pinned !== 'right' && (
                          <button
                            type="button"
                            className="gcs-pin-btn"
                            aria-label={`将${label}固定到右侧`}
                            title="固定到右侧"
                            onClick={() => settings.setPin(entry.colId, 'right')}
                          >
                            <PinRightIcon />
                          </button>
                        )}
                      </span>
                    </div>
                  );
                })}
              </div>
            );
          })
        )}
      </div>

      <div className="gcs-footer">
        <Button
          type="text"
          size="small"
          className="gcs-width-reset-btn"
          disabled={widthResetDisabled}
          title={widths.error || '恢复自动列宽（不改变列显隐、列序与固定）'}
          onClick={() => widths.reset()}
        >
          <ResetWidthIcon />
          <span>恢复自动列宽</span>
        </Button>
      </div>
      {(widths.error || settings.error) && (
        <p className="gcs-error" role="status">{widths.error || settings.error}</p>
      )}
    </div>
  );
}

export function GridColumnSettingsTrigger<T>({
  rootRef,
  settings,
  widths,
}: {
  rootRef: RefObject<HTMLElement | null>;
  settings: GridColumnSettingsController<T>;
  widths: WidthsSummary;
}) {
  const [open, setOpen] = useState(false);
  const [headerBox, setHeaderBox] = useState<{ top: number; height: number } | null>(null);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    let headerEl: HTMLElement | null = null;
    const sync = () => {
      const nextHeader = root.querySelector<HTMLElement>('.ag-header');
      if (!nextHeader) return;
      headerEl = nextHeader;
      const rootRect = root.getBoundingClientRect();
      const headerRect = nextHeader.getBoundingClientRect();
      if (headerRect.height <= 0) return;
      const top = Math.max(0, Math.round(headerRect.top - rootRect.top));
      const height = Math.round(headerRect.height);
      setHeaderBox(prev => (prev && prev.top === top && prev.height === height ? prev : { top, height }));
    };

    sync();
    const resizeObserver = new ResizeObserver(sync);
    resizeObserver.observe(root);
    const mutationObserver = new MutationObserver(() => {
      const nextHeader = root.querySelector<HTMLElement>('.ag-header');
      if (nextHeader && nextHeader !== headerEl) {
        headerEl = nextHeader;
        resizeObserver.observe(nextHeader);
      }
      sync();
    });
    mutationObserver.observe(root, { childList: true, subtree: true });
    if (headerEl) resizeObserver.observe(headerEl);

    return () => {
      resizeObserver.disconnect();
      mutationObserver.disconnect();
    };
  }, [rootRef]);

  const title = settings.enabled ? '列设置' : '列宽设置';

  return (
    <div
      className="grid-col-settings-anchor"
      data-page-chrome
      style={headerBox ? { top: `${headerBox.top}px`, height: `${headerBox.height}px` } : undefined}
    >
      <Popover
        open={open}
        onOpenChange={setOpen}
        trigger="click"
        placement="bottomRight"
        arrow={false}
        destroyOnHidden
        classNames={{ root: 'grid-col-settings-popover' }}
        content={<ColumnSettingsPanel settings={settings} widths={widths} />}
      >
        <button
          type="button"
          className="grid-col-settings-trigger"
          aria-label={title}
          title={title}
          aria-expanded={open}
          data-customized={settings.customized || undefined}
          onPointerDown={event => event.stopPropagation()}
        >
          <MoreVerticalIcon />
          {settings.customized && <span className="gcs-dot" aria-hidden="true" />}
        </button>
      </Popover>
    </div>
  );
}
