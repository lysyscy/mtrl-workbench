import Decimal from 'decimal.js';
import { mechanicalMoney } from './mechanical-api';
import type { MonthComparison, NoticeComparison, NoticeRelation, ReconcilingItem, ReconciliationMode, ReconciliationState } from './mechanical-api';

type Project = ReconciliationState['projects'][number];
type Tier = 1 | 2 | 3 | 4;

export const reconciliationLabels = {
  report: { name: '报表核对', left: '报表', right: 'i6与i8', amountHint: '正数=报表多，负数=i8多' },
  internal: { name: 'i8 内部核对', left: '班组使用', right: '结算＋审批', amountHint: '正数=班组使用多，负数=结算+审批多' },
  notice: { name: '通知书核对', left: '外租报表累计', right: '通知书结算累计', amountHint: '正数=外租报表多，负数=通知书结算多' },
} satisfies Record<ReconciliationMode, { name: string; left: string; right: string; amountHint: string }>;

export function signedMoney(value: string | null) {
  return (gapClass(value) === 'recon-gap-pos' ? '+' : '') + mechanicalMoney(value);
}

export function gapClass(value: string | null) {
  const amount = value === null ? 0 : new Decimal(value).cmp(0);
  return amount > 0 ? 'recon-gap-pos' : amount < 0 ? 'recon-gap-neg' : 'recon-gap-neutral';
}

export type ItemDraftFields = {
  kind: ReconcilingItem['kind'];
  origin: string;
  expected: string;
  amount: string;
  note: string;
};
export type MonthItemDraft = { initial: ItemDraftFields; values: ItemDraftFields };

export function monthDraftKey(warehouse: string, mode: ReconciliationMode, ym: string) {
  return `${warehouse}\0${mode}\0${ym}`;
}

export function isDraftModified(draft: ItemDraftFields, initial: ItemDraftFields) {
  return (['kind', 'origin', 'expected', 'amount', 'note'] as const).some(key => draft[key] !== initial[key]);
}

type Clearing = Extract<ReconcilingItem, {kind: 'timing'}>['clearings'][number];

export function clearingMonthError(mode: Clearing['mode'], origin: string, target: string) {
  if (mode === 'retrospective' && target !== origin) return '回改原月的入账月份须等于发生月份';
  if (mode === 'prospective' && target <= origin) return '后续月补报的入账月份须晚于发生月份';
  return undefined;
}

const MonthAmount = Decimal.clone({ precision: 32 });

export function monthGap(row: MonthComparison, mode: ReconciliationMode) {
  return mode === 'report' ? row.report_diff : row.internal_diff;
}

export function monthElimination(row: MonthComparison, items: ReconcilingItem[], mode: ReconciliationMode) {
  const gap = monthGap(row, mode);
  if (gap === null || new MonthAmount(gap).isZero()) return null;
  let activeAssigned = new MonthAmount(0), prospectiveOrigin = new MonthAmount(0), prospectiveTarget = new MonthAmount(0);
  const assigned: { id: string; note: string; amount: string }[] = [];
  const clearings: { id: string; itemNote: string; note: string; amount: string; from: string; to: string }[] = [];
  for (const item of items) {
    const origin = item.origin_month === row.ym;
    if (origin && (item.kind === 'permanent' || (item.kind === 'timing' && item.status === 'open'))) {
      activeAssigned = activeAssigned.plus(item.remaining_amount);
      assigned.push({ id: item.id, note: item.note, amount: item.remaining_amount });
    }
    if (item.kind !== 'timing') continue;
    for (const clearing of item.clearings) {
      if (clearing.undone_at || clearing.mode !== 'prospective') continue;
      const target = clearing.target_month === row.ym;
      if (origin) prospectiveOrigin = prospectiveOrigin.plus(clearing.amount);
      if (target) prospectiveTarget = prospectiveTarget.plus(clearing.amount);
      if (origin !== target) clearings.push({ id: clearing.id, note: clearing.note, itemNote: item.note,
        amount: origin ? clearing.amount : new MonthAmount(clearing.amount).negated().toFixed(2),
        from: item.origin_month, to: clearing.target_month });
    }
  }
  if (!activeAssigned.plus(prospectiveOrigin).minus(prospectiveTarget).equals(gap)) return null;
  return { reason: activeAssigned.isZero() && (!prospectiveOrigin.isZero() || !prospectiveTarget.isZero())
    ? '已销账' : '已挂平', assigned, clearings };
}

function groupByWarehouse<T extends { warehouse: string }>(rows: T[]) {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const group = groups.get(row.warehouse);
    if (group) group.push(row);
    else groups.set(row.warehouse, [row]);
  }
  return groups;
}

export function scopedProjects(projects: Project[], warehouses: string[], scope: 'shown' | 'all') {
  if (scope === 'all') return projects;
  const groups = groupByWarehouse(projects);
  return warehouses.flatMap(warehouse => groups.get(warehouse) ?? []);
}

function indexQueue(data: ReconciliationState) {
  const byMode = (mode: ReconciliationMode) => ({
    items: groupByWarehouse(data.reconciling_items.filter(row => row.relation === mode)),
    relations: groupByWarehouse(data.relations.filter(row => row.relation === mode)),
  });
  return { report: byMode('report'), internal: byMode('internal'), notice: byMode('notice'),
    differences: groupByWarehouse(data.billDifferences.filter(row => !row.ignored)) };
}

const queueIndexes = new WeakMap<ReconciliationState, ReturnType<typeof indexQueue>>();
function queueIndex(data: ReconciliationState) {
  let index = queueIndexes.get(data);
  if (!index) {
    index = indexQueue(data);
    queueIndexes.set(data, index);
  }
  return index;
}

