import Decimal from 'decimal.js';
import type { Choice, Pending, RentGroup, RentalLine } from './equipment-api';

export type PendingMeta = {
  from_project: string | null; to_project: string | null; transfer_date: string | null;
  suggested_side: 'from_project' | 'to_project' | null; purchase_date: string | null; scrap_date: string | null; queue: unknown[];
};
export type PendingGroup = { key: string; kind: Exclude<Pending, 'none'>; name: string; spec: string | null; lines: RentalLine[]; suggestedChoice: Choice | null; hasQueue: boolean; summary: string };

export function parsePendingMeta(line: Pick<RentalLine, 'pending_meta_json'>): PendingMeta {
  let value: Record<string, unknown> = {};
  try { const parsed = line.pending_meta_json ? JSON.parse(line.pending_meta_json) : {}; if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) value = parsed as Record<string, unknown>; } catch { value = {}; }
  const text = (key: string) => typeof value[key] === 'string' ? value[key] as string : null;
  const suggested = value.suggested_side === 'from_project' || value.suggested_side === 'to_project' ? value.suggested_side : null;
  return { from_project: text('from_project'), to_project: text('to_project'), transfer_date: text('transfer_date'), suggested_side: suggested, purchase_date: text('purchase_date'), scrap_date: text('scrap_date'), queue: Array.isArray(value.queue) ? value.queue : [] };
}
export function suggestedPendingChoice(line: Pick<RentalLine, 'pending_action_type' | 'pending_meta_json'>): Choice | null {
  if (line.pending_action_type !== 'transfer_attribution') return null;
  const side = parsePendingMeta(line).suggested_side;
  return side;
}
export function groupPendingRentalLines(lines: RentalLine[]): PendingGroup[] {
  const groups = new Map<string, PendingGroup>();
  for (const line of lines) {
    if (line.pending_action_type === 'none') continue;
    const meta = parsePendingMeta(line);
    const kind = line.pending_action_type;
    const parts = kind === 'transfer_attribution' ? [kind, line.name, line.spec ?? '', meta.from_project ?? '', meta.to_project ?? '', meta.transfer_date ?? '', meta.suggested_side ?? '']
      : kind === 'new_purchase_start' ? [kind, line.name, line.spec ?? '', meta.purchase_date ?? ''] : [kind, line.name, line.spec ?? '', meta.scrap_date ?? ''];
    const key = parts.join('|');
    let group = groups.get(key);
    if (!group) {
      const summary = kind === 'transfer_attribution' ? `${meta.from_project ?? '未知项目'} → ${meta.to_project ?? '未知项目'} · ${meta.transfer_date ?? '日期未明'}`
        : kind === 'new_purchase_start' ? `购入 ${meta.purchase_date ?? '日期未明'}` : `报废 ${meta.scrap_date ?? '日期未明'}`;
      group = { key, kind, name: line.name, spec: line.spec, lines: [], suggestedChoice: suggestedPendingChoice(line), hasQueue: false, summary };
      groups.set(key, group);
    }
    group.lines.push(line); group.hasQueue ||= meta.queue.length > 0;
  }
  return [...groups.values()];
}
export function suggestedPendingBatch(lines: RentalLine[]) {
  return lines.flatMap(line => { const choice = suggestedPendingChoice(line); return choice ? [{ line_id: line.id, choice }] : []; });
}

export type RentalEditableField = 'quantity' | 'custom_unit_price' | 'distribution_note';
export type RentalInlineField = 'distribution_note';
export type RentalEditField = RentalInlineField | 'billing';
export type RentalEditingRow = { projectKey: string; lineId: number; field: RentalEditField };
export type RentalCellState = {
  projectKey: string;
  lineId: number;
  field: RentalInlineField;
  draft: string;
} & (
  | { status: 'editing' | 'saving' }
  | { status: 'error'; error: string }
);
export type RentalCellStates = Record<string, RentalCellState>;
export const rentalBuckets = ['待处理', '本月计租', '零额与未计租'] as const;
export type RentalBucket = typeof rentalBuckets[number];
export type RentalQueueMode = 'triage' | 'order';

