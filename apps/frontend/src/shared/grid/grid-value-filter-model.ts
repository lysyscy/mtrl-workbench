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
    if (number) return `n:${number.toFixed()}`;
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
export function toggleValueFilter(model: ValueFilterModel | null, values: readonly string[], checked: boolean | 'invert'): ValueFilterModel | null {
  const selected = new Set(model?.values ?? []);
  for (const value of values) { if (checked === 'invert' ? !selected.has(value) : checked) selected.add(value); else selected.delete(value); }
  return selected.size ? { values: [...selected] } : null;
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
  return roots;
}
export function searchValueFilterTree(nodes: readonly ValueFilterNode[], search: string): ValueFilterNode[] {
  const term = search.trim().toLocaleLowerCase();
  if (!term) return [...nodes];
  return nodes.flatMap(node => {
    if (node.search.includes(term) || node.label.toLocaleLowerCase().includes(term)) return [node];
    const children = node.children ? searchValueFilterTree(node.children, term) : [];
    return children.length ? [{ ...node, children }] : [];
  });
}
export function visibleFilterValues(nodes: readonly ValueFilterNode[]): string[] {
  return nodes.flatMap(node => node.children ? visibleFilterValues(node.children) : node.values);
}

export function checkedValueFilterNodes(nodes: readonly ValueFilterNode[], model: ValueFilterModel | null) {
  const selected = new Set(model?.values ?? []), checked: string[] = [], halfChecked: string[] = [];
  const visit = (node: ValueFilterNode) => {
    const count = node.values.filter(key => selected.has(key)).length;
    if (count === node.values.length && count > 0) checked.push(node.key);
    else if (count > 0) halfChecked.push(node.key);
    node.children?.forEach(visit);
  };
  nodes.forEach(visit);
  return { checked, halfChecked };
}
