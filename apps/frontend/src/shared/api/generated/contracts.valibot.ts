import * as v from 'valibot';
import type {
  JcDetailResponse,
  JcListResponse,
  MechScreenResponse,
  NoticeAmountActionResponse,
  NoticeBatchPayResponse,
  NoticeCategoryActionResponse,
  NoticeListResponse,
  NoticePaymentPreviewResponse,
  OilLedgerResponse,
  OilOpeningsResponse,
  OilReconciliationResponse,
  ProcMaterialSaveResponse,
  ProcMechCellSaveResponse,
} from './contracts.types';

/** 两位小数金额字符串正则（与后端 core/schema_types.py MONEY_PATTERN 保持同源）。 */
export const MONEY_STR_PATTERN = /^-?\d+\.\d{2}$/;

/** 严格两位小数金额字符串：100% 拒绝数字类型（如 123.45）与非法格式。 */
export const moneyStrSchema = v.pipe(
  v.string(),
  v.regex(MONEY_STR_PATTERN, '金额必须为两位小数字符串（如 123.45）'),
);

/** 可空金额字符串：保留 null，绝不补 '0.00'。 */
export const nullableMoneyStrSchema = v.nullable(moneyStrSchema);

/** 可选且可空金额字符串：保留 null/undefined，绝不补 '0.00'。 */
export const optionalNullableMoneyStrSchema = v.optional(nullableMoneyStrSchema);

export const noticeItemSchema = v.looseObject({
  notice_id: v.number(),
  doc_date: v.string(),
  bill_no: v.string(),
  project_display: v.string(),
  project_name: v.string(),
  ownership_id: v.optional(v.nullable(v.number())),
  category: v.string(),
  category_label: v.string(),
  bill_name: v.string(),
  biz_type: v.string(),
  payee: v.string(),
  jc_supplier: v.string(),
  input_by: v.string(),
  amount_approved_text: v.string(),
  pay_amount_text: v.string(),
  amount_paid_text: v.string(),
  stat_settle_text: v.string(),
  stat_paid_text: v.string(),
  approve_status: v.string(),
  pay_status: v.string(),
  pay_block_reason: v.string(),
  is_excluded: v.boolean(),
  exclude_source: v.string(),
  exclude_rule_hint: v.string(),
  jc_contract_warning: v.string(),
  is_revoked: v.boolean(),
  is_manual: v.boolean(),
  edited_fields: v.array(v.string()),
  amount_approved: moneyStrSchema,
  amount_paid: moneyStrSchema,
  pay_amount: moneyStrSchema,
  stat_settle: moneyStrSchema,
  stat_paid: moneyStrSchema,
  planned_pay_method: v.string(),
  has_effective_flow: v.boolean(),
  has_any_flow: v.boolean(),
  has_link: v.boolean(),
  is_overpaid: v.boolean(),
});

export const noticeListFiltersSchema = v.looseObject({
  period: v.string(),
  project_ids: v.array(v.string()),
  category: v.string(),
  approve_status: v.string(),
  pay_status: v.string(),
});

export const noticeListCountersSchema = v.looseObject({
  shown: v.number(),
  effective: v.number(),
  excluded: v.number(),
  revoked: v.number(),
  excluded_by: v.record(v.string(), v.number()),
  text: v.string(),
});

export const noticeListResponseSchema = v.looseObject({
  filters: noticeListFiltersSchema,
  counters: noticeListCountersSchema,
  payment_methods: v.array(v.string()),
  items: v.array(noticeItemSchema),
});

export const noticePaymentPreviewResponseSchema = v.looseObject({
  items: v.array(noticeItemSchema),
  payment_methods: v.array(v.string()),
});

export const noticeCategoryActionResponseSchema = v.looseObject({
  ok: v.boolean(),
  changed: v.array(v.number()),
  category: v.optional(v.nullable(v.string())),
  message: v.string(),
  warning: v.optional(v.nullable(v.string())),
});

export const noticeAmountActionResponseSchema = v.looseObject({
  ok: v.boolean(),
  changed: v.boolean(),
  notice_id: v.optional(v.nullable(v.number())),
  field: v.optional(v.nullable(v.string())),
  label: v.optional(v.nullable(v.string())),
  before: optionalNullableMoneyStrSchema,
  after: optionalNullableMoneyStrSchema,
  message: v.string(),
});