export function rentalEquipmentIds(line: Pick<RentalLine, 'equipment_ids' | 'equipment_id'>) {
  return line.equipment_ids.length ? line.equipment_ids : line.equipment_id === null ? [] : [line.equipment_id];
}

export function canEditRentalQuantity(line: Pick<RentalLine, 'category_label' | 'equipment_ids' | 'equipment_id'>) {
  return line.category_label === '周转材料' || rentalEquipmentIds(line).length === 0;
}

export function findEquipmentRentalLine(groups: readonly RentGroup[], equipmentId: number) {
  for (const group of groups) {
    const line = group.lines.find(item => rentalEquipmentIds(item).includes(equipmentId));
    if (line) return { group, line };
  }
  return null;
}

export function rentalGroupKey(group: Pick<RentGroup, 'project_id' | 'project_name'>) {
  return group.project_id === null ? 'name:' + group.project_name : 'id:' + group.project_id;
}

export function rentalCellKey(lineId: number, field: RentalInlineField) {
  return `${lineId}:${field}`;
}

export function cellErrorMessage(cell: RentalCellState | undefined) {
  return cell?.status === 'error' ? cell.error : undefined;
}

export function rentalProject(group: RentGroup, cellStates: RentalCellStates) {
  const pendingIds = new Set(group.lines.filter(line => line.pending_action_type !== 'none').map(line => line.id));
  const counts = { editing: 0, saving: 0, error: 0 };
  for (const line of group.lines) {
    const cell = cellStates[rentalCellKey(line.id, 'distribution_note')];
    if (cell) counts[cell.status]++;
  }
  const { editing: draftCount, saving: savingCount, error: saveErrorCount } = counts;
  const pendingCount = pendingIds.size;
  const zeroOrUnbilled = group.subtotal === null || Number(group.subtotal) === 0;
  const bucket: RentalBucket = pendingCount || saveErrorCount || draftCount || savingCount ? '待处理'
    : group.lines.length && !zeroOrUnbilled ? '本月计租' : '零额与未计租';
  return {
    key: rentalGroupKey(group), group, pendingIds, pendingCount, saveErrorCount, savingCount, draftCount,
    unlinked: group.project_id === null, zeroOrUnbilled, bucket,
  };
}

export type RentalProject = ReturnType<typeof rentalProject>;

export function rentalQueue(projects: RentalProject[], query: string, pendingOnly: boolean) {
  const needle = query.trim().toLowerCase();
  return projects.filter(project => (!pendingOnly || project.bucket === '待处理')
    && project.group.project_name.toLowerCase().includes(needle));
}

export function activeRentalProject(projects: RentalProject[], currentKey: string | null, pendingOnly: boolean, editingProjectKey?: string) {
  const selected = projects.find(project => project.key === currentKey);
  const eligible = rentalQueue(projects, '', pendingOnly);
  return selected && (editingProjectKey === currentKey || eligible.includes(selected)) ? selected
    : eligible.find(project => project.bucket === '待处理')
      ?? eligible.find(project => project.bucket === '本月计租')
      ?? eligible[0];
}

export function visibleRentalLines(
  lines: RentalLine[], pendingOnly: boolean, editingLineId: number | undefined, cellStates: RentalCellStates,
) {
  if (!pendingOnly) return lines;
  const activeIds = new Set(Object.values(cellStates).map(cell => cell.lineId));
  return lines.filter(line => line.pending_action_type !== 'none' || line.id === editingLineId || activeIds.has(line.id));
}

export function reconcileEditingRow(editing: RentalEditingRow | null, projects: RentGroup[]) {
  if (!editing) return null;
  const group = projects.find(item => rentalGroupKey(item) === editing.projectKey);
  return group?.lines.some(line => line.id === editing.lineId) ? editing : null;
}

