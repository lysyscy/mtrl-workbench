import { useEffect, useMemo, useState } from 'react';
import type { DragEvent, RefObject } from 'react';
import Button from 'antd/es/button';
import Popover from 'antd/es/popover';
import { visibleConfigurableCount } from './grid-column-settings-state';
import type { ColumnPinState, ColumnSettingEntry } from './grid-column-settings-state';
import type { useGridColumns } from './grid-columns';

type GridColumnSettingsController = ReturnType<typeof useGridColumns>['settings'];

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

function ColumnSettingsPanel({
  settings,
  widths,
}: {
  settings: GridColumnSettingsController;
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

export function GridColumnSettingsTrigger({
  rootRef,
  settings,
  widths,
}: {
  rootRef: RefObject<HTMLElement | null>;
  settings: GridColumnSettingsController;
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
