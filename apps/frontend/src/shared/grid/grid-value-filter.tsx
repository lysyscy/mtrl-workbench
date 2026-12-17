import { Virtuoso } from 'react-virtuoso';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useGridFilterDisplay } from 'ag-grid-react';
import type { CustomFilterDisplayProps } from 'ag-grid-react';
import type { ColDef, DoesFilterPassParams } from 'ag-grid-community';
import { changeDraft, checkState, commitDraft, flattenFilterTree, openDraft, scopeDraft, selectByFrequency, sortFilterNodes, compareFilterValues, searchValueFilterTree, valueFilterCandidates, valueFilterKey, valueFilterPasses, valueFilterTree, visibleFilterCount, visibleFilterValues } from './grid-value-filter-model';
import type { CandidateSort, FilterRow, FilterValue, ValueFilterKind, ValueFilterModel, ValueFilterNode } from './grid-value-filter-model';

export interface ValueFilterOptions<T> {
  kind: ValueFilterKind;
  value: (row: T) => FilterValue;
  format?: (value: FilterValue) => string;
  includeCandidate?: (row: T) => boolean;
  keepVisible?: (row: T) => boolean;
}
type FilterProps<T> = CustomFilterDisplayProps<T, unknown, ValueFilterModel> & { valueFilter: ValueFilterOptions<T> };

function passes<T>(options: ValueFilterOptions<T>, model: ValueFilterModel, row: T) {
  return options.keepVisible?.(row) || valueFilterPasses(model, options.value(row), options.kind);
}

export function gridValueFilterNodes<T>(api: FilterProps<T>['api'], options: ValueFilterOptions<T>,
  column?: FilterProps<T>['column'], model?: ValueFilterModel | null) {
  const predicates: ((row: T) => boolean)[] = [];
  if (column) {
    for (const [id, filter] of Object.entries(api.getFilterModel?.() ?? {})) {
      if (id === column.getColId() || !Array.isArray(filter?.values) || !filter.values.length) continue;
      const other: ValueFilterOptions<T> | undefined = api.getColumn?.(id)?.getColDef().filterParams?.valueFilter;
      if (other) predicates.push(row => passes(other, filter, row));
    }
  }
  const counts = new Map<FilterValue, number>();
  let total = 0;
  api.forEachLeafNode(node => {
    if (!node.data || !(options.includeCandidate?.(node.data) ?? true)) return;
    for (const predicate of predicates) if (!predicate(node.data)) return;
    const value = options.value(node.data);
    counts.set(value, (counts.get(value) ?? 0) + 1);
    total++;
  });
  const candidates = valueFilterCandidates([...counts.keys()], options.kind, options.format, model?.values);
  if (counts.size !== total) {
    const repeats = new Map<string, number>();
    for (const [value, count] of counts) if (count > 1) {
      const key = valueFilterKey(value, options.kind);
      repeats.set(key, (repeats.get(key) ?? 0) + count - 1);
    }
    for (const candidate of candidates) candidate.count += repeats.get(candidate.key) ?? 0;
  }
  return valueFilterTree(candidates, options.kind);
}

function Check({ state, toggle }: { state: FilterRow['checkState']; toggle: () => void }) {
  return <input type="checkbox" checked={state === 'checked'} onChange={toggle}
    ref={input => { if (input) input.indeterminate = state === 'indeterminate'; }} />;
}

function ValueFilter<T>({ model, onModelChange, api, column, valueFilter: options }: FilterProps<T>) {
  const [revision, setRevision] = useState(0);
  const [session, setSession] = useState(0);
  const attached = useRef(false);
  const close = useRef<(() => void) | undefined>(undefined);
  const invalidate = useCallback(() => setRevision(n => n + 1), []);
  const [direction, setDirection] = useState(column.getSort());
  useGridFilterDisplay({
    afterGuiAttached: params => {
      close.current = params?.hidePopup;
      setDirection(column.getSort());
      if (attached.current) setSession(n => n + 1);
      else attached.current = true;
      invalidate();
    },
    onNewRowsLoaded: invalidate, onAnyFilterChanged: invalidate,
  });
  useEffect(() => {
    const syncSort = () => setDirection(column.getSort());
    api.addEventListener('sortChanged', syncSort);
    api.addEventListener('cellValueChanged', invalidate);
    return () => {
      api.removeEventListener('sortChanged', syncSort);
      api.removeEventListener('cellValueChanged', invalidate);
    };
  }, [api, column, invalidate]);
  const nodes = useMemo(() => gridValueFilterNodes(api, options, column, model), [api, options, column, model, revision]);
  function sort(next: 'asc' | 'desc') {
    api.applyColumnState({ state: [{ colId: column.getColId(), sort: direction === next ? null : next }], defaultState: { sort: null } });
  }
  function apply(next: ValueFilterModel | null) {
    onModelChange(next);
    close.current?.();
  }
  return <div className="grid-value-filter ag-custom-component-popup" role="group" aria-label={`${column.getColDef().headerName ?? column.getColId()}筛选`}>
    <div className="gvf-sort">
      {(['asc', 'desc'] as const).map(order => <button type="button" key={order} aria-pressed={direction === order}
        onClick={() => sort(order)}>{order === 'asc' ? '升序' : '降序'}</button>)}
    </div>
    <div className="gvf-mode"><strong>按内容</strong>
      <button type="button" disabled={!model?.values.length} onClick={() => apply(null)}>清除筛选</button>
    </div>
    <DraftPanel key={session} nodes={nodes} model={model} date={options.kind === 'date'} apply={apply} cancel={() => close.current?.()} />
  </div>;
}

interface DraftProps {
  nodes: ValueFilterNode[];
  model: ValueFilterModel | null;
  date: boolean;
  apply: (next: ValueFilterModel | null) => void;
  cancel: () => void;
}

