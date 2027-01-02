import * as v from 'valibot';
import { ApiError, cents, decimal, record, requestJson } from '@/shared/api/api';
import { body } from './notices-api';

const integer = v.pipe(v.number(), v.safeInteger());
const amount = v.pipe(v.string(), v.regex(/^-?\d+(?:\.\d{1,2})?$/));
const amounts = v.object({ settlement: v.nullable(amount), paid: amount });
const identity = { contract_id: integer, contract_no: v.string(), material_name: v.string() };

function contextSchema(date: string) {
  const warning = v.object({
    message: v.string(), payment_term: v.string(), max_days: v.pipe(v.number(), v.integer(), v.minValue(0)),
    pay_date: v.literal(date), invoice_side: v.picklist(['supplier','trade']),
    invoices: v.pipe(v.array(v.object({
      invoice_id: integer, invoice_date: v.string(), remind_through: v.nullable(v.string()),
    })), v.nonEmpty()),
  });
  const contract = v.object({
    ...identity, alloc_order: v.pipe(integer, v.minValue(0)), alloc_amount: v.nullable(amount),
    payment_term: v.string(), payment_method: v.string(), contract_amounts: amounts, term_warning: v.nullable(warning),
  });
  return v.object({
    notice_id: integer, default_pay_method: v.string(), default_pay_method_source: v.picklist(['plan','contract','fallback']),
    contract_id: v.optional(integer), contract_no: v.optional(v.string()), payment_term: v.optional(v.string()),
    contract_payment_method: v.optional(v.string()), contract_amounts: v.optional(amounts), term_warning: v.nullable(warning),
    contracts: v.optional(v.array(contract)), notice_paid: v.optional(amount), method_conflict: v.optional(v.boolean()),
    term_warnings: v.optional(v.array(v.object({ ...warning.entries, ...identity }))),
  });
}
export type PaymentContextRow = v.InferOutput<ReturnType<typeof contextSchema>>;
export interface PaymentContext { available: boolean; rows: PaymentContextRow[] }

export function termWarnings(row: PaymentContextRow) {
  return row.term_warnings?.length ? row.term_warnings : (row.term_warning ? [{ ...row.term_warning, contract_id: row.contract_id,
    contract_no: row.contract_no, material_name: undefined }] : []);
}

function waterfall(total: bigint, caps: bigint[]) {
  let remaining = total > 0n ? total : 0n;
  return caps.map((cap, i) => {
    const paid = i === caps.length - 1 || remaining < cap ? remaining : cap;
    remaining -= paid;
    return paid;
  });
}

export function settlementWarnings(rows: PaymentContextRow[], proposed: ReadonlyMap<number, string>) {
  type ContractAmounts = v.InferOutput<typeof amounts>;
  const contracts = new Map<number, { number: string; amounts: ContractAmounts; proposed: bigint }>();
  function add(id: number, number: string | undefined, amounts: ContractAmounts, value: bigint) {
    const contract = contracts.get(id);
    if (contract) contract.proposed += value;
    else contracts.set(id, { number: number || String(id), amounts, proposed: value });
  }
  for (const row of rows) {
    const amount = proposed.get(row.notice_id);
    if (amount === undefined) continue;
    const value = cents(amount);
    const proposedAmount = value > 0n ? value : 0n;
    if (row.contracts && row.contracts.length > 1) {
      const entries = [...row.contracts].sort((a,b) => a.alloc_order - b.alloc_order);
      const caps = entries.map(entry => cents(entry.alloc_amount!));
      const paid = cents(row.notice_paid ?? '0');
      const before = waterfall(paid, caps), after = waterfall(paid + proposedAmount, caps);
      entries.forEach((entry, i) => {
        const delta = after[i]! - before[i]!;
        if (delta > 0n) add(entry.contract_id, entry.contract_no, entry.contract_amounts, delta);
      });
    } else if (row.contract_id !== undefined && row.contract_amounts) {
      add(row.contract_id, row.contract_no, row.contract_amounts, proposedAmount);
    }
  }
  return Array.from(contracts).flatMap(([id, {number, amounts, proposed}]) => {
    const settlement = amounts.settlement ? cents(amounts.settlement) : 0n;
    const excess = cents(amounts.paid) + proposed - settlement;
    if (settlement !== 0n && excess <= 0n) return [];
    return [{ id, number, paid: amounts.paid, proposed: decimal(proposed),
      settlement: settlement === 0n ? null : amounts.settlement, excess: settlement === 0n ? null : decimal(excess) }];
  });
}
export async function readPaymentContext(ids: number[], date: string, methods: string[], signal?: AbortSignal): Promise<PaymentContext> {
  let value: unknown;
  try { value = await requestJson('/api/m03/payment-context', { method: 'POST', ...body({ ids, pay_date: date }), ...(signal ? { signal } : {}) }); }
  catch (error) { if (error instanceof ApiError && error.status === 404) return { available: false, rows: [] }; throw error; }
  const incomplete = () => new ApiError('合同账期读取不完整，请重试。');
  if (!record(value) || value.ok !== true || value.pay_date !== date || !v.is(v.array(contextSchema(date)), value.rows)) throw incomplete();
  const seen = new Set<number>();
  for (const row of value.rows) {
    if (!ids.includes(row.notice_id) || seen.has(row.notice_id) || !methods.includes(row.default_pay_method)) throw incomplete();
    seen.add(row.notice_id);
    if (row.contract_id !== undefined && (row.contract_no === undefined || row.payment_term === undefined || row.contract_payment_method === undefined)) throw incomplete();
    if (row.contract_id === undefined && (row.contract_amounts || row.term_warning)) throw incomplete();
    const entries = row.contracts;
    if (entries && entries.length > 1 && (entries.some(entry => !entry.alloc_amount || cents(entry.alloc_amount) <= 0n) ||
        new Set(entries.map(entry => entry.contract_id)).size !== entries.length ||
        new Set(entries.map(entry => entry.alloc_order)).size !== entries.length)) throw incomplete();
  }
  if (ids.some(id => !seen.has(id))) throw new ApiError('部分通知书已不在付款记录中，请关闭并重新勾选核对。');
  return { available: true, rows: value.rows };
}
