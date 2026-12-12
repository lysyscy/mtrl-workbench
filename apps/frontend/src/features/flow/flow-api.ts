import * as v from 'valibot';
import { ApiError, assertAmountText, record, requestJson } from '@/shared/api/api';
import { timeRange } from '@/shared/api/business-time';
const nonArrayObject = v.custom<object>(record);
const positiveId = v.pipe(v.number(), v.safeInteger(), v.minValue(1));
const flowSchema = v.object({
  id: positiveId, notice_id: v.nullable(positiveId), project_id: v.nullable(positiveId),
  flow_no: v.string(), doc_no: v.string(), doc_date: v.string(), bill_name: v.string(),
  project_key: v.string(), project_display: v.string(), payee: v.string(), category_label: v.string(),
  amount_approved: v.nullable(v.string()), pay_date: v.string(), amount: v.string(),
  pay_method: v.string(), remark: v.string(), created_by: v.string(),
  status: v.picklist(['effective', 'revoked']), status_label: v.string(), revoke_reason: v.string(),
});
export type Flow = v.InferOutput<typeof flowSchema>;
const flowRows = v.array(v.custom<Flow>(row => record(row) && v.is(flowSchema, row)));
const count = v.pipe(v.number(), v.safeInteger(), v.minValue(0));
const barSchema = v.intersect([v.object({ key: v.string(), label: v.string(), amount: v.string() }), nonArrayObject]);
const statsSchema = v.intersect([v.object({
  granularity: v.picklist(['week', 'month']), buckets: v.array(v.string()), right: v.array(v.string()), counts: v.array(count),
  selected: v.intersect([v.object({ bucket: v.string(), projects: v.array(barSchema), total: v.string(), count }), nonArrayObject]),
}), nonArrayObject]);
const debtSchema = v.intersect([v.object({ by_project_category: v.array(v.intersect([
  v.object({ project_id: v.nullable(positiveId), project: v.string(), jc: v.string(), material: v.string(), mech: v.string() }), nonArrayObject,
])) }), nonArrayObject]);
const debtCategory = v.picklist(['jc', 'material', 'mechanical']);
export type DebtCategory = v.InferOutput<typeof debtCategory>;
const supplierDebtSchema = v.object({
  items: v.array(v.object({ supplier: v.string(), amount: v.string(), is_opening: v.boolean() })),
  total_debt: v.string(),
  hidden_zero_count: count,
});
export type PaymentBar = v.InferOutput<typeof barSchema>;
export type PaymentStats = v.InferOutput<typeof statsSchema>;
export function readPaymentStats(value: unknown): PaymentStats {
  const invalid = () => new ApiError('付款统计读取不完整，请重试。');
  if (!v.is(statsSchema, value) || value.buckets.length !== value.right.length || value.buckets.length !== value.counts.length) throw invalid();
  for (const bucket of [...value.buckets, value.selected.bucket]) {
    if (!(value.granularity === 'month' ? /^\d{4}-\d{2}$/ : /^\d{4}-\d{2}-\d{2}$/).test(bucket)) throw invalid();
    try { timeRange(bucket); } catch { throw invalid(); }
  }
  for (const amount of [...value.right, value.selected.total, ...value.selected.projects.map(row => row.amount)]) assertAmountText(amount);
  return value;
}
export function readDebt(value: unknown) {
  if (!v.is(debtSchema, value)) throw new ApiError('欠款读取不完整，请重试。');
  for (const row of value.by_project_category) for (const amount of [row.jc, row.material, row.mech]) assertAmountText(amount);
  return value.by_project_category;
}

export async function loadSupplierDebt({ category, projectId, signal }: {
  category: DebtCategory; projectId: number | null | undefined; signal: AbortSignal;
}) {
  const params = new URLSearchParams({ category });
  if (projectId !== undefined) params.set('project_id', String(projectId ?? 0));
  const result = v.safeParse(supplierDebtSchema, await requestJson(`/api/m05/debt/suppliers?${params}`, { signal }));
  if (!result.success) throw new ApiError('供应商欠款读取不完整，请重试。');
  for (const { amount } of result.output.items) assertAmountText(amount);
  assertAmountText(result.output.total_debt);
  return result.output;
}
export async function loadFlows(signal?: AbortSignal, noticeId?: number): Promise<Flow[]> {
  const path = noticeId === undefined ? '/api/m05/flows?year_month=' : `/api/m05/flows?notice_id=${encodeURIComponent(String(noticeId))}`;
  const data = await requestJson(path, { signal: signal ?? null });
  if (!record(data) || !v.is(flowRows, data.rows)) throw new ApiError('付款流水读取不完整，请重试。');
  return data.rows.map(row => {
    assertAmountText(row.amount);
    if (row.amount_approved !== null) assertAmountText(row.amount_approved);
    return row;
  });
}
