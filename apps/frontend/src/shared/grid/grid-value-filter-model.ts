import Decimal from 'decimal.js';

export type ValueFilterKind = 'text' | 'date' | 'number';
export type FilterValue = string | number | null | undefined;
export interface ValueFilterModel { readonly values: readonly string[] }
export interface ValueCandidate { key: string; label: string; count: number }
export interface ValueFilterNode { key: string; label: string; count: number; values: string[]; search: string; children?: ValueFilterNode[] }

const calendarDates = new Map<string, boolean>();
function isCalendarDate(text: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const cached = calendarDates.get(text);
  if (cached !== undefined) return cached;
  const parsed = new Date(text);
  const valid = !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === text;
  if (calendarDates.size >= 4096) calendarDates.clear();
  calendarDates.set(text, valid);
  return valid;
}

export function normalizeDateFilterValue(value: string): string {
  const timestamp = /^(\d{4}-\d{2}-\d{2})[ T](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?$/i.exec(value);
  const date = timestamp?.[1];
  // constraint: i8 filters use the source calendar day, including offset timestamps.
  return date && isCalendarDate(date) ? date : value;
}

function finiteDecimal(text: string): Decimal | null {
  try {
    const number = new Decimal(text);
    return number.isFinite() ? number : null;
  } catch {
    return null;
  }
}
export function valueFilterKey(value: FilterValue, kind: ValueFilterKind): string {
  if (value === null || value === undefined || value === '') return 'blank:';
  const text = String(value);
  if (kind === 'number') {
    if (/^-?\d+(?:\.\d+)?$/.test(text)) {
      const unsigned = text.replace(/^-?0*(?=\d)/, '');
      const canonical = unsigned.includes('.') ? unsigned.replace(/0+$/, '').replace(/\.$/, '') : unsigned;
      return text.startsWith('-') && canonical !== '0' ? `n:-${canonical}` : `n:${canonical}`;
    }
    const number = finiteDecimal(text);
    if (number) return `n:${number.isZero() ? '0' : number.toFixed()}`;
  }
  if (kind === 'date' && isCalendarDate(text)) return `d:${text}`;
  return `t:${text}`;
}
const selectedValues = new WeakMap<readonly string[], Set<string>>();

export function valueFilterPasses(model: ValueFilterModel | null | undefined, value: FilterValue, kind: ValueFilterKind): boolean {
  if (!model?.values.length) return true;
  let selected = selectedValues.get(model.values);
  if (!selected) {
    selected = new Set(model.values);
    selectedValues.set(model.values, selected);
  }
  return selected.has(valueFilterKey(value, kind));
}
const naturalOrder = new Intl.Collator('zh', { numeric: true });
function compareText(left: string, right: string): number {
  if (!left || !right) return Number(!left) - Number(!right);
  return naturalOrder.compare(left, right);
}
export function compareFilterValues(a: FilterValue, b: FilterValue, kind: ValueFilterKind): number {
  const left = String(a ?? ''), right = String(b ?? '');
  if (kind === 'number' && left && right) {
    const x = finiteDecimal(left), y = finiteDecimal(right);
    if (x && y) return x.comparedTo(y);
  }
  return compareText(left, right);
}
export function valueFilterCandidates(values: readonly FilterValue[], kind: ValueFilterKind, format?: (value: FilterValue) => string, selected: readonly string[] = []): ValueCandidate[] {
  const candidates = new Map<string, ValueCandidate>();
  for (const value of values) {
    const key = valueFilterKey(value, kind), existing = candidates.get(key);
    if (existing) existing.count++;
    else candidates.set(key, { key, count: 1, label: key === 'blank:' ? '（空白）' : format ? format(value) : key.startsWith('n:') ? key.slice(2) : String(value) });
  }
  for (const key of selected) {
    if (candidates.has(key)) continue;
    const raw = key.slice(key.indexOf(':') + 1);
    candidates.set(key, { key, count: 0, label: key === 'blank:' ? '（空白）' : format ? format(raw) : raw });
  }
  const ordered = [...candidates.values()].map(candidate => {
    const text = candidate.key.slice(candidate.key.indexOf(':') + 1);
    return { candidate, text, number: candidate.key.startsWith('n:') ? new Decimal(text) : null };
  });
  ordered.sort((a, b) => a.number && b.number ? a.number.comparedTo(b.number) : compareText(a.text, b.text));
  return ordered.map(item => item.candidate);
}
export function valueFilterTree(candidates: readonly ValueCandidate[], kind: ValueFilterKind): ValueFilterNode[] {
  const roots: ValueFilterNode[] = [], years = new Map<string, ValueFilterNode>(), months = new Map<string, ValueFilterNode>();
  for (const item of candidates) {
    const date = kind === 'date' && item.key.startsWith('d:') ? item.key.slice(2) : null;
    const leaf: ValueFilterNode = { ...item, values: [item.key], search: item.label.toLocaleLowerCase() };
    if (!date) { roots.push(leaf); continue; }
    const year = date.slice(0, 4), month = date.slice(0, 7);
    if (!years.has(year)) { const node = { key: `year:${year}`, label: `${year}年`, count: 0, values: [], search: year, children: [] }; years.set(year, node); roots.push(node); }
    if (!months.has(month)) { const node = { key: `month:${month}`, label: `${Number(date.slice(5, 7))}月`, count: 0, values: [], search: month, children: [] }; months.set(month, node); years.get(year)!.children!.push(node); }
    const yearNode = years.get(year)!, monthNode = months.get(month)!;
    for (const node of [yearNode, monthNode]) { node.values.push(item.key); node.count += item.count; }
    monthNode.children!.push({ ...leaf, label: `${Number(date.slice(8))}日`, search: `${date} ${item.label}`.toLocaleLowerCase() });
  }
  if (kind === 'date') {
    const other = roots.filter(node => !node.children);
    return [...years.values()].reverse().concat(other);
  }
  return roots;
}

export type CandidateSort = { by: 'name' | 'count'; direction: 'asc' | 'desc' };
export function sortFilterNodes(nodes: readonly ValueFilterNode[], sort: CandidateSort) {
  const blank = nodes.find(node => node.key === 'blank:');
  const items = nodes.filter(node => node !== blank);
  // Name order is already canonical (Decimal order, or newest year first).
  if (sort.by === 'count') {
    const sign = sort.direction === 'asc' ? 1 : -1;
    items.sort((a, b) => sign * (a.count - b.count));
  } else if (sort.direction === 'desc') items.reverse();
  if (blank) items.unshift(blank);
  return items;
}

export function searchValueFilterTree(nodes: readonly ValueFilterNode[], search: string): ValueFilterNode[] {
  const terms = search.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return [...nodes];
  function match(node: ValueFilterNode): ValueFilterNode[] {
    if (terms.some(term => node.search.includes(term) || node.label.toLocaleLowerCase().includes(term))) return [node];
    const children = node.children?.flatMap(match);
    return children?.length ? [{ ...node, children, values: visibleFilterValues(children) }] : [];
  }
  return nodes.flatMap(match);
}

export function visibleFilterValues(nodes: readonly ValueFilterNode[]): string[] {
  return nodes.flatMap(node => node.values);
}

export function visibleFilterCount(nodes: readonly ValueFilterNode[]): number {
  let total = 0;
  function visit(node: ValueFilterNode) {
    if (node.children) node.children.forEach(visit);
    else total += node.count;
  }
  nodes.forEach(visit);
  return total;
}

export function scopeDraft(selected: ReadonlySet<string>, available: readonly string[]): Set<string> {
  const next = new Set<string>();
  for (const key of available) if (selected.has(key)) next.add(key);
  return next;
}

export function openDraft(model: ValueFilterModel | null, available: readonly string[]) {
  if (!model?.values.length) return new Set(available);
  return scopeDraft(new Set(model.values), available);
}

export function commitDraft(selected: ReadonlySet<string>, available: readonly string[]): ValueFilterModel | null {
  const valid = available.filter(key => selected.has(key));
  return valid.length === available.length ? null : { values: valid };
}

export function changeDraft(selected: ReadonlySet<string>, keys: readonly string[], action: boolean | 'invert') {
  const next = new Set(selected);
  for (const key of keys) {
    if (action === 'invert' ? !selected.has(key) : action) next.add(key);
    else next.delete(key);
  }
  return next;
}

export function selectByFrequency(nodes: readonly ValueFilterNode[], frequency: 'unique' | 'duplicate'): Set<string> {
  const keys = new Set<string>();
  function visit(node: ValueFilterNode) {
    if (node.children) node.children.forEach(visit);
    else if (frequency === 'unique' ? node.count === 1 : node.count > 1) keys.add(node.key);
  }
  nodes.forEach(visit);
  return keys;
}

export function checkState(keys: readonly string[], selected: ReadonlySet<string>) {
  if (!keys.some(key => selected.has(key))) return 'unchecked';
  return keys.every(key => selected.has(key)) ? 'checked' : 'indeterminate';
}

export interface FilterRow {
  key: string;
  node: ValueFilterNode;
  depth: number;
  hasChildren: boolean;
  expanded: boolean;
  checkState: ReturnType<typeof checkState>;
}

export function flattenFilterTree(nodes: readonly ValueFilterNode[], selected: ReadonlySet<string>, expandedKeys: ReadonlySet<string>, searching = false) {
  const rows: FilterRow[] = [];
  function visit(node: ValueFilterNode, depth: number) {
    const hasChildren = Boolean(node.children?.length);
    const expanded = hasChildren && (searching !== expandedKeys.has(node.key));
    rows.push({ key: node.key, node, depth, hasChildren, expanded, checkState: checkState(node.values, selected) });
    if (expanded) node.children?.forEach(child => visit(child, depth + 1));
  }
  nodes.forEach(node => visit(node, 0));
  return rows;
}