export function reorderRentalProjects(groups: RentGroup[], sourceKey: string, targetKey: string, after: boolean) {
  const moved = groups.find(group => rentalGroupKey(group) === sourceKey);
  const next = groups.filter(group => rentalGroupKey(group) !== sourceKey);
  const index = next.findIndex(group => rentalGroupKey(group) === targetKey);
  if (!moved || index === -1) return null;
  next.splice(index + Number(after), 0, moved);
  return next.every((group, position) => group === groups[position]) ? null : next;
}

export function validateRentalDraft(field: RentalEditableField, value: string) {
  if (field === 'quantity' && !(Number(value) > 0 && /^\d+(\.\d{1,4})?$/.test(value))) {
    return '请输入有效数量（最多四位小数）';
  }
  if (field === 'custom_unit_price' && value !== '' && !/^\d+(\.\d{1,2})?$/.test(value)) {
    return '请输入有效单价（最多两位小数）';
  }
  return null;
}

export function validateDiscountRate(value: string) {
  if (value === '' || (/^(?:1(?:\.0{1,4})?|0?\.\d{1,4})$/.test(value) && Number(value) > 0 && Number(value) <= 1)) {
    return null;
  }
  return '请输入 0 到 1 之间的比例（如 0.8 表示 8 折）';
}

export function projectAdjustmentSummary(lines: readonly RentalLine[]) {
  let normalCount = 0;
  let skippedCount = 0;
  const rate = lines[0]?.monthly_discount_rate ?? null;
  let activeDiscount = rate;
  for (const line of lines) {
    if (line.billing_status === 'normal') normalCount++;
    if (line.billing_status === 'skip_month' && line.pending_action_type !== 'new_purchase_start') skippedCount++;
    if (line.monthly_discount_rate !== rate) activeDiscount = 'mixed';
  }
  return { normalCount, skippedCount, activeDiscount };
}

const RentalDecimal = Decimal.clone({ precision: 40, rounding: Decimal.ROUND_HALF_UP });

export function standardRentalPrice(originalValue: RentalLine['original_value']) {
  return originalValue === null ? null : new RentalDecimal(originalValue).times('0.05').toFixed(2);
}

export function previewDiscountedSubtotal(lines: readonly RentalLine[], rate: string | null) {
  const candidate = rate === null ? null : new RentalDecimal(rate);
  const normalized = candidate?.eq(1) ? null : candidate;
  let subtotal: Decimal | null = null;
  for (const line of lines) {
    const unchanged = normalized === null ? line.monthly_discount_rate === null
      : line.monthly_discount_rate !== null && normalized.eq(line.monthly_discount_rate);
    let amount: Decimal;
    if (unchanged) {
      if (line.amount === null) continue;
      amount = new RentalDecimal(line.amount);
    } else {
      if (line.billing_status !== 'normal') continue;
      const base = line.custom_unit_price ?? standardRentalPrice(line.original_value);
      if (base === null) continue;
      const price = new RentalDecimal(base).times(normalized ?? 1).toDecimalPlaces(2);
      amount = price.times(line.quantity).toDecimalPlaces(2);
    }
    subtotal = subtotal === null ? amount : subtotal.plus(amount);
  }
  return subtotal?.toFixed(2) ?? null;
}

export function reconcileCellStates(cellStates: RentalCellStates, projects: RentGroup[]) {
  if (!Object.keys(cellStates).length) return cellStates;
  const lineProjects = new Map(projects.flatMap(group => group.lines.map(line => [line.id, rentalGroupKey(group)] as const)));
  let next = cellStates;
  for (const [key, cell] of Object.entries(cellStates)) {
    const projectKey = lineProjects.get(cell.lineId);
    if (projectKey === cell.projectKey) continue;
    if (next === cellStates) next = { ...cellStates };
    if (projectKey === undefined) delete next[key];
    else next[key] = { ...cell, projectKey };
  }
  return next;
}