export function projectRelation(data: ReconciliationState, warehouse: string, mode: ReconciliationMode) {
  return (queueIndex(data)[mode].relations.get(warehouse) ?? [])[0]!;
}

export function projectItems(data: ReconciliationState, warehouse: string, mode: ReconciliationMode) {
  return queueIndex(data)[mode].items.get(warehouse) ?? [];
}

export function projectRelationTier(data: ReconciliationState, project: Project, mode: ReconciliationMode): Tier {
  const rel = projectRelation(data, project.warehouse, mode);
  if (rel.relation === 'notice') return rel.notice_tier;
  if ((rel.unexplained !== null && Number(rel.unexplained) !== 0) || rel.needs_clearing_review) return 1;

  const items = projectItems(data, project.warehouse, mode);
  if (items.some(i => i.overdue || (i.kind === 'clue' && i.status === 'open'))
    || (mode === 'internal' && queueIndex(data).differences.has(project.warehouse))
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
  const breakdown = data.monthly[warehouse]!;
  if (rel.relation === 'notice') {
    const { supplier_hints: hints, excluded_notices: excluded } = breakdown.notice;
    const signals = [
      noticeOverdueSignal(rel),
      rel.over_invoiced && `通知超额 ${mechanicalMoney(rel.unexplained)}`,
      hints.length > 0 && `${hints.length} 处供应商差额`,
      rel.clue_count > 0 && `${rel.clue_count} 项待核实`,
      rel.notice_tier === 3 && `宽限内 ${mechanicalMoney(rel.unexplained)}`,
      rel.small_diff && `小额尾差 ${signedMoney(rel.unexplained)}`,
      excluded.length > 0 && `${excluded.length} 笔已剔除通知书`,
    ].filter(Boolean);
    const fallback = rel.notice_tier === 2 ? '累计差额待核对' : '已对平';
    return { text: signals.slice(0, 2).join('，') || fallback, full: signals.join('，') || fallback };
  }
  const other = projectRelation(data, warehouse, mode === 'report' ? 'internal' : 'report');
  const items = projectItems(data, warehouse, mode);
  const clues = rel.clue_count ?? items.filter(i => i.kind === 'clue' && i.status === 'open').length;
  const months = breakdown.months.filter(m => mode === 'report' ? m.has_diff : m.has_internal_diff).length;
  const docs = mode === 'internal' ? (queueIndex(data).differences.get(warehouse)?.length ?? 0) : 0;
  const signals = [...new Set([
    rel.needs_clearing_review && '待确认销账',
    items.some(i => i.overdue) && '待补平已超期',
    rel.i8_source_status === 'no-records' && '本次i8来源无记录',
    ...rel.missing_reasons,
    months > 0 && `${months} 个月有差`,
    clues > 0 && `${clues} 条待核实`,
    other && other.unexplained !== null && Number(other.unexplained) !== 0 && `${mode === 'report' ? 'i8内部' : '报表'} ${signedMoney(other.unexplained)}`,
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

export function noticeOverdueSignal(relation: NoticeRelation) {
  return relation.notice_tier === 1 ? `超期未出通知 ${mechanicalMoney(relation.overdue_amount)}` : '';
}

export function noticeSelection(reports: NoticeComparison['unmatched_reports'], notices: NoticeComparison['unmatched_notices']) {
  const report = reports.reduce((sum, row) => sum.plus(row.amount), new Decimal(0));
  const notice = notices.reduce((sum, row) => sum.plus(row.stat_settle), new Decimal(0));
  const difference = report.minus(notice);
  return { report: report.toFixed(2), notice: notice.toFixed(2), difference: difference.toFixed(2),
    canConfirm: reports.length > 0 && notices.length > 0 && difference.isZero() };
}

export function noticeAction(relation: NoticeRelation, data: NoticeComparison) {
  const pending = new Decimal(relation.pending);
  const reports = data.unmatched_reports;
  const grace = reports.filter(row => row.is_grace_period).reduce((sum, row) => sum.plus(row.amount), new Decimal(0));
  if (relation.notice_tier === 1) {
    const months = [...new Set(reports.filter(row => !row.is_grace_period && Number(row.amount) > 0).map(row => row.month))];
    const period = months.length ? `（${months.join('、')}）` : '';
    return { title: '需催通知书', tone: 'pending',
      text: `超期未出通知 ${mechanicalMoney(relation.overdue_amount)} 元${period}${grace.gt(0) ? `，另有 ${mechanicalMoney(grace.toFixed(2))} 元在宽限期内` : ''}` };
  }
  if (relation.notice_tier === 2 || (relation.notice_tier === 4 && pending.abs().gt(10))) {
    return { title: pending.isZero() ? '有明细待核对' : '存在差额', tone: 'pending',
      text: pending.isZero() ? '请核对未对平明细和待核实事项。' : `待跟进差额 ${mechanicalMoney(relation.pending)} 元，请核对下方明细。` };
  }
  if (relation.notice_tier === 3) {
    return { title: '宽限等待', tone: 'neutral',
      text: grace.gt(0) ? `近期报表有 ${mechanicalMoney(grace.toFixed(2))} 元在宽限期内，暂无需催办。`
        : `待跟进差额 ${mechanicalMoney(relation.pending)} 元，暂无需催办。` };
  }
  if (!pending.isZero()) {
    return { title: `仅余小额尾差 ${mechanicalMoney(relation.pending)} 元`, tone: 'neutral', text: '' };
  }
  return { title: reports.length || data.unmatched_notices.length ? '累计已对平，仍有明细待核对'
    : data.matched_groups.length ? '已全部对平' : '暂无外租报表和通知书', tone: 'neutral', text: '' };
}

export const sourceTotals = [['usage', '班组使用'], ['project', '项目结算'], ['team', '班组审批']] as const;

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
