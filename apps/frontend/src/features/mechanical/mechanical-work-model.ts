import Decimal from 'decimal.js';
import { mechanicalMoney } from './mechanical-api';
import type { I8Preview, MonthComparison, NoticeComparison, NoticeRelation, ReconciliationMode, ReconciliationState } from './mechanical-api';

type Project = ReconciliationState['projects'][number];
type Tier = 1 | 2 | 3 | 4;

export const reconciliationLabels = {
  report: { name: '报表核对', left: '报表', right: '固定 i6＋i8 班组使用', amountHint: '正数表示 i8 多做，负数表示 i8 少做' },
  internal: { name: 'i8 内部核对', left: '班组使用', right: '结算＋审批', amountHint: '正数表示结算＋审批多做，负数表示结算＋审批少做' },
  notice: { name: '通知书核对', left: '外租报表累计', right: '通知书结算累计', amountHint: '正数表示通知书多做，负数表示通知书少做或未开票' },
} satisfies Record<ReconciliationMode, { name: string; left: string; right: string; amountHint: string }>;

export function signedMoney(value: string | null) {
  return (gapClass(value) === 'recon-gap-pos' ? '+' : '') + mechanicalMoney(value);
}

export function gapClass(value: string | null) {
  const amount = value === null ? 0 : new Decimal(value).cmp(0);
  return amount > 0 ? 'recon-gap-pos' : amount < 0 ? 'recon-gap-neg' : 'recon-gap-neutral';
}

export function monthDraftKey(warehouse: string, mode: ReconciliationMode, ym: string) {
  return `${warehouse}\0${mode}\0${ym}`;
}

const MonthAmount = Decimal.clone({ precision: 32 });

export function monthGap(row: MonthComparison, mode: 'report' | 'internal') {
  return mode === 'report' ? row.report_remaining : row.internal_remaining;
}

export function monthOffsetSelection(months: MonthComparison[], mode: 'report' | 'internal') {
  if (months.length !== 2) return null;
  const negative = months.find(row => gapClass(monthGap(row, mode)) === 'recon-gap-neg');
  const positive = months.find(row => gapClass(monthGap(row, mode)) === 'recon-gap-pos');
  if (!negative || !positive) return null;
  const debit = new MonthAmount(monthGap(negative, mode)!).negated();
  const credit = new MonthAmount(monthGap(positive, mode)!);
  const amount = MonthAmount.min(debit, credit);
  return { negative_ym: negative.ym, positive_ym: positive.ym, amount: amount.toFixed(2),
    negative_after: amount.minus(debit).toFixed(2), positive_after: credit.minus(amount).toFixed(2) };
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
  const hasStaleOffset = data.monthly[project.warehouse]?.month_offsets?.some(row => row.relation === mode && row.stale);
  if (hasStaleOffset || (rel.unexplained !== null && Number(rel.unexplained) !== 0) || rel.needs_clearing_review) return 1;

  const items = projectItems(data, project.warehouse, mode);
  if (items.some(i => i.overdue || (i.kind === 'clue' && i.status === 'open'))
    || (mode === 'internal' && queueIndex(data).differences.has(project.warehouse))
    || rel.i8_source_status === 'missing'
    || (project.has_data && rel.raw === null)) return 2;
  return items.some(i => i.kind === 'timing' && i.status === 'open') ? 3 : 4;
}

export function countPendingByMode(data: ReconciliationState, mode: ReconciliationMode) {
  let actionable = 0, unexplained = 0;
  for (const project of data.projects) {
    const tier = projectRelationTier(data, project, mode);
    if (tier <= 2 || (mode === 'notice' && tier === 3)) actionable++;
    if (tier === 1) unexplained++;
  }
  return { actionable, unexplained };
}

