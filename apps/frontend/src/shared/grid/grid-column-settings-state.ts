import type { ColDef, ColGroupDef } from 'ag-grid-community';

export type ColumnPinState = 'left' | 'right' | null;

export interface ColumnSettingEntry {
  colId: string;
  hide: boolean;
  pinned: ColumnPinState;
}

export interface SavedColumnSettings {
  version: 1;
  columns: ColumnSettingEntry[];
}

export interface ColumnMeta {
  colId: string;
  label: string;
  defaultHide: boolean;
  defaultPinned: ColumnPinState;
  locked: boolean;
  originalFlex: number | null;
}

type StorageLike = Pick<globalThis.Storage, 'getItem' | 'setItem' | 'removeItem'>;

interface Channel {
  entries: ColumnSettingEntry[] | null;
  error: string;
  revision: number;
  readers: Set<() => void>;
}

const channels = new Map<string, Channel>();

export function gridColumnSettingsKey(owner: string, table: string): string {
  return `mtrl:grid-columns:v1:${JSON.stringify([owner, table])}`;
}

export function getColumnId<T>(column: ColDef<T>): string {
  if (column.colId !== undefined && column.colId !== '') return column.colId;
  if (column.field !== undefined) return String(column.field);
  return '';
}

export function normalizePin(pinned: ColDef['pinned']): ColumnPinState {
  if (pinned === 'left' || pinned === true) return 'left';
  if (pinned === 'right') return 'right';
  return null;
}

export function hasGroupedHeaders<T>(columns: readonly (ColDef<T> | ColGroupDef<T>)[]): boolean {
  return columns.some(column => 'children' in column && Array.isArray(column.children));
}

export function isProtectedColumn<T>(column: ColDef<T>): boolean {
  const colId = getColumnId(column);
  if (!colId) return true;
  if (colId === 'ag-Grid-SelectionColumn') return true;
  if (column.lockPosition || column.lockVisible) return true;
  if ('checkboxSelection' in column && Boolean(column.checkboxSelection)) return true;
  return false;
}

export function extractColumnMeta<T>(columns: readonly (ColDef<T> | ColGroupDef<T>)[]): ColumnMeta[] {
  if (hasGroupedHeaders(columns)) return [];
  const metas: ColumnMeta[] = [];
  for (const item of columns) {
    if ('children' in item) continue;
    const colId = getColumnId(item);
    if (!colId) continue;
    const rawFlex = typeof item.flex === 'number' && item.flex > 0
      ? item.flex
      : typeof item.initialFlex === 'number' && item.initialFlex > 0
        ? item.initialFlex
        : null;
    metas.push({
      colId,
      label: item.headerName?.trim() || colId,
      defaultHide: Boolean(item.hide),
      defaultPinned: normalizePin(item.pinned),
      locked: isProtectedColumn(item),
      originalFlex: rawFlex,
    });
  }
  return metas;
}

function isValidPin(value: unknown): value is ColumnPinState {
  return value === 'left' || value === 'right' || value === null;
}

export function parseGridColumnSettings(raw: string | null): { entries: ColumnSettingEntry[] | null; invalid: boolean } {
  if (!raw) return { entries: null, invalid: false };
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { entries: null, invalid: true };
    const record = parsed as Record<string, unknown>;
    if (record.version !== 1 || !Array.isArray(record.columns)) return { entries: null, invalid: true };
    const seen = new Set<string>();
    const entries: ColumnSettingEntry[] = [];
    for (const item of record.columns) {
      if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
      const entry = item as Record<string, unknown>;
      if (typeof entry.colId !== 'string' || !entry.colId || seen.has(entry.colId)) continue;
      if (typeof entry.hide !== 'boolean') continue;
      const pinned: ColumnPinState = isValidPin(entry.pinned) ? entry.pinned : null;
      seen.add(entry.colId);
      entries.push({ colId: entry.colId, hide: entry.hide, pinned });
    }
    return { entries, invalid: false };
  } catch {
    return { entries: null, invalid: true };
  }
}

