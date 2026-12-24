import Decimal from 'decimal.js';
import type { EquipmentItem, EquipmentPatch, SyncStatus } from './equipment-api';

export type ProjectValue = { id: number | null; custom: string | null };

export type DistributionScope = { kind: 'all' } | { kind: 'triage' } | { kind: 'project'; name: string };
export const issue = (status: SyncStatus) => ['pending', 'conflict', 'failed'].includes(status);
export const isTriageItem = (item: EquipmentItem) => issue(item.i8_sync_status) || item.current_project === '待核';

export function buildProjectGroups(items: readonly EquipmentItem[]) {
  const groups = new Map<string, { name: string; total: number; issueCount: number; linked: boolean }>();
  for (const item of items) {
    const name = item.current_project;
    const group = groups.get(name) ?? { name, total: 0, issueCount: 0, linked: false };
    group.total++;
    if (isTriageItem(item)) group.issueCount++;
    group.linked ||= item.current_project_id !== null;
    groups.set(name, group);
  }
  return [...groups.values()].sort((a, b) =>
    Number(b.issueCount > 0) - Number(a.issueCount > 0) || b.total - a.total || a.name.localeCompare(b.name, 'zh-CN'));
}

export function filterDistributionItems(items: EquipmentItem[], scope: DistributionScope, search: string) {
  const keyword = search.trim().toLowerCase();
  if (!keyword && scope.kind === 'all') return items;
  return items.filter(item => {
    if (scope.kind === 'triage' && !isTriageItem(item)) return false;
    if (scope.kind === 'project' && scope.name !== item.current_project) return false;
    return !keyword || [item.code, item.name, item.spec, item.current_project, item.purchase_project, item.remark]
      .some(value => value?.toLowerCase().includes(keyword));
  });
}

export function resolveJumpScope(matches: readonly EquipmentItem[]): DistributionScope {
  const name = matches[0]?.current_project;
  return name !== undefined && matches.every(item => item.current_project === name)
    ? { kind: 'project', name } : { kind: 'all' };
}

export type EditableFields = Omit<Required<EquipmentPatch>, 'purchase_project' | 'purchase_project_id' | 'purchase_project_custom'>
  & { purchase: ProjectValue };

export function purchaseProject(item: EquipmentItem): ProjectValue {
  return { id: item.purchase_project_id,
    custom: item.purchase_project_custom ?? (item.purchase_project_id === null ? item.purchase_project : null) };
}

export function buildEquipmentPatch(
  item: EquipmentItem, field: keyof EditableFields, value: EditableFields[keyof EditableFields]
): EquipmentPatch | null {
  if (typeof value === 'object' && value !== null) {
    const before = purchaseProject(item);
    const custom = value.custom?.trim() || null;
    return before.id === value.id && (before.custom?.trim() || null) === custom
      ? null : { purchase_project_id: value.id, purchase_project_custom: custom };
  }
  if (field === 'purchase') return null;
  let next = value?.trim() || null;
  if (field === 'purchase_price' && next) {
    if (next.includes(',') && !/^\d{1,3}(?:,\d{3})+(?:\.\d{0,2})?$/.test(next)) throw new Error('请检查金额的千位分隔符');
    next = next.replaceAll(',', '');
    if (!/^(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(next)) throw new Error('请填写非负金额，最多两位小数');
    if (item.purchase_price && new Decimal(next).eq(item.purchase_price)) return null;
  }
  if (field === 'name' && !next) throw new Error('名称不能为空');
  return next === item[field] ? null : { [field]: next };
}
