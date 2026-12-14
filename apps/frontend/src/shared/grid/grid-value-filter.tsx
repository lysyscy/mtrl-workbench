import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Tree from 'antd/es/tree';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useGridFilterDisplay } from 'ag-grid-react';
import type { CustomFilterDisplayProps } from 'ag-grid-react';
import type { ColDef, DoesFilterPassParams } from 'ag-grid-community';
import { checkedValueFilterNodes, compareFilterValues, searchValueFilterTree, toggleValueFilter, valueFilterCandidates, valueFilterKey, valueFilterPasses, valueFilterTree, visibleFilterValues } from './grid-value-filter-model';
import type { FilterValue, ValueFilterKind, ValueFilterModel, ValueFilterNode } from './grid-value-filter-model';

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

function ValueFilter<T>({ model, onModelChange, api, column, valueFilter: options }: FilterProps<T>) {
  const [search, setSearch] = useState(''), [revision, setRevision] = useState(0);
  const [expanded, setExpanded] = useState<string[] | null>(null);
  const close = useRef<(() => void) | undefined>(undefined);
  const invalidate = useCallback(() => setRevision(n => n + 1), []);
  const [direction, setDirection] = useState(column.getSort?.());
  useGridFilterDisplay({
    afterGuiAttached: params => { close.current = params?.hidePopup; setSearch(''); setDirection(column.getSort?.()); invalidate(); },
    onNewRowsLoaded: invalidate, onAnyFilterChanged: invalidate,
  });
  useEffect(() => {
    const syncSort = () => setDirection(column.getSort?.());
    api.addEventListener('sortChanged', syncSort);
    api.addEventListener('cellValueChanged', invalidate);
    return () => {
      api.removeEventListener('sortChanged', syncSort);
      api.removeEventListener('cellValueChanged', invalidate);
    };
  }, [api, column, invalidate]);
  const nodes = useMemo(() => gridValueFilterNodes(api, options, column, model), [api, options, column, model, revision]);
  const term = search.trim().toLocaleLowerCase();
  const selected = useMemo(() => new Set(model?.values), [model]);
  const visible = useMemo(() => {
    if (term) return searchValueFilterTree(nodes, term);
    if (options.kind === 'date' || !selected.size) return nodes;
    return [...nodes.filter(node => selected.has(node.key)), ...nodes.filter(node => !selected.has(node.key))];
  }, [nodes, term, options.kind, selected]);
  const values = useMemo(() => visibleFilterValues(visible), [visible]);
  const total = nodes.reduce((sum, node) => sum + node.values.length, 0);
  const checked = useMemo(() => checkedValueFilterNodes(nodes, model), [nodes, model]);
  const expandedKeys = useMemo(() => {
    if (!term && expanded !== null) return expanded;
    const keys: string[] = [];
    const visit = (node: ValueFilterNode) => { if (node.children?.length) { keys.push(node.key); node.children.forEach(visit); } };
    visible.forEach(visit);
    return keys;
  }, [visible, term, expanded]);
  function sort(next: 'asc' | 'desc') {
    api.applyColumnState({ state: [{ colId: column.getColId(), sort: direction === next ? null : next }], defaultState: { sort: null } });
  }
  return <div className="grid-value-filter ag-custom-component-popup" role="group" aria-label={`${column.getColDef().headerName ?? column.getColId()}筛选`}>
    <div className="grid-value-filter-sort">
      {(['asc', 'desc'] as const).map(order => <Button key={order} aria-pressed={direction === order}
        type={direction === order ? 'primary' : 'default'} onClick={() => sort(order)}>
        {options.kind === 'number' ? '数值' : ''}{order === 'asc' ? '升序' : '降序'}
      </Button>)}
    </div>
    <Input aria-label="搜索筛选候选" placeholder="搜索候选" value={search} allowClear onChange={e => setSearch(e.target.value)} />
    <div className="grid-value-filter-selected">{selected.size ? `已选 ${selected.size} / 共 ${total} 项` : `未筛选（共 ${total} 项）`}</div>
    {visible.length ? <Tree<ValueFilterNode> className="grid-value-filter-tree" checkable checkStrictly selectable={false} blockNode
      checkedKeys={checked} treeData={visible} height={280} expandedKeys={expandedKeys} onExpand={keys => setExpanded(keys.map(String))} onCheck={(_keys, event) => onModelChange(toggleValueFilter(model, event.node.values, event.checked))}
      titleRender={node => <span className="grid-value-filter-candidate"><span className="grid-value-filter-label">{node.label}</span><span className="grid-value-filter-count">{node.count}</span>
        <Button type="text" size="small" className="grid-value-filter-only" aria-label={`仅筛选此项：${node.label}`} onPointerDown={e => e.stopPropagation()} onClick={e => { e.stopPropagation(); onModelChange({ values: [...node.values] }); close.current?.(); }}>仅此项</Button></span>} /> : <p className="state">没有符合搜索的候选。</p>}
    <div className="grid-value-filter-actions">
      <Button size="small" disabled={values.every(key => selected.has(key))} onClick={() => onModelChange(toggleValueFilter(model, values, true))}>全选当前</Button>
      <Button size="small" disabled={!values.length} onClick={() => onModelChange(toggleValueFilter(model, values, 'invert'))}>反选</Button>
      <Button size="small" disabled={!selected.size} onClick={() => { onModelChange(null); close.current?.(); }}>清除筛选</Button>
    </div>
  </div>;
}

export function valueFilterColumn<T>(column: ColDef<T>, options: ValueFilterOptions<T>): ColDef<T> {
  return { ...column, cellDataType: false, sortable: column.sortable ?? true, suppressHeaderFilterButton: false,
    comparator: column.comparator ?? ((_a, _b, a, b) => compareFilterValues(a.data ? options.value(a.data) : null, b.data ? options.value(b.data) : null, options.kind)),
    filter: { component: ValueFilter, doesFilterPass: ({ data, model }: DoesFilterPassParams<T, unknown, ValueFilterModel>) => passes(options, model, data) },
    filterParams: { ...column.filterParams, valueFilter: options, buttons: [] } };
}