export const noticeBatchPayFlowSchema = v.looseObject({
  flow_no: v.string(),
  notice_id: v.number(),
  amount: moneyStrSchema,
  pay_date: v.string(),
  pay_method: v.string(),
  remark: v.string(),
});

export const noticeBatchPayResponseSchema = v.looseObject({
  ok: v.boolean(),
  created: v.array(v.number()),
  count: v.optional(v.nullable(v.number())),
  flows: v.optional(v.nullable(v.array(noticeBatchPayFlowSchema))),
  message: v.string(),
});

export const jcContractRowSchema = v.looseObject({
  id: v.number(),
  project_seq: v.optional(v.nullable(v.union([v.number(), v.string()]))),
  date: v.optional(v.string()),
  material: v.optional(v.string()),
  contract_no: v.optional(v.string()),
  approve_status: v.optional(v.string()),
  supplier: v.optional(v.string()),
  contract_amt: optionalNullableMoneyStrSchema,
  inv_sum: optionalNullableMoneyStrSchema,
  trade_co: v.optional(v.nullable(v.string())),
  trade_contract_amt: optionalNullableMoneyStrSchema,
  trade_inv_sum: optionalNullableMoneyStrSchema,
  settle: optionalNullableMoneyStrSchema,
  pay_sum: optionalNullableMoneyStrSchema,
  debt: optionalNullableMoneyStrSchema,
  payment_term: v.optional(v.string()),
  payment_method: v.optional(v.string()),
  remark: v.optional(v.string()),
  tag: v.optional(v.string()),
  arch: v.optional(v.string()),
  arch_no: v.optional(v.string()),
  ret_date: v.optional(v.string()),
});

export const jcListResponseSchema = v.looseObject({
  rows: v.array(jcContractRowSchema),
  count: v.number(),
  totals: v.record(v.string(), nullableMoneyStrSchema),
  columns: v.array(v.record(v.string(), v.unknown())),
  sum_keys: v.array(v.string()),
  projects: v.array(v.record(v.string(), v.unknown())),
  tags: v.array(v.string()),
  payment_methods: v.array(v.string()),
  fetch_default_since: v.string(),
});

export const jcInvoiceItemSchema = v.looseObject({
  id: v.number(),
  date: v.optional(v.string()),
  amount: optionalNullableMoneyStrSchema,
});

export const jcPaymentItemSchema = v.looseObject({
  id: v.optional(v.nullable(v.number())),
  date: v.optional(v.string()),
  amount: optionalNullableMoneyStrSchema,
  source: v.optional(v.string()),
});

export const jcDetailDataSchema = v.looseObject({
  id: v.number(),
  contract_amt: optionalNullableMoneyStrSchema,
  inv_sum: optionalNullableMoneyStrSchema,
  trade_contract_amt: optionalNullableMoneyStrSchema,
  trade_inv_sum: optionalNullableMoneyStrSchema,
  settle: optionalNullableMoneyStrSchema,
  pay_sum: optionalNullableMoneyStrSchema,
  debt: optionalNullableMoneyStrSchema,
  supplier_invoices: v.array(jcInvoiceItemSchema),
  trade_invoices: v.array(jcInvoiceItemSchema),
  payments: v.array(jcPaymentItemSchema),
  payment_display_rows: v.array(jcPaymentItemSchema),
});

export const jcDetailResponseSchema = v.looseObject({
  ok: v.boolean(),
  kind: v.string(),
  message: v.string(),
  data: v.optional(v.nullable(jcDetailDataSchema)),
});

export const mechScreenResponseSchema = v.looseObject({
  mech: v.record(v.string(), v.record(v.string(), v.array(v.nullable(v.number())))),
  count: v.number(),
  columns: v.array(v.string()),
  sections: v.record(v.string(), v.record(v.string(), v.unknown())),
  sources: v.record(v.string(), v.record(v.string(), v.unknown())),
  effective_signatures: v.record(v.string(), v.record(v.string(), v.string())),
  detail_signatures: v.record(v.string(), v.record(v.string(), v.string())),
  effective_values: v.record(v.string(), v.record(v.string(), v.record(v.string(), nullableMoneyStrSchema))),
  mech_0_source: v.record(v.string(), v.record(v.string(), v.unknown())),
  manual_months: v.record(v.string(), v.array(v.string())),
});