export function readGridColumnSettings(storage: StorageLike, key: string): { entries: ColumnSettingEntry[] | null; invalid: boolean } {
  try {
    return parseGridColumnSettings(storage.getItem(key));
  } catch {
    return { entries: null, invalid: true };
  }
}

export function canonicalizeEntries(entries: readonly ColumnSettingEntry[]): ColumnSettingEntry[] {
  const left: ColumnSettingEntry[] = [];
  const center: ColumnSettingEntry[] = [];
  const right: ColumnSettingEntry[] = [];
  for (const entry of entries) {
    if (entry.pinned === 'left') left.push(entry);
    else if (entry.pinned === 'right') right.push(entry);
    else center.push(entry);
  }
  return [...left, ...center, ...right];
}

export function defaultConfigurableEntries(metas: readonly ColumnMeta[]): ColumnSettingEntry[] {
  const configurable = metas.filter(meta => !meta.locked);
  return canonicalizeEntries(configurable.map(meta => ({
    colId: meta.colId,
    hide: meta.defaultHide,
    pinned: meta.defaultPinned,
  })));
}

export function reconcileColumnSettings(
  metas: readonly ColumnMeta[],
  saved: readonly ColumnSettingEntry[] | null,
): ColumnSettingEntry[] {
  const configurable = metas.filter(meta => !meta.locked);
  if (!configurable.length) return [];
  if (!saved) return defaultConfigurableEntries(metas);

  const metaById = new Map(configurable.map(meta => [meta.colId, meta]));
  const seen = new Set<string>();
  const reconciled: ColumnSettingEntry[] = [];

  for (const entry of saved) {
    if (!metaById.has(entry.colId) || seen.has(entry.colId)) continue;
    seen.add(entry.colId);
    reconciled.push({ colId: entry.colId, hide: entry.hide, pinned: entry.pinned });
  }

  // Insert newly added schema columns at their definition position relative to preceding known columns.
  for (let i = 0; i < configurable.length; i++) {
    const meta = configurable[i]!;
    if (seen.has(meta.colId)) continue;
    seen.add(meta.colId);
    const fresh: ColumnSettingEntry = {
      colId: meta.colId,
      hide: meta.defaultHide,
      pinned: meta.defaultPinned,
    };
    let insertAt = 0;
    for (let j = i - 1; j >= 0; j--) {
      const prevId = configurable[j]!.colId;
      const existingIndex = reconciled.findIndex(item => item.colId === prevId);
      if (existingIndex !== -1) {
        insertAt = existingIndex + 1;
        break;
      }
    }
    reconciled.splice(insertAt, 0, fresh);
  }

  const ordered = canonicalizeEntries(reconciled);

  // Guard: never allow all configurable columns to be hidden.
  if (ordered.every(entry => entry.hide)) {
    const fallback = ordered.find(entry => !metaById.get(entry.colId)?.defaultHide) ?? ordered[0]!;
    fallback.hide = false;
  }

  return ordered;
}

export function isColumnSettingsCustomized(
  metas: readonly ColumnMeta[],
  reconciled: readonly ColumnSettingEntry[],
): boolean {
  const defaults = defaultConfigurableEntries(metas);
  if (defaults.length !== reconciled.length) return true;
  for (let i = 0; i < defaults.length; i++) {
    const d = defaults[i]!;
    const r = reconciled[i]!;
    if (d.colId !== r.colId || d.hide !== r.hide || d.pinned !== r.pinned) return true;
  }
  return false;
}

export function visibleConfigurableCount(entries: readonly ColumnSettingEntry[]): number {
  let count = 0;
  for (const entry of entries) {
    if (!entry.hide) count++;
  }
  return count;
}

export function toggleColumnVisibility(
  entries: readonly ColumnSettingEntry[],
  colId: string,
): ColumnSettingEntry[] {
  const target = entries.find(entry => entry.colId === colId);
  if (!target) return [...entries];
  if (!target.hide && visibleConfigurableCount(entries) <= 1) {
    return [...entries];
  }
  return entries.map(entry => entry.colId === colId ? { ...entry, hide: !entry.hide } : entry);
}