export function projectQueueSignals(data: ReconciliationState, project: Project, mode: ReconciliationMode) {
  const { warehouse } = project;
  const rel = projectRelation(data, warehouse, mode);
  const breakdown = data.monthly[warehouse]!;
  if (rel.relation === 'notice') {
    const { excluded_notices: excluded } = breakdown.notice;
    const signals = [
      noticeOverdueSignal(rel),
      rel.over_invoiced && `多做 ${signedMoney(rel.unexplained)}`,
      rel.clue_count > 0 && `${rel.clue_count} 项待核实`,
      rel.notice_tier === 3 && `宽限内 ${signedMoney(rel.unexplained)}`,
      excluded.length > 0 && `${excluded.length} 笔已剔除通知书`,
    ].filter(Boolean);
    const fallback = rel.notice_tier === 2 ? '累计差额待核对' : '已对平';
    return { text: signals.slice(0, 2).join('，') || fallback, full: signals.join('，') || fallback };
  }
  const other = projectRelation(data, warehouse, mode === 'report' ? 'internal' : 'report');
  const items = projectItems(data, warehouse, mode);
  const clues = rel.clue_count ?? items.filter(i => i.kind === 'clue' && i.status === 'open').length;
  const months = breakdown.months.filter(m => gapClass(monthGap(m, rel.relation)) !== 'recon-gap-neutral').length;
  const docs = mode === 'internal' ? (queueIndex(data).differences.get(warehouse)?.length ?? 0) : 0;
  const signals = [...new Set([
    breakdown.month_offsets.some(row => row.relation === mode && row.stale) && '跨月抵消待复核',
    rel.needs_clearing_review && '历史待补平需复核',
    items.some(i => i.overdue) && '待补平已超期',
    rel.i8_source_status === 'missing' && '最近 i8 全量抓取未返回',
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

function noticeOverdueSignal(relation: NoticeRelation) {
  return relation.notice_tier === 1 ? `超期未出通知 ${mechanicalMoney(relation.overdue_amount)}` : '';
}

export function noticeSelection(reports: NoticeComparison['unmatched_reports'], notices: NoticeComparison['unmatched_notices']) {
  const report = reports.reduce((sum, row) => sum.plus(row.remaining_amount), new Decimal(0));
  const notice = notices.reduce((sum, row) => sum.plus(row.remaining_amount), new Decimal(0));
  const difference = notice.minus(report);
  const largerCount = difference.gt(0) ? notices.length : reports.length;
  const error = !reports.length || !notices.length ? '请选择两边要抵消的记录。'
    : !report.gt(0) || !notice.gt(0) ? '两边所选记录的剩余金额合计都须大于零。'
    : !difference.isZero() && largerCount > 1 ? '部分抵消时，合计金额较大的一边只能选一项，以明确剩余金额归属。' : '';
  return { report: report.toFixed(2), notice: notice.toFixed(2), difference: difference.toFixed(2), error,
    offset: Decimal.min(report, notice).toFixed(2), partial: !difference.isZero() };
}

export function noticeAction(relation: NoticeRelation, data: NoticeComparison) {
  const pending = new Decimal(relation.unexplained);
  const reports = data.unmatched_reports;
  const grace = reports.filter(row => row.is_grace_period).reduce((sum, row) => sum.plus(row.remaining_amount), new Decimal(0));
  if (relation.notice_tier === 1) {
    const months = [...new Set(reports.filter(row => !row.is_grace_period && Number(row.remaining_amount) > 0).map(row => row.month))];
    const period = months.length ? `（${months.join('、')}）` : '';
    return { title: '需催通知书', tone: 'pending',
      text: `超期未出通知 ${mechanicalMoney(relation.overdue_amount)} 元${period}${grace.gt(0) ? `，另有 ${mechanicalMoney(grace.toFixed(2))} 元在宽限期内` : ''}` };
  }
  if (relation.over_invoiced) {
    return { title: '核差', tone: 'pending', text: `多做 ${signedMoney(relation.unexplained)} 元，请核对下方明细。` };
  }
  if (relation.notice_tier === 2) {
    return { title: pending.isZero() ? '有明细待核对' : '核差', tone: 'pending',
      text: pending.isZero() ? '请核对未对平明细和待核实事项。' : `待跟进差额 ${signedMoney(relation.unexplained)} 元，请核对下方明细。` };
  }
  if (relation.notice_tier === 3) {
    return { title: '宽限等待', tone: 'neutral',
      text: grace.gt(0) ? `近期报表有 ${mechanicalMoney(grace.toFixed(2))} 元在宽限期内，暂无需催办。`
        : `待跟进差额 ${signedMoney(relation.unexplained)} 元，暂无需催办。` };
  }
  return { title: reports.length || data.unmatched_notices.length ? '累计已对平，仍有明细待核对'
    : data.matched_groups.length ? '已全部对平'
    : Number(relation.left) || Number(relation.right) ? '明细已处理完毕' : '暂无外租报表和通知书', tone: 'neutral', text: '' };
}

export const sourceTotals = [['usage', '班组使用'], ['project', '项目结算'], ['team', '班组审批']] as const;

type PreviewProject = I8Preview['projects'][number];
type PreviewUnmappedBill = PreviewProject['unmapped_bills'][number];

export function partitionPreviewUnmapped(diff: PreviewProject['diff'], unmappedBills: PreviewUnmappedBill[]) {
  const byKey = new Map(unmappedBills.map(row => [`${row.kind}:${row.id}`, row]));
  const inDiff = new Set([
    ...diff.added.filter(row => row.month === 'unmapped').map(row => `${row.kind}:${row.id}`),
    ...diff.changed.filter(row => row.month === 'unmapped').map(row => `${row.kind}:${row.id}`),
  ]);
  return {
    byKey,
    hasDiffUnmapped: inDiff.size > 0,
    remaining: unmappedBills.filter(row => !inDiff.has(`${row.kind}:${row.id}`)),
  };
}

export function unmappedCycleGroups(bills: MonthComparison['bills']) {
  const groups = new Map<string, { periodKey: string; periodName: string; count: number }>();
  for (const [kind] of sourceTotals) {
    for (const bill of bills[kind]) {
      const periodKey = (bill.periodKey ?? '').trim();
      if (!periodKey) continue;
      const existing = groups.get(periodKey);
      if (existing) {
        existing.count += 1;
        if (!existing.periodName && bill.periodName) existing.periodName = bill.periodName;
      } else {
        groups.set(periodKey, { periodKey, periodName: bill.periodName || '', count: 1 });
      }
    }
  }
  return [...groups.values()].sort((left, right) => left.periodKey.localeCompare(right.periodKey));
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
