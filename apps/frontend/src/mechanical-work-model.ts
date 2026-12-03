import { detailSum, mechanicalMoney } from './mechanical-api';
import type { Discovery, ReconciliationMode, ReconciliationState } from './mechanical-api';

type Project = ReconciliationState['projects'][number];
type Tier = 1 | 2 | 3 | 4;

export function signedMoney(value: string | null) {
  return (value != null && Number(value) > 0 ? '+' : '') + mechanicalMoney(value);
}

export function projectRelation(data: ReconciliationState, warehouse: string, mode: ReconciliationMode) {
  return data.relations.find(row => row.warehouse === warehouse && row.relation === mode)!;
}

export function projectItems(data: ReconciliationState, warehouse: string, mode: ReconciliationMode) {
  return data.reconciling_items.filter(item => item.warehouse === warehouse && item.relation === mode);
}

export function projectRelationTier(data: ReconciliationState, project: Project, mode: ReconciliationMode): Tier {
  const rel = projectRelation(data, project.warehouse, mode);
  if ((rel.unexplained !== null && Number(rel.unexplained) !== 0) || rel.needs_clearing_review) return 1;

  const items = projectItems(data, project.warehouse, mode);
  if (items.some(i => i.overdue || (i.kind === 'clue' && i.status === 'open'))
    || (mode === 'internal' && data.billDifferences.some(d => d.warehouse === project.warehouse && !d.ignored))
    || (project.has_data && rel.raw === null)) return 2;
  return items.some(i => i.kind === 'timing' && i.status === 'open') ? 3 : 4;
}

export function countPendingByMode(data: ReconciliationState, projects: Project[], mode: ReconciliationMode) {
  let actionable = 0, unexplained = 0;
  for (const project of projects) {
    const tier = projectRelationTier(data, project, mode);
    if (tier <= 2) actionable++;
    if (tier === 1) unexplained++;
  }
  return { actionable, unexplained };
}

export function projectQueueSignals(data: ReconciliationState, project: Project, mode: ReconciliationMode) {
  const { warehouse } = project;
  const rel = projectRelation(data, warehouse, mode);
  const other = projectRelation(data, warehouse, mode === 'report' ? 'internal' : 'report');
  const items = projectItems(data, warehouse, mode);
  const clues = items.filter(i => i.kind === 'clue' && i.status === 'open').length;
  const months = data.monthly[warehouse]!.months.filter(m => mode === 'report' ? m.has_diff : m.has_internal_diff).length;
  const docs = mode === 'internal' ? data.billDifferences.filter(d => d.warehouse === warehouse && !d.ignored).length : 0;
  const signals = [...new Set([
    rel.needs_clearing_review && '待确认销账',
    items.some(i => i.overdue) && '待补平已超期',
    rel.i8_source_status === 'no-records' && '本次i8来源无记录',
    ...rel.missing_reasons,
    months > 0 && `${months} 个月有差`,
    clues > 0 && `${clues} 条待核实`,
    other.unexplained !== null && Number(other.unexplained) !== 0 && `${mode === 'report' ? 'i8内部' : '报表'} ${signedMoney(other.unexplained)}`,
    docs > 0 && `${docs} 笔单据两额不同`,
  ].filter((signal): signal is string => typeof signal === 'string' && signal.length > 0))];
  if (!signals.length) {
    const fallback = projectRelationTier(data, project, mode) === 3 ? '待补平跟踪中'
      : rel.raw === null ? (project.has_data ? '金额待核实' : '尚未录入')
      : Number(rel.unexplained) === 0 ? '已对平' : '累计差额待核对';
    return { text: fallback, full: fallback };
  }
  const full = signals.join('，');
  return { text: signals.length > 2 ? `${signals.slice(0, 2).join('，')} 等 ${signals.length} 项` : full, full };
}

export const sourceTotals = [['usage', '班组使用'], ['project', '项目结算'], ['team', '班组审批']] as const;
export const discoveryKinds: Record<string, string> = {
  first: '首次取数', changed: '取数变化', unmapped: '归属待确认', 'missing-project': '本次未返回',
};

export function discoverySummary(d: Discovery): string {
  const parts = sourceTotals.flatMap(([kind, label]) => {
    const rows = d.sources?.[kind] ?? [];
    const amounts = rows.map(row => kind === 'team' ? row.approval : row.amount);
    const declared = d.totals?.[kind];
    const total = declared !== undefined ? declared : amounts.every(amount => amount != null) ? detailSum(amounts) : null;
    return total !== null ? [`${label} ${mechanicalMoney(total)} 元${rows.length ? `（${rows.length} 笔）` : ''}`]
      : rows.length ? [`${label} ${rows.length} 笔`] : [];
  });
  return parts.join('，') || (d.kind === 'missing-project' ? '本轮未返回，旧值保留' : '暂无金额摘要');
}

export function discoveryTime(d: Discovery) {
  return d.fetched_at || d.updated_at || '';
}

const beijingTime = new Intl.DateTimeFormat('sv-SE', {
  timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit',
});
export function workTime(iso: string) {
  if (iso.includes('T') && /(?:Z|[+-]\d{2}:\d{2})$/.test(iso)) {
    const timestamp = Date.parse(iso);
    if (Number.isFinite(timestamp)) return beijingTime.format(timestamp);
  }
  return iso.slice(0, 16).replace('T', ' ');
}

export function compareDiscoveries(a: Discovery, b: Discovery) {
  return (Date.parse(discoveryTime(b)) || 0) - (Date.parse(discoveryTime(a)) || 0);
}

export function groupDiscoveriesByProject(findings: Discovery[], label: (warehouse: string) => string) {
  const groups = new Map<string, { key: string; name: string; findings: Discovery[] }>();
  const ordered = [...findings].sort(compareDiscoveries);
  for (const d of ordered) {
    const key = d.warehouse ? `warehouse:${d.warehouse}` : d.projectId ? `project:${d.projectId}` : `discovery:${d.id}`;
    const group = groups.get(key);
    if (group) group.findings.push(d);
    else groups.set(key, { key, name: d.warehouse ? label(d.warehouse) : d.projectName || d.projectId || '归属待确认', findings: [d] });
  }
  return [...groups.values()];
}