export const procMaterialSaveResponseSchema = v.looseObject({
  ok: v.boolean(),
  warehouse: v.string(),
  ym: v.string(),
  column: v.string(),
});

export const procMechCellSaveResponseSchema = v.looseObject({
  ok: v.boolean(),
  ym: v.string(),
  warehouse: v.string(),
  columns: v.array(v.string()),
  message: v.string(),
});

export const oilLedgerEntrySchema = v.looseObject({
  id: v.number(),
  request_id: v.optional(v.nullable(v.string())),
  kind: v.string(),
  account_id: v.number(),
  project_id: v.number(),
  card_id: v.optional(v.nullable(v.number())),
  date_text: v.string(),
  entry_date: v.optional(v.nullable(v.string())),
  amount: moneyStrSchema,
  remark: v.string(),
  related_entry_id: v.optional(v.nullable(v.number())),
  transfer_id: v.optional(v.nullable(v.string())),
  version: v.string(),
});

export const oilLedgerResponseSchema = v.looseObject({
  entries: v.array(oilLedgerEntrySchema),
  total_amount: moneyStrSchema,
});

export const oilOpeningRowSchema = v.looseObject({
  id: v.number(),
  project_id: v.number(),
  account_id: v.number(),
  date_text: v.string(),
  cutoff_ym: v.string(),
  amount: moneyStrSchema,
  remark: v.string(),
  source_note: v.string(),
});

export const oilOpeningsResponseSchema = v.looseObject({
  rows: v.array(oilOpeningRowSchema),
  total_amount: moneyStrSchema,
});

export const oilReconciliationRowSchema = v.looseObject({
  account_id: v.number(),
  project_id: v.number(),
  card_id: v.optional(v.nullable(v.number())),
  primary_card_id: v.optional(v.nullable(v.number())),
  current: v.boolean(),
  recharge_amount: moneyStrSchema,
  opening_amount: moneyStrSchema,
  total_amount: moneyStrSchema,
  invoiced_amount: moneyStrSchema,
  difference_amount: moneyStrSchema,
});

export const oilReconciliationResponseSchema = v.looseObject({
  rows: v.array(oilReconciliationRowSchema),
  total_amount: moneyStrSchema,
  invoiced_amount: moneyStrSchema,
  difference_amount: moneyStrSchema,
});

type AssertAssignable<T, U extends T> = [T, U];
export type ContractSchemaAlignmentChecks = [
  AssertAssignable<NoticeListResponse, v.InferOutput<typeof noticeListResponseSchema>>,
  AssertAssignable<NoticePaymentPreviewResponse, v.InferOutput<typeof noticePaymentPreviewResponseSchema>>,
  AssertAssignable<NoticeCategoryActionResponse, v.InferOutput<typeof noticeCategoryActionResponseSchema>>,
  AssertAssignable<NoticeAmountActionResponse, v.InferOutput<typeof noticeAmountActionResponseSchema>>,
  AssertAssignable<NoticeBatchPayResponse, v.InferOutput<typeof noticeBatchPayResponseSchema>>,
  AssertAssignable<JcListResponse, v.InferOutput<typeof jcListResponseSchema>>,
  AssertAssignable<JcDetailResponse, v.InferOutput<typeof jcDetailResponseSchema>>,
  AssertAssignable<MechScreenResponse, v.InferOutput<typeof mechScreenResponseSchema>>,
  AssertAssignable<ProcMaterialSaveResponse, v.InferOutput<typeof procMaterialSaveResponseSchema>>,
  AssertAssignable<ProcMechCellSaveResponse, v.InferOutput<typeof procMechCellSaveResponseSchema>>,
  AssertAssignable<OilLedgerResponse, v.InferOutput<typeof oilLedgerResponseSchema>>,
  AssertAssignable<OilOpeningsResponse, v.InferOutput<typeof oilOpeningsResponseSchema>>,
  AssertAssignable<OilReconciliationResponse, v.InferOutput<typeof oilReconciliationResponseSchema>>,
];
