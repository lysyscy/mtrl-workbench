import { detailNet, detailProblems, detailSum } from './mechanical-api';
import type { Category, Detail, DetailDraft, DetailRow } from './mechanical-api';

export const detailKey = (warehouse: string, ym: string, category: Category) => JSON.stringify([warehouse, ym, category]);

export interface DetailGroup {
  warehouse: string;
  name: string;
  saved: Detail | undefined;
  draft: DetailDraft | undefined;
}

export const detailBuckets = ['待处理', '本月有明细', '本月无明细'] as const;
export type DetailBucket = typeof detailBuckets[number];
export type ChangeDetailRows = (warehouse: string, change: (rows: DetailRow[]) => DetailRow[]) => void;

export function detailProject(group: DetailGroup, category: Category, ym: string, keywords: string[], showDraft: boolean) {
  const { saved, draft } = group;
  const usingDraft = draft && (!draft.conflicted || showDraft);
  const rows = (usingDraft ? draft.rows : saved?.rows) ?? [];
  const problemIds = new Set(rows.filter(row => detailProblems(row, category, ym, keywords).length > 0).map(row => row.id));
  const amounts = usingDraft ? rows.filter(row => String(row.amount ?? '').trim() !== '') : [];
  const netAmounts = amounts.map(detailNet);
  const gross = usingDraft ? detailSum(amounts.map(row => row.amount)) : saved?.totals.gross;
  const net = usingDraft ? (netAmounts.includes(null) ? null : detailSum(netAmounts)) : saved?.totals.net;
  const bucket: DetailBucket = draft || problemIds.size ? '待处理' : rows.length ? '本月有明细' : '本月无明细';
  return { ...group, rows, problemIds, gross, net, bucket };
}

export type DetailProject = ReturnType<typeof detailProject>;

export function detailQueue(projects: DetailProject[], query: string, problemsOnly: boolean) {
  const needle = query.trim().toLowerCase();
  return projects.filter(project => (!problemsOnly || project.problemIds.size > 0)
    && (project.name.toLowerCase().includes(needle) || project.warehouse.toLowerCase().includes(needle)));
}

export function activeDetailProject(projects: DetailProject[], current: string, problemsOnly: boolean, editing: string | undefined) {
  const eligible = detailQueue(projects, '', problemsOnly);
  const selected = projects.find(project => project.warehouse === current);
  return selected && (editing === current || eligible.includes(selected)) ? selected
    : eligible.find(project => project.bucket === '待处理') ?? eligible.find(project => project.rows.length > 0) ?? eligible[0];
}