export function setColumnPin(
  entries: readonly ColumnSettingEntry[],
  colId: string,
  targetPin: ColumnPinState,
): ColumnSettingEntry[] {
  const current = entries.find(entry => entry.colId === colId);
  if (!current || current.pinned === targetPin) return [...entries];
  const updated: ColumnSettingEntry = { ...current, pinned: targetPin };
  const without = entries.filter(entry => entry.colId !== colId);

  const left = without.filter(entry => entry.pinned === 'left');
  const center = without.filter(entry => entry.pinned === null);
  const right = without.filter(entry => entry.pinned === 'right');

  if (targetPin === 'left') {
    left.push(updated);
  } else if (targetPin === 'right') {
    right.unshift(updated);
  } else if (current.pinned === 'left') {
    center.unshift(updated);
  } else {
    center.push(updated);
  }

  return [...left, ...center, ...right];
}

export function reorderColumnWithinGroup(
  entries: readonly ColumnSettingEntry[],
  pinGroup: ColumnPinState,
  fromColId: string,
  toColId: string,
  position?: 'before' | 'after',
): ColumnSettingEntry[] {
  if (fromColId === toColId) return [...entries];
  const from = entries.find(entry => entry.colId === fromColId);
  const to = entries.find(entry => entry.colId === toColId);
  if (!from || !to || from.pinned !== pinGroup || to.pinned !== pinGroup) {
    return [...entries];
  }
  const group = entries.filter(entry => entry.pinned === pinGroup);
  const fromIdx = group.findIndex(entry => entry.colId === fromColId);
  const toIdx = group.findIndex(entry => entry.colId === toColId);
  if (fromIdx === -1 || toIdx === -1) return [...entries];

  const reordered = [...group];
  const [moved] = reordered.splice(fromIdx, 1);
  if (position) {
    const targetIdx = reordered.findIndex(entry => entry.colId === toColId);
    reordered.splice(position === 'after' ? targetIdx + 1 : targetIdx, 0, moved!);
  } else {
    reordered.splice(toIdx, 0, moved!);
  }

  const left = pinGroup === 'left' ? reordered : entries.filter(entry => entry.pinned === 'left');
  const center = pinGroup === null ? reordered : entries.filter(entry => entry.pinned === null);
  const right = pinGroup === 'right' ? reordered : entries.filter(entry => entry.pinned === 'right');
  return [...left, ...center, ...right];
}

function stripPinnedFlex<T>(
  column: ColDef<T>,
  scale: number,
  savedWidths: Readonly<Record<string, number>>,
  actualWidths?: ReadonlyMap<string, number>,
): ColDef<T> {
  const { flex, initialFlex, ...rest } = column;
  const hasPositiveFlex = (typeof flex === 'number' && flex > 0) || (typeof initialFlex === 'number' && initialFlex > 0);
  if (!column.pinned) return column;
  if (!hasPositiveFlex) {
    if (flex !== undefined || initialFlex !== undefined) {
      return { ...rest, suppressAutoSize: column.suppressAutoSize ?? true };
    }
    return column;
  }
  const colId = getColumnId(column);
  const saved = savedWidths[colId];
  const concreteWidth = saved !== undefined
    ? saved * scale
    : actualWidths?.get(colId)
      ?? column.width
      ?? column.initialWidth
      ?? column.minWidth
      ?? Math.round(120 * scale);
  return {
    ...rest,
    width: concreteWidth,
    initialWidth: concreteWidth,
    flex: null,
    suppressAutoSize: column.suppressAutoSize ?? true,
  };
}

function stripGroupedPinnedFlex<T>(
  columns: readonly (ColDef<T> | ColGroupDef<T>)[],
  scale: number,
  savedWidths: Readonly<Record<string, number>>,
): (ColDef<T> | ColGroupDef<T>)[] {
  return columns.map(column => {
    if ('children' in column) {
      return { ...column, children: stripGroupedPinnedFlex(column.children, scale, savedWidths) };
    }
    return stripPinnedFlex(column, scale, savedWidths);
  });
}

