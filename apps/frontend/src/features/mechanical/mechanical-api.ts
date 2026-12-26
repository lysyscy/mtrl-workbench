import * as v from 'valibot';
import Decimal from 'decimal.js';
import { ApiError, record } from '@/shared/api/api';

export type Category = 'zero' | 'monthly';
export type WorkWrite = (action: string, payload: Record<string, unknown>, message: string, after?: () => void) => void;
export interface DetailRow { id: string; [field: string]: unknown }
export interface Detail { warehouse: string; ym: string; category: Category; revision: number; rows: DetailRow[]; totals: { gross: string | null; net: string | null }; issues: { id: string; fields: string[] }[] }
export interface DetailDraft {
  warehouse: string; ym: string; category: Category; revision: number; rows: DetailRow[];
  version: number; error: string; conflicted?: boolean;
}
interface Effective { warehouse: string; ym: string; signature: string; values: Record<string, string | null>; sources: Record<string, { mode: string }> }
export type InternalColumn = 'mech_1';
export function internalAmount(value: string): string | null {
  const normalized = normalizeAmountInput(value);
  return normalized !== null && !normalized.startsWith('-') ? detailSum([normalized]) : null;
}
const effective = v.looseObject({
  warehouse: v.string(), ym: v.string(), signature: v.string(),
  values: v.record(v.string(), v.nullable(v.string())),
  sources: v.record(v.string(), v.looseObject({ mode: v.string() })),
});
export function readInternalSave(value: unknown, warehouse: string, ym: string, column: InternalColumn, expected: string): Effective {
  if (!v.is(effective, value) || value.ok !== true || value.warehouse !== warehouse || value.ym !== ym || !value.signature || typeof value.values[column] !== 'string' || internalAmount(value.values[column]) !== expected) throw new ApiError('内租保存回执不完整，请重新读取核对。', 0, 'invalid_receipt');
  return value;
}
interface SourceRow { id: string; bill?: string | null; title?: string | null; periodName?: string | null; periodKey?: string | null; amount?: string | null; approval?: string | null }
interface Relation { warehouse: string; relation: string; left: string | null; right: string | null; pending: string | null; raw: string | null; ignored: string; revision: number; i8_revision: number; i6: string | null; fetched_at?: string; recorded_total:string|null; recorded_months:string[]; i8_usage:string|null; missing_reasons:string[]; i8_checked_at?:string|null; i8_source_status?:string|null }
interface BillDifference extends SourceRow { warehouse: string; document_id: string; fact: string; month?: string; settlement: string; difference: string; ignored: boolean; revision: number }
interface Matter { id: string; warehouse: string; text: string; completed: boolean; revision: number; metadata: Record<string,unknown> }
interface I8Snapshot { warehouse: string; sources: Record<string,SourceRow[]>; totals: Record<string,string | null>; scope?: unknown }
interface WorkbenchSummary { warehouse:string; ym:string; cumulative:Record<string,string|null>; note?:string }
export interface HistoryBase { warehouse:string; revision:number; signature:string; can_initialize:boolean; base_month:string; category_totals:Record<string,string|null>; i6:string|null; note:string }
export interface HistoryBaseDraft { base_month:string; zero:string; monthly:string; internal:string; i6:string; note:string }
export function historyInitialization(base:HistoryBase|undefined,draft:HistoryBaseDraft):Record<string,unknown>|null {
  const zero=internalAmount(draft.zero),monthly=internalAmount(draft.monthly),internal=internalAmount(draft.internal),i6=internalAmount(draft.i6);
  if(!base?.can_initialize||base.revision!==0||!base.signature||!/^\d{4}-(0[1-9]|1[0-2])$/.test(draft.base_month)||[zero,monthly,internal,i6].some(value=>value===null)||!draft.note.trim())return null;
  return {warehouse:base.warehouse,revision:0,effective_signature:base.signature,base_month:draft.base_month,category_totals:{zero,monthly,internal,weekly:null,company:null},i6,note:draft.note.trim()};
}
interface Workbench { months: string[]; shown: string[]; warehouses: string[]; details: Detail[]; effective: Effective[]; relations: Relation[]; billDifferences: BillDifference[]; matters: Matter[]; i8: I8Snapshot[]; histories: Record<string,unknown>[]; history_bases:HistoryBase[]; summary:WorkbenchSummary[]; settings: { revision: number; plate_keywords: string[] } }
interface CompanyRow { warehouse: string; values: (string | null)[] }
const alertCount = v.pipe(v.number(), v.safeInteger(), v.minValue(0));
const companyRentalAlerts = v.object({
  month_opened: v.boolean(),
  rental_confirmed: v.boolean(),
  has_draft_rental: v.boolean(),
  pending_count: alertCount,
  pending_by_warehouse: v.record(v.string(), alertCount),
  unlinked_positive: v.array(v.object({
    name: v.pipe(v.string(), v.nonEmpty()),
    amount: v.pipe(v.string(), v.regex(/^(?!0+\.00$)\d+\.\d{2}$/)),
    line_count: v.pipe(v.number(), v.safeInteger(), v.minValue(1)),
  })),
});
export interface WorkbenchPage extends Workbench {
  company_rows: CompanyRow[];
  company_rental_alerts: v.InferOutput<typeof companyRentalAlerts>;
}
export interface CompanySummaryRow { id: string; [column: string]: string | null }
const detail = v.looseObject({
  warehouse: v.string(), ym: v.string(), category: v.picklist(['zero', 'monthly']),
  revision: v.pipe(v.number(), v.safeInteger()), rows: v.array(v.looseObject({ id: v.string() })),
  totals: v.looseObject({ gross: v.custom<string | null>(value => nullableAmount(value)), net: v.custom<string | null>(value => nullableAmount(value)) }),
  issues: v.array(v.looseObject({ id: v.string(), fields: v.array(v.string()) })),
});
export function readDetail(value: unknown): Detail {
  if (!v.is(detail, value)) throw invalid();
  return value;
}