function DraftPanel({ nodes, model, date, apply, cancel }: DraftProps) {
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<CandidateSort>({ by: 'name', direction: 'asc' });
  const [draft, setDraft] = useState<Set<string> | null>(null);
  const [matches, setMatches] = useState<Set<string> | null>(null);
  const [expansionOverrides, setExpansionOverrides] = useState(new Set<string>());
  const term = search.trim();
  const available = useMemo(() => visibleFilterValues(nodes), [nodes]);
  const visible = useMemo(() => sortFilterNodes(searchValueFilterTree(nodes, term), sort), [nodes, term, sort]);
  const keys = useMemo(() => visibleFilterValues(visible), [visible]);
  const selected = useMemo(() => term
    ? matches ? scopeDraft(matches, keys) : openDraft(null, keys)
    : draft ? scopeDraft(draft, available) : openDraft(model, available),
  [term, matches, keys, draft, available, model]);
  const update = term ? setMatches : setDraft;
  const rows = flattenFilterTree(visible, selected, expansionOverrides, Boolean(term));
  const virtual = available.length > 120;
  const total = useMemo(() => visibleFilterCount(nodes), [nodes]);
  const allCount = useMemo(() => term ? visibleFilterCount(visible) : total, [term, visible, total]);
  const all = checkState(keys, selected);
  function confirm() {
    if (selected.size) apply(commitDraft(selected, available));
  }
  function renderRow(_: number, row: FilterRow) {
    const { node, depth, hasChildren, expanded } = row;
    const blank = node.key === 'blank:';
    return <div className="gvf-row" key={node.key} style={{ paddingInlineStart: date ? `calc(${depth * 16 + 8}px * var(--fscale, 1))` : undefined }}>
      {date && (hasChildren ? <button type="button" className="gvf-arrow" aria-label={node.label} aria-expanded={expanded}
        onClick={() => setExpansionOverrides(changeDraft(expansionOverrides, [node.key], 'invert'))}>{expanded ? '▾' : '▸'}</button> : <span className="gvf-arrow" />)}
      <label>
        <Check state={row.checkState} toggle={() => update(changeDraft(selected, node.values, row.checkState !== 'checked'))} />
        <span className="gvf-label" title={node.label}>{node.label}</span>
        <span className="gvf-count">({node.count}<span>，{total ? Number((100 * node.count / total).toFixed(1)) : 0}%</span>)</span>
      </label>
      <div className="gvf-quick">
        {blank && <button type="button" disabled={available.length === 1}
          onClick={() => apply({ values: available.filter(key => key !== 'blank:') })}>筛选非空白</button>}
        <button type="button" aria-label={`仅筛选此项：${node.label}`}
          onClick={() => apply({ values: node.values })}>{blank ? '筛选空白' : '仅筛选此项'}</button>
      </div>
    </div>;
  }
  return <>
    <div className="gvf-card">
      <div className="gvf-search">
        <input type="search" aria-label="搜索筛选候选" placeholder={date ? '搜索所有' : '搜包含任一关键字，空格分隔'}
          value={search} onChange={event => {
            const next = event.target.value;
            setSearch(next);
            if (next.trim() !== term) {
              setMatches(null);
              setExpansionOverrides(new Set());
            }
          }} onKeyDown={event => {
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
              event.preventDefault();
              confirm();
            }
          }} />
        {(['name', 'count'] as const).map(by => {
          const active = sort.by === by;
          const direction = active ? sort.direction : by === 'name' ? 'asc' : 'desc';
          return <button type="button" key={by} aria-pressed={active}
            onClick={() => setSort({ by, direction: active ? direction === 'asc' ? 'desc' : 'asc' : direction })}>
            {by === 'name' ? '名称' : '计数'}{direction === 'asc' ? '↑' : '↓'}
          </button>;
        })}
      </div>
      <div className="gvf-batch">
        <label><Check state={all} toggle={() => update(changeDraft(selected, keys, all !== 'checked'))} />全选 <span className="gvf-count">({allCount})</span></label>
        <button type="button" onClick={() => update(changeDraft(selected, keys, 'invert'))}>反选</button>
        <button type="button" onClick={() => update(selectByFrequency(visible, 'duplicate'))}>重复项</button>
        <button type="button" onClick={() => update(selectByFrequency(visible, 'unique'))}>唯一项</button>
      </div>
      <div className={virtual ? "gvf-list gvf-virtual" : "gvf-list"} key={term}>
        {virtual ? <Virtuoso className="gvf-scroller" style={{ height: '100%' }} data={rows} computeItemKey={(_, row) => row.key} itemContent={renderRow} />
          : rows.length ? rows.map((row, index) => renderRow(index, row)) : <div className="gvf-empty">没有符合条件的候选</div>}
      </div>
    </div>
    <div className="gvf-footer">
      <button type="button" className="primary" disabled={!selected.size} onClick={confirm}>确定</button>
      <button type="button" onClick={cancel}>取消</button>
    </div>
  </>;
}

export function valueFilterColumn<T>(column: ColDef<T>, options: ValueFilterOptions<T>): ColDef<T> {
  return { ...column, cellDataType: false, sortable: column.sortable ?? true, suppressHeaderFilterButton: false,
    comparator: column.comparator ?? ((_a, _b, a, b) => compareFilterValues(a.data ? options.value(a.data) : null, b.data ? options.value(b.data) : null, options.kind)),
    filter: { component: ValueFilter, doesFilterPass: ({ data, model }: DoesFilterPassParams<T, unknown, ValueFilterModel>) => passes(options, model, data) },
    filterParams: { ...column.filterParams, valueFilter: options, buttons: [] } };
}