export function applyColumnSettingsToDefs<T>(
  columns: readonly (ColDef<T> | ColGroupDef<T>)[],
  reconciled: readonly ColumnSettingEntry[] | null,
  options: {
    scale: number;
    savedWidths: Readonly<Record<string, number>>;
    actualWidths?: ReadonlyMap<string, number>;
  },
): (ColDef<T> | ColGroupDef<T>)[] {
  if (hasGroupedHeaders(columns) || !reconciled) {
    return stripGroupedPinnedFlex(columns, options.scale, options.savedWidths);
  }

  const leaves = columns as readonly ColDef<T>[];
  const lockedLeft: ColDef<T>[] = [];
  const lockedCenter: ColDef<T>[] = [];
  const lockedRight: ColDef<T>[] = [];
  const configurableById = new Map<string, ColDef<T>>();

  for (const col of leaves) {
    if (isProtectedColumn(col)) {
      const pin = normalizePin(col.pinned);
      const prepared = stripPinnedFlex(col, options.scale, options.savedWidths, options.actualWidths);
      if (pin === 'left') lockedLeft.push(prepared);
      else if (pin === 'right') lockedRight.push(prepared);
      else lockedCenter.push(prepared);
    } else {
      configurableById.set(getColumnId(col), col);
    }
  }

  const left: ColDef<T>[] = [];
  const center: ColDef<T>[] = [];
  const right: ColDef<T>[] = [];

  for (const entry of reconciled) {
    const source = configurableById.get(entry.colId);
    if (!source) continue;
    const withState: ColDef<T> = {
      ...source,
      hide: entry.hide,
      pinned: entry.pinned,
    };
    const prepared = stripPinnedFlex(withState, options.scale, options.savedWidths, options.actualWidths);
    if (entry.pinned === 'left') left.push(prepared);
    else if (entry.pinned === 'right') right.push(prepared);
    else center.push(prepared);
  }

  return [...lockedLeft, ...left, ...lockedCenter, ...center, ...right, ...lockedRight];
}

function channelFor(owner: string, table: string, storage: () => StorageLike): { key: string; channel: Channel } {
  const key = gridColumnSettingsKey(owner, table);
  let channel = channels.get(key);
  if (!channel) {
    channel = { entries: null, error: '', revision: 0, readers: new Set() };
    const result = readGridColumnSettings(storage(), key);
    channel.entries = result.entries;
    if (result.invalid) {
      channel.error = '浏览器未能读取列设置，已恢复默认列配置。';
    }
    channels.set(key, channel);
  }
  return { key, channel };
}

function releaseChannel(key: string, channel: Channel) {
  if (!channel.readers.size) channels.delete(key);
}

export function gridColumnSettingsStore(owner: string, table: string, storage: () => StorageLike) {
  const { key, channel } = channelFor(owner, table, storage);

  const notify = () => {
    channel.revision++;
    for (const listener of channel.readers) listener();
  };

  return {
    key,
    getSnapshot: () => channel.revision,
    getEntries: () => channel.entries,
    getError: () => channel.error,
    subscribe: (listener: () => void) => {
      channel.readers.add(listener);
      return () => {
        channel.readers.delete(listener);
        releaseChannel(key, channel);
      };
    },
    save: (entries: readonly ColumnSettingEntry[] | null) => {
      channel.entries = entries ? [...entries] : null;
      try {
        if (entries) {
          const payload: SavedColumnSettings = { version: 1, columns: [...entries] };
          storage().setItem(key, JSON.stringify(payload));
        } else {
          storage().removeItem(key);
        }
        channel.error = '';
      } catch {
        channel.error = entries
          ? '列设置仅本次有效，浏览器未能保存。'
          : '已重置列设置，但浏览器未能清除旧设置。';
      }
      notify();
    },
    reset: () => {
      channel.entries = null;
      try {
        storage().removeItem(key);
        channel.error = '';
      } catch {
        channel.error = '已重置列设置，但浏览器未能清除旧设置。';
      }
      notify();
    },
    reloadFromStorage: () => {
      const result = readGridColumnSettings(storage(), key);
      channel.entries = result.entries;
      channel.error = result.invalid ? '浏览器未能读取列设置，已恢复默认列配置。' : '';
      notify();
    },
  };
}