function canonicalDetailRow({ net: _net, plateRequired: _plateRequired, ...inputs }: DetailRow) {
  const nullableAmounts = ['amount', 'rate', 'sourceNet', 'original'];
  for (const field of [...nullableAmounts, 'qty', 'plan', 'used']) {
    const value = inputs[field];
    if (value === '' && nullableAmounts.includes(field)) {
      inputs[field] = null;
    } else if ((typeof value === 'string' || typeof value === 'number') && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(String(value).trim())) {
      inputs[field] = new Decimal(String(value).trim()).toString();
    }
  }
  return JSON.stringify(inputs, (_key, value: unknown) => record(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value);
}

export function reconcileDetailDraft(current: DetailDraft, submitted: DetailDraft, saved: Detail | undefined): DetailDraft | undefined {
  if ((saved?.revision ?? 0) === submitted.revision) return current;
  if (!saved || saved.revision < submitted.revision || saved.rows.length !== submitted.rows.length
    || !saved.rows.every((row, index) => canonicalDetailRow(row) === canonicalDetailRow(submitted.rows[index]!))) {
    return { ...current, conflicted: true, error: '已保存明细有变化。请核对已保存明细和保留输入，取消这项修改后可按最新明细重新编辑。' };
  }
  if (current.version === submitted.version) return undefined;
  return { ...current, revision: saved.revision, conflicted: false, error: '已保存本次提交，后续输入已保留，可重试保存。' };
}
interface ReportCell { value: string; rowspan: number; colspan: number; column: number }
interface ReportSheet { name: string; rows: ReportCell[][]; project_rows: { warehouse: string; row: number }[] }
interface MechanicalReport { ym: string; sheets: ReportSheet[] }
const sheetNames = ['工程公司汇总表', '零租设备月报表', '包月外租设备月报'];
const invalid = () => new ApiError('机械报表结果不完整，请重新读取；仍失败请联系维护人员。');
const strings = (value: unknown): value is string[] => Array.isArray(value) && value.every(item => typeof item === 'string');
const revision = (value: unknown) => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const amount = (value: unknown): value is string => typeof value === 'string' && /^-?\d+(?:\.\d+)?$/.test(value);
const nullableAmount = (value: unknown): value is string | null => value === null || amount(value);
const sourceKinds = ['usage','project','team'] as const;
function sources(value: unknown): boolean {
  return record(value) && sourceKinds.every(kind => Array.isArray(value[kind]) && value[kind].every((row: unknown) => v.is(sourceRow, row)));
}
const totals = (value: unknown) => record(value) && sourceKinds.every(kind => nullableAmount(value[kind]));
const snapshot = (value: unknown) => record(value) && typeof value.warehouse === 'string' && !!value.warehouse && sources(value.sources) && totals(value.totals);
const matter = (value: unknown) => record(value) && typeof value.id === 'string' && !!value.id && typeof value.warehouse === 'string' && typeof value.text === 'string' && typeof value.completed === 'boolean' && revision(value.revision) && record(value.metadata);
const sourceRow = v.looseObject({
  id: v.pipe(v.string(), v.nonEmpty()),
  ...v.entriesFromList(['bill', 'title', 'periodName', 'periodKey'], v.exactOptional(v.nullable(v.string()))),
  ...v.entriesFromList(['amount', 'approval'], v.exactOptional(v.custom<string | null>(nullableAmount))),
});
const ymSchema = v.pipe(v.string(), v.regex(/^\d{4}-(0[1-9]|1[0-2])$/));
const moneySchema = v.custom<string>(amount);
const maybeMoney = v.nullable(moneySchema);
const natural = v.custom<number>(revision);
const id = v.pipe(v.string(), v.nonEmpty());
const relationKind = v.picklist(['report', 'internal', 'notice']);
export const reconciliationModes = relationKind.options;
export const noticeStartMonth = '2025-12';
const noticeMonthSchema = v.pipe(ymSchema, v.minValue(noticeStartMonth));
const billKind = v.picklist(sourceKinds);
const ymOrUnknown = v.union([ymSchema, v.literal('unmapped')]);
const optionalMonth = v.union([ymSchema, v.literal('')]);
const noticeTarget = v.variant('kind', [
  v.object({ kind: v.literal('report'), item_key: id }),
  v.object({ kind: v.literal('notice'), id: natural }),
]);
export type NoticeTarget = v.InferOutput<typeof noticeTarget>;
const clearing = v.object({
  id, amount: moneySchema, mode: v.picklist(['retrospective', 'prospective']),
  target_month: ymSchema, note: id, created_at: id, operator: v.string(),
  undone_at: v.nullable(v.string()), undone_by: v.nullable(v.string()),
});
const itemFields = {
  id, warehouse: id, relation: relationKind, revision: natural, origin_month: optionalMonth,
  note: v.string(), aging_months: natural, overdue: v.boolean(), legacy_id: v.optional(id),
  metadata: v.optional(v.record(v.string(), v.unknown())),
};
const itemSchema = v.variant('kind', [
  v.object({ ...itemFields, kind: v.literal('timing'), original_amount: moneySchema, remaining_amount: moneySchema,
    origin_month: ymSchema, expected_month: ymSchema, clearings: v.array(clearing), status: v.picklist(['open','cleared']) }),
  v.object({ ...itemFields, kind: v.literal('permanent'), original_amount: moneySchema, remaining_amount: moneySchema,
    status: v.literal('permanent'), notice_target: v.optional(noticeTarget), applied_amount: v.optional(moneySchema) }),
  v.object({ ...itemFields, kind: v.literal('clue'), original_amount: v.null(), remaining_amount: v.null(), completed: v.boolean(), status: v.picklist(['open','completed']) }),
]);
const bill = v.object({ ...sourceRow.entries, title: v.string(), month: ymOrUnknown, cross_month_hint: v.string() });
const bills = v.object(v.entriesFromList(sourceKinds, v.array(bill)));
const parts = v.entriesFromList(['zero','monthly','internal','total'], maybeMoney);
const monthOffset = v.object({
  offset_id: v.pipe(id, v.regex(/^[1-9]\d*$/)), relation: v.picklist(['report', 'internal']),
  negative_ym: ymSchema, positive_ym: ymSchema, amount: v.pipe(moneySchema, v.check(value => new Decimal(value).gt(0))),
  note: v.nullable(v.string()), created_at: id, stale: v.boolean(),
});
const monthRow = v.object({
  ym: ymSchema, report: v.object({ ...parts, detail_counts: v.object(v.entriesFromList(['zero','monthly'], natural)) }),
  i8: v.object({ ...v.entriesFromList(sourceKinds, maybeMoney), settlement_plus_approval: maybeMoney }),
  report_diff: maybeMoney, internal_diff: maybeMoney, has_diff: v.boolean(), has_internal_diff: v.boolean(),
  report_remaining: maybeMoney, internal_remaining: maybeMoney,
  has_recent_change: v.boolean(), bills, report_details: v.object(v.entriesFromList(['zero','monthly'], v.array(v.looseObject({ id })))),
});
const noticeReport = v.object({
  item_key: id, month: noticeMonthSchema, label: id, amount: moneySchema, supplier: v.nullable(id),
  kind: v.picklist(['month_total', 'supplier_detail', 'month_remainder']),
  is_grace_period: v.boolean(), status_tag: v.picklist(['宽限内', '已超期']),
  details: v.array(v.object({ category: v.picklist(['zero', 'monthly']), supplier: v.string(), amount: moneySchema })),
});
const noticeFields = {
  id: natural, doc_no: v.string(), doc_date: v.string(), title: v.string(), payee: v.string(), stat_settle: moneySchema,
};
const settlementNotice = v.object({ ...noticeFields, approve_status: v.string() });
const matchFields = {
  group_id: id, amount: moneySchema, report_items: v.pipe(v.array(noticeReport), v.minLength(1)),
  notices: v.pipe(v.array(settlementNotice), v.minLength(1)),
};
const noticeSuggestionSchema = v.object({
  suggestion_id: id, reason: id, month: noticeMonthSchema, amount: moneySchema,
  report_keys: v.tuple([id]), notice_ids: v.tuple([natural]), report_supplier: id, notice_payee: id,
});
const noticeComparison = v.object({
  suggested_matches: v.optional(v.array(noticeSuggestionSchema)),
  matched_groups: v.array(v.variant('match_type', [
    v.object({ ...matchFields, match_type: v.literal('manual'),
      evidence_label: v.picklist(['人工确认已对平', '人工部分抵消']),
      can_undo: v.literal(true), note: v.string(), partial: v.boolean() }),
    v.object({ ...matchFields, match_type: v.literal('auto_partial'), evidence_label: v.literal('标题月份部分冲抵'),
      can_undo: v.literal(false), note: v.null(), partial: v.literal(true) }),
    v.object({ ...matchFields, match_type: v.picklist([
      'same_month_total', 'title_month_total', 'next_month_total', 'multi_month_total', 'supplier_detail',
    ]),
      evidence_label: v.picklist(['同月整月相等', '标题月份整月相等', '次月开票整月相等', '多月合并相等', '同供应商明细相等']),
      can_undo: v.literal(false), note: v.null(), partial: v.optional(v.literal(false)) }),
  ])),
  unmatched_reports: v.array(v.object({ ...noticeReport.entries, remaining_amount: moneySchema })),
  unmatched_notices: v.array(v.object({ ...settlementNotice.entries, remaining_amount: moneySchema })),
  stale_manual_matches: v.array(v.object({ group_id: id, note: v.string(), report_keys: v.array(id),
    notice_ids: v.array(natural), partial: v.boolean() })),
  excluded_notices: v.array(v.object({ ...noticeFields, amount_approved: moneySchema, exclude_reason: v.string() })),
});
const breakdown = v.object({
  months: v.array(monthRow), month_offsets: v.array(monthOffset), notice: noticeComparison,
  outside_months: v.object({ report: maybeMoney, internal: maybeMoney }),
  i6_history: v.object({ cutoff_month: v.literal('2025-11'), opening_remainder: maybeMoney, report_total: maybeMoney,
    i6: maybeMoney, diff: maybeMoney, months: v.array(v.object({ ym: ymSchema, ...parts })),
    bills: v.optional(bills), i8_usage: v.optional(maybeMoney) }),
  unmapped_bills: v.object({ ...bills.entries, usage_total: maybeMoney, settlement_plus_approval_total: maybeMoney,
    undetailed_totals: v.record(billKind, maybeMoney) }),
});
const changeFields = { kind: billKind, id, bill: v.nullable(v.string()), title: v.nullable(v.string()), month: ymOrUnknown };
const changedBill = v.object({ ...changeFields, amount: maybeMoney, approval: maybeMoney });
const adoptionDiffFields = { added: v.array(changedBill), removed: v.array(changedBill),
  changed: v.array(v.object({ ...changeFields, before_month: ymOrUnknown, ...v.entriesFromList(['before_amount','after_amount','before_approval','after_approval'], maybeMoney) })),
  affected_months: v.array(ymOrUnknown), previous_fetched_at: v.nullable(v.string()) };
const adoption = v.object({ ...adoptionDiffFields, adopted_at: id });
const i8Totals = v.object(v.entriesFromList(sourceKinds, maybeMoney));
const i8Counts = v.object(v.entriesFromList(sourceKinds, natural));
const priorSnapshot = v.object({ warehouse: id, totals: v.partial(i8Totals) });
const impactRelation = v.object({ delta: maybeMoney, needs_clearing_review: v.boolean() });
const previewSchema = v.object({
  ok: v.literal(true), preview_id: id, counts: i8Counts,
  projects: v.array(v.object({
    warehouse: id, totals: i8Totals, complete: v.boolean(), reduction: v.boolean(), changed: v.boolean(),
    source_status: v.picklist(['no-records', 'available', 'incomplete']),
    before: v.union([priorSnapshot, v.strictObject({})]),
    diff: v.object({ ...adoptionDiffFields, unmapped_count: natural }),
    unmapped_bills: v.array(v.object({ ...bill.entries, kind: billKind, month: v.literal('unmapped') })),
    impact: v.nullable(v.object({ report: impactRelation, internal: impactRelation })),
  })),
  unmapped_projects: v.array(v.object({
    projectId: id, projectName: v.string(), totals: i8Totals,
    sources: v.object(v.entriesFromList(sourceKinds, v.array(sourceRow))),
    candidate_warehouses: v.array(id), counts: i8Counts,
  })),
  missing_projects: v.array(v.object({ ...priorSnapshot.entries, fetched_at: v.nullable(v.string()) })),
});
export type I8Preview = v.InferOutput<typeof previewSchema>;
export function readI8Preview(value: unknown): I8Preview {
  const parsed = v.safeParse(previewSchema, value);
  if (!parsed.success) throw invalid();
  const preview = parsed.output;
  for (const item of preview.projects) {
    if (item.complete !== (item.source_status === 'available') ||
        item.complete !== (item.impact !== null) ||
        (item.source_status === 'no-records' && (item.changed || sourceKinds.some(kind => item.totals[kind] !== null))) ||
        ('warehouse' in item.before && item.before.warehouse !== item.warehouse) ||
        item.diff.unmapped_count !== item.unmapped_bills.length) throw invalid();
  }
  if (new Set(preview.projects.map(item => item.warehouse)).size !== preview.projects.length) throw invalid();
  return preview;
}
const mapSchema = v.object({ ...v.entriesFromList(['verified','cycle_keys','bills'], v.record(v.string(), ymSchema)), revision: natural });
const tiers = v.picklist([1, 2, 3, 4]);
const relationFields = {
  warehouse: id, revision: natural, i8_revision: natural,
  ...v.entriesFromList(['left','right','pending','raw','recorded_total','i8_usage','i6','unexplained'], maybeMoney),
  ...v.entriesFromList(['ignored','open_timing_total','permanent_total'], moneySchema),
  ...v.entriesFromList(['fetched_at','i8_checked_at','i8_source_status'], v.nullable(v.string())),
  recorded_months: v.array(ymSchema), missing_reasons: v.array(v.string()), needs_clearing_review: v.boolean(),
  clue_count: v.optional(natural),
};
const noticeRelation = v.object({
  ...relationFields, relation: v.literal('notice'), clue_count: natural, notice_tier: tiers, due_cutoff: ymSchema,
  ...v.entriesFromList(['left','right','pending','raw','unexplained','due_report_total','grace_report_total','overdue_amount'], moneySchema),
  over_invoiced: v.boolean(),
});
const reconciliationSchema = v.object({
  ok: v.literal(true), as_of_month: ymSchema,
  settings: v.object({ shown_projects: v.array(id), plate_keywords: v.array(v.string()), revision: natural }),
  projects: v.array(v.object({ warehouse: id, name: id, phid: v.nullable(v.string()), has_data: v.boolean(),
    tier: tiers, tier_label: v.picklist(['unexplained','attention','tracking','settled']) })),
  shown: v.array(id), warehouses: v.array(id),
  relations: v.array(v.variant('relation', [
    v.object({ ...relationFields, relation: v.picklist(['report', 'internal']) }),
    noticeRelation,
  ])),
  reconciling_items: v.array(itemSchema),
  billDifferences: v.array(v.object({ ...sourceRow.entries, warehouse: id, document_id: id, fact: id, month: v.exactOptional(ymOrUnknown),
    settlement: moneySchema, approval: moneySchema, difference: moneySchema, ignored: v.boolean(), revision: natural })),
  history_bases: v.array(v.object({ warehouse: id, revision: natural, signature: v.string(), can_initialize: v.boolean(),
    base_month: v.string(), category_totals: v.record(v.string(), maybeMoney), i6: maybeMoney, note: v.string() })),
  monthly: v.record(id, breakdown), i8_diffs: v.record(id, adoption), cycle_map: mapSchema,
});
export type ReconciliationState = v.InferInput<typeof reconciliationSchema>;
export type ReconcilingItem = v.InferOutput<typeof itemSchema>;

type PreviewUnexplained =
  | { kind: 'clue'; unchanged: string | null }
  | { kind: 'invalid' }
  | { kind: 'valid'; before: string | null; after: string | null; signReversed: boolean };

export function validAmount(value: string): boolean {
  return parseSignedAmount(value) !== null;
}

export function normalizeAmountInput(value: string): string | null {
  const trimmed = value.trim();
  return /^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?$/.test(trimmed) ? trimmed.replace(/[+,]/g, '') : null;
}

export function parseSignedAmount(value: string): string | null {
  const normalized = normalizeAmountInput(value);
  return normalized !== null && !new Decimal(normalized).isZero() ? normalized : null;
}

export function previewUnexplained(
  currentUnexplained: string | null,
  nextKind: ReconcilingItem['kind'],
  nextAmount: string,
  existingItem?: ReconcilingItem,
): PreviewUnexplained {
  const oldRemaining = new Decimal(existingItem?.kind === 'permanent' ? existingItem.applied_amount ?? existingItem.remaining_amount
    : existingItem?.kind === 'timing' ? existingItem.remaining_amount : 0);
  const before = currentUnexplained === null ? null : new Decimal(currentUnexplained);
  if (nextKind === 'clue') return { kind: 'clue', unchanged: before?.plus(oldRemaining).toFixed(2) ?? null };
  const parsed = parseSignedAmount(nextAmount);
  if (parsed === null) return { kind: 'invalid' };
  if (before === null) return { kind: 'valid', before: null, after: null, signReversed: false };

  const cleared = existingItem?.kind === 'timing' ? new Decimal(existingItem.original_amount).minus(oldRemaining) : 0;
  const unchanged = existingItem?.kind === 'permanent' && new Decimal(parsed).eq(existingItem.original_amount);
  const newRemaining = unchanged ? oldRemaining : new Decimal(parsed).minus(cleared);
  const base = before.plus(oldRemaining);
  const after = base.minus(newRemaining);
  return {
    kind: 'valid', before: before.toFixed(2), after: after.toFixed(2),
    signReversed: !base.isZero() && after.abs().gt(base.abs()),
  };
}

export type ReconciliationMode = ReconcilingItem['relation'];
export type MonthComparison = v.InferOutput<typeof monthRow>;
export type NoticeComparison = v.InferInput<typeof noticeComparison>;
export type NoticeRelation = v.InferOutput<typeof noticeRelation>;
export type MonthlyBreakdown = v.InferInput<typeof breakdown>;
export function readReconciliationState(value: unknown): ReconciliationState {
  if (!v.is(reconciliationSchema, value)) throw invalid();
  const projects = new Set(value.warehouses);
  if (projects.size !== value.warehouses.length || value.projects.length !== projects.size
    || new Set(value.projects.map(p => p.warehouse)).size !== projects.size
    || value.projects.some(p => !projects.has(p.warehouse) || !Object.hasOwn(value.monthly, p.warehouse))
    || new Set(value.shown).size !== projects.size || value.shown.length !== projects.size
    || value.shown.some(wh => !projects.has(wh)) || JSON.stringify(value.shown) !== JSON.stringify(value.settings.shown_projects)
    || value.warehouses.some(wh => reconciliationModes.some(mode => value.relations.filter(r => r.warehouse === wh && r.relation === mode).length !== 1))) throw invalid();
  return value;
}

function itemReceipt(value: Record<string,unknown>, action: string, payload: Record<string,unknown>) {
  if (action === 'reconciling-item-delete') return value.deleted === true && value.id === payload.id && value.revision === Number(payload.revision) + 1;
  if (!v.is(itemSchema, value)) return false;
  const migrated = typeof payload.id === 'string' && payload.id.startsWith('legacy-') && value.legacy_id === payload.id && value.id !== payload.id;
  if ((payload.id && value.id !== payload.id && !migrated) || value.revision !== (migrated ? 1 : Number(payload.revision) + 1)) return false;
  if (action === 'reconciling-item-save') {
    return (['warehouse','relation','kind','origin_month'] as const).every(field => payload[field] === undefined || value[field] === payload[field])
      && (payload.completed === undefined || (value.kind === 'clue' && value.completed === payload.completed))
      && (value.kind !== 'timing' || !payload.expected_month || value.expected_month === payload.expected_month)
      && (payload.note === undefined || value.note === String(payload.note).trim())
      && (payload.notice_target === undefined || (value.kind === 'permanent' && v.is(noticeTarget, payload.notice_target)
        && value.notice_target?.kind === payload.notice_target.kind
        && (value.notice_target.kind === 'report' && payload.notice_target.kind === 'report'
          ? value.notice_target.item_key === payload.notice_target.item_key
          : value.notice_target.kind === 'notice' && payload.notice_target.kind === 'notice'
            && value.notice_target.id === payload.notice_target.id)))
      && (payload.original_amount === undefined || (payload.original_amount === null ? value.original_amount === null : detailSum([payload.original_amount]) === value.original_amount));
  }
  return action === 'reconciling-item-unclear' && value.kind === 'timing'
    && value.clearings.some(c => c.id === payload.clearing_id && !!c.undone_at);
}

function mappingReceipt(value: unknown, payload: Record<string,unknown>) {
  if (!v.is(mapSchema,value) || value.revision !== Number(payload.revision)+1) return false;
  if (payload.bills !== undefined || payload.cycle_keys !== undefined) {
    return (['bills','cycle_keys'] as const).every(field => {
      const patch = payload[field];
      return patch === undefined || (record(patch) && Object.entries(patch).every(([key,ym]) => value[field][key] === (ym || undefined)));
    });
  }
  if (typeof payload.ym !== 'string') return false;
  if ('periodKey' in payload) return value.cycle_keys[String(payload.periodKey)] === (payload.ym || undefined);
  return !!payload.doc_id && value.bills[[payload.warehouse,payload.kind,payload.doc_id].join(':')] === (payload.ym || undefined);
}

export function readWorkResult(value: unknown, action: string, payload: Record<string,unknown>): void {
  if (!record(value) || value.ok !== true) throw receiptInvalid();
  const warehouses=value.warehouses;
  const valid = action.startsWith('reconciling-item-') ? itemReceipt(value, action, payload)
    : action === 'notice-matches' || action === 'notice-match-undo'
      ? typeof value.group_id === 'string' && /^[1-9]\d*$/.test(value.group_id)
        && (action === 'notice-matches' || value.group_id === payload.group_id)
    : action === 'month-offset-undo' ? typeof value.offset_id === 'string' && value.offset_id === payload.offset_id
    : action === 'month-offsets' ? typeof value.offset_id === 'string' && /^[1-9]\d*$/.test(value.offset_id)
      && value.relation === payload.relation && value.negative_ym === payload.negative_ym
      && value.positive_ym === payload.positive_ym && value.amount === payload.amount
    : action === 'i8-period-map' ? mappingReceipt(value,payload)
    : action === 'i8-confirm' ? strings(warehouses) && strings(payload.warehouses) && payload.warehouses.every(wh => warehouses.includes(wh))
    : action === 'ignore' ? revision(value.revision) && amount(value.amount)
    : action === 'document-ignore' ? revision(value.revision) && value.ignored === !payload.undo
    : action === 'settings' ? revision(value.revision) && strings(value.shown_projects) && strings(value.plate_keywords)
    : action === 'matter-save' ? matter(value) && value.warehouse === payload.warehouse && value.text === String(payload.text).trim() && value.completed === payload.completed && (!payload.id || value.id === payload.id)
    : action === 'history-initialize' ? payload.revision === 0 && value.revision === 1 && value.warehouse === payload.warehouse
    : false;
  if (!valid) throw receiptInvalid();
}
const receiptInvalid = () => new ApiError('操作回执不完整，请重新读取核对后再办理。', 0, 'invalid_receipt');
export function readWorkbench(value: unknown): Workbench {
  if (!record(value) || value.ok !== true || !strings(value.months) || value.months.some(month => !/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) || !record(value.settings) || !strings(value.settings.shown_projects) || !Array.isArray(value.projects)) throw invalid();
  const warehouses = value.projects.map((project: unknown) => { if (!record(project) || typeof project.warehouse !== 'string') throw invalid(); return project.warehouse; });
  if (!Array.isArray(value.details) || !Array.isArray(value.effective) || !Array.isArray(value.reconciliations) || !Array.isArray(value.billDifferences) || !Array.isArray(value.matters) || !Array.isArray(value.i8) || !Array.isArray(value.histories) || !Array.isArray(value.summary) || value.summary.some((item:unknown)=>!record(item)||typeof item.warehouse!=='string'||typeof item.ym!=='string'||!record(item.cumulative)||!Object.values(item.cumulative).every(nullableAmount)||(item.note!=null&&typeof item.note!=='string')) || !revision(value.settings.revision) || !strings(value.settings.plate_keywords)) throw invalid();
  if (!v.is(v.array(effective), value.effective)) throw invalid();
  const effectiveRows = value.effective;
  if (value.reconciliations.some((r: unknown) => !record(r) || typeof r.warehouse !== 'string' || !['report','internal'].includes(String(r.relation)) || !['left','right','pending','raw','i6','recorded_total','i8_usage'].every(key => nullableAmount(r[key])) || !strings(r.recorded_months) || !strings(r.missing_reasons) || !amount(r.ignored) || !revision(r.revision) || !revision(r.i8_revision) || ['fetched_at','i8_checked_at','i8_source_status'].some(key=>r[key]!=null&&typeof r[key]!=='string')) || value.billDifferences.some((r: unknown) => !record(r) || typeof r.warehouse !== 'string' || !['id','document_id','fact'].every(key => typeof r[key] === 'string' && !!r[key]) || !['settlement','approval','difference'].every(key => amount(r[key])) || !revision(r.revision) || typeof r.ignored !== 'boolean') || !value.matters.every(matter) || !value.i8.every(snapshot) || value.histories.some((item: unknown) => !record(item) || typeof item.warehouse !== 'string')) throw invalid();
  const history_bases=value.history_bases===undefined?[]:value.history_bases;
  if(!Array.isArray(history_bases)||history_bases.some(item=>!record(item)||typeof item.warehouse!=='string'||!revision(item.revision)||typeof item.signature!=='string'||typeof item.can_initialize!=='boolean'||(item.can_initialize&&!item.signature)||typeof item.base_month!=='string'||!record(item.category_totals)||!Object.values(item.category_totals).every(nullableAmount)||!nullableAmount(item.i6)||typeof item.note!=='string'))throw invalid();
  return { months: value.months, shown: value.settings.shown_projects, warehouses, details: value.details.map(readDetail), effective: effectiveRows, relations: value.reconciliations as Relation[], billDifferences: value.billDifferences as BillDifference[], matters: value.matters as Matter[], i8: value.i8 as I8Snapshot[], histories: value.histories as Record<string,unknown>[], history_bases:history_bases as HistoryBase[], summary:value.summary as WorkbenchSummary[], settings: { revision: value.settings.revision as number, plate_keywords: value.settings.plate_keywords } };
}
export function readWorkbenchPage(value: unknown, ym: string): WorkbenchPage {
  const data = readWorkbench(value);
  if (!record(value) || !Array.isArray(value.company_rows) || value.company_rows.length !== data.warehouses.length ||
      !v.is(companyRentalAlerts, value.company_rental_alerts)) throw invalid();
  const company_rows = value.company_rows.map((row: unknown): CompanyRow => {
    if (!record(row) || typeof row.warehouse !== 'string' || !data.warehouses.includes(row.warehouse) || !Array.isArray(row.values) || row.values.length !== 15
      || row.values.some((cell, index) => index >= 4 && index <= 13 ? !nullableAmount(cell) : cell !== null && typeof cell !== 'string')) throw invalid();
    return { warehouse: row.warehouse, values: row.values as (string | null)[] };
  });
  if (new Set(company_rows.map(row => row.warehouse)).size !== company_rows.length || [...data.details, ...data.effective, ...data.summary].some(item => item.ym !== ym)) throw invalid();
  return { ...data, company_rows, company_rental_alerts: value.company_rental_alerts };
}
export function companySummaryRows(data: WorkbenchPage, ym: string, projects: { warehouse: string; id: number }[]): CompanySummaryRow[] {
  const company = new Map(data.company_rows.map(row => [row.warehouse, row]));
  const summaries = new Map(data.summary.filter(item => item.ym === ym).map(item => [item.warehouse, item]));
  const histories = new Map(data.histories.map(item => [item.warehouse, item]));
  const rows = projects.map(({ warehouse, id }, index) => {
    const source = company.get(warehouse);
    if (!source) throw invalid();
    const row: CompanySummaryRow = { id: String(id) };
    source.values.forEach((value, column) => { row[`c${column}`] = value; });
    row.c0 = String(index + 1);
    const summary = summaries.get(warehouse), history = histories.get(warehouse);
    const monthly = history && record(history.original_months) ? history.original_months[ym] : null;
    row.c6 = summary?.cumulative.weekly ?? null;
    row.c11 = record(monthly) && typeof monthly.weekly === 'string' ? monthly.weekly : null;
    row.c14 = summary?.note ?? '';
    return row;
  });
  const total: CompanySummaryRow = { id: 'total', c0: '合计', c1: null, c2: null, c3: null, c14: null };
  for (let column = 4; column <= 13; column++) total[`c${column}`] = detailSum(rows.map(row => row[`c${column}`]));
  const warehouses = new Set(projects.map(project => project.warehouse));
  total.c11 = detailSum(data.effective.filter(item => item.ym === ym && warehouses.has(item.warehouse)).map(item => item.values.weekly));
  return [...rows, total];
}
export function readMechanicalReport(value: unknown, ym: string, warehouses: string[]): MechanicalReport {
  if (!record(value) || value.ok !== true || value.ym !== ym || !Array.isArray(value.projects) || value.projects.length !== warehouses.length || value.projects.some((project: unknown, index: number) => !record(project) || project.warehouse !== warehouses[index]) || !Array.isArray(value.sheets) || value.sheets.length !== sheetNames.length) throw invalid();
  const sheets = value.sheets.map((sheet: unknown, index: number): ReportSheet => {
    if (!record(sheet) || typeof sheet.name !== 'string' || sheet.name !== sheetNames[index] || !Array.isArray(sheet.rows) || !Array.isArray(sheet.project_rows) || sheet.project_rows.length !== warehouses.length) throw invalid();
    const rows = sheet.rows.map((row: unknown): ReportCell[] => {
      if (!Array.isArray(row)) throw invalid();
      let previous = 0;
      return row.map((cell: unknown) => {
        if (!record(cell) || typeof cell.value !== 'string' || typeof cell.rowspan !== 'number' || !Number.isSafeInteger(cell.rowspan) || cell.rowspan < 1 || typeof cell.colspan !== 'number' || !Number.isSafeInteger(cell.colspan) || cell.colspan < 1 || typeof cell.column !== 'number' || !Number.isSafeInteger(cell.column) || cell.column <= previous) throw invalid();
        previous = cell.column;
        return { value: cell.value, rowspan: cell.rowspan, colspan: cell.colspan, column: cell.column };
      });
    });
    const project_rows = sheet.project_rows.map((group: unknown, index: number) => {
      if (!record(group) || typeof group.warehouse !== 'string' || group.warehouse !== warehouses[index] || typeof group.row !== 'number' || !Number.isSafeInteger(group.row) || group.row < 1 || group.row > rows.length) throw invalid();
      return { warehouse: group.warehouse, row: group.row };
    });
    if (new Set(project_rows.map(group => group.row)).size !== project_rows.length) throw invalid();
    return { name: sheet.name, rows, project_rows };
  });
  const summary=sheets[0]!,total=summary.rows[warehouses.length+5];
  if (!total || total[0]?.value!=='合计' || summary.project_rows.some((group,index)=>group.row!==index+6)
    || summary.rows.slice(warehouses.length+6).some(row=>row.length!==1||row[0]!.column!==1||row[0]!.colspan!==15)) throw invalid();
  return { ym, sheets };
}

function decimal(value: unknown): { value: bigint; places: number } | null {
  const text = String(value ?? '').trim(); if (!/^-?\d+(?:\.\d+)?$/.test(text)) return null;
  const [whole, fraction = ''] = text.replace(/^-/, '').split('.');
  return { value: (text.startsWith('-') ? -1n : 1n) * BigInt(whole + fraction), places: fraction.length };
}
const round = (value: bigint, divisor: bigint) => (value < 0n ? -1n : 1n) * (((value < 0n ? -value : value) * 2n + divisor) / (divisor * 2n));
const textMoney = (cents: bigint) => `${cents < 0n ? '-' : ''}${(cents < 0n ? -cents : cents) / 100n}.${((cents < 0n ? -cents : cents) % 100n).toString().padStart(2,'0')}`;
export function detailSum(values: unknown[]): string | null {
  const numbers = values.map(decimal).filter(n => n !== null); if (!numbers.length) return null;
  const places = Math.max(...numbers.map(n => n.places));
  return textMoney(round(numbers.reduce((sum,n) => sum + n.value * 10n ** BigInt(places - n.places),0n) * 100n,10n ** BigInt(places)));
}
export function detailNet(row: DetailRow): string | null {
  const amount = decimal(row.amount), tax = String(row.tax ?? '').trim(); if (!amount || !tax) return null;
  const ordinary = tax.includes('普票'); const match = tax.match(/^(?:专票\s*)?(\d+(?:\.\d+)?)\s*%(?:\s*专票?)?(?:[，,\s].*)?$/);
  if (!ordinary && (!match || Number(match[1]) > 100)) return null;
  const original = decimal(row.original);
  if (decimal(row.sourceNet) && original && amount.value * 10n ** BigInt(original.places) === original.value * 10n ** BigInt(amount.places) && tax === row.originalTax) return String(row.sourceNet);
  if (ordinary) return String(row.amount);
  const rate = decimal(match![1])!; const base = 100n * 10n ** BigInt(rate.places);
  return textMoney(round(amount.value * 100n * base, (base + rate.value) * 10n ** BigInt(amount.places)));
}
function detailText(value: unknown): string {
  return typeof value === 'string' || typeof value === 'number' ? String(value).trim() : '';
}

export function detailProblems(row: DetailRow, category: Category, month: string, keywords: string[]): string[] {
  const problems: string[] = [];
  const device = detailText(row.device);
  const plate = detailText(row.plate);
  if (!device) problems.push('设备名称');
  if (!decimal(row.amount)) problems.push('合价');
  if (detailNet(row) === null) problems.push('票种／税率');
  const plateRequired = !(category === 'monthly' && month < '2026-06') && !keywords.some(word => device.includes(word));
  if (plateRequired && (!plate || /^(无|无牌|场内|炮捶|加班.*|有加班)$/.test(plate))) problems.push('车牌');
  return problems;
}

export function editDetailRow(row: DetailRow, field: string, value: string, category: Category): DetailRow {
  const next = { ...row, [field]: value };
  const alias = ({ use: 'usage', vendor: 'lessor', memo: 'note' } as Record<string,string>)[field];
  if (alias) delete next[alias];
  const measure = category === 'zero' ? 'qty' : 'used';
  if ((field === 'rate' || field === measure) && /^\d+(?:\.\d{1,3})?$/.test(String(next[measure] ?? ''))) {
    const rate = decimal(next.rate), quantity = decimal(next[measure]);
    if (rate && quantity) next.amount = textMoney(round(rate.value * quantity.value * 100n, 10n ** BigInt(rate.places + quantity.places)));
  }
  if (['amount', 'rate', measure, 'tax'].includes(field)) delete next.net;
  return next;
}

export function mechanicalMoney(value: unknown): string {
  const text=detailSum([value]); return text === null ? '—' : text.replace(/\B(?=(\d{3})+(?!\d))/g,',');
}
