import * as v from 'valibot';
import { ApiError, body, confirmWrite, record, requestJson } from '@/shared/api/api';

const moneyText = (value: unknown): value is string => typeof value === 'string' && /^-?\d+(?:\.\d{1,2})?$/.test(value);

export async function feeWrite(action: string, payload: unknown, signal: AbortSignal) {
  const data = await requestJson(`/api/m09/fee/${action}`, { method: 'POST', signal, ...body(payload) });
  if (record(data) && data.ok === false && data.kind === 'err') throw new ApiError(typeof data.message === 'string' ? data.message : '保存失败。', 400);
  confirmWrite(record(data) && data.ok === true && data.kind === 'ok', '保存回执未确认，请重读核对，勿重复提交。');
  return record(data) && typeof data.row_id === 'number' && Number.isSafeInteger(data.row_id) && data.row_id > 0 ? data.row_id : null;
}

export interface FeeYearRow { item: string; business_key?: string; item_id?: number; manual: boolean; prior: string | null; months: (string | null)[]; total: string; periods: string[] }
export interface FeeYearRecord { ym: string; id: number; index: number; item: string; amount: string }
export interface FeeYearData { auto_name: string; records: FeeYearRecord[]; year: string; project: string; project_display: string; can_edit: boolean; rows: FeeYearRow[]; prior: string; months: string[]; total: string }
const moneySchema = v.custom<string>(moneyText);
const feeYear = v.looseObject({
  year: v.string(), project: v.string(), project_display: v.string(), can_edit: v.boolean(), auto_name: v.string(),
  prior: moneySchema, months: v.pipe(v.array(moneySchema), v.length(12)), total: moneySchema,
  records: v.array(v.looseObject({
    ym: v.string(), id: v.pipe(v.number(), v.safeInteger(), v.minValue(1)),
    index: v.pipe(v.number(), v.safeInteger(), v.minValue(0)), item: v.string(), amount: moneySchema,
  })),
  rows: v.array(v.looseObject({
    item: v.string(), business_key: v.exactOptional(v.string()), item_id: v.exactOptional(v.number()), manual: v.boolean(),
    prior: v.nullable(moneySchema), months: v.pipe(v.array(v.nullable(moneySchema)), v.length(12)),
    total: moneySchema, periods: v.array(v.string()),
  })),
});
export async function getFeeYear(year: string, project: string, signal?: AbortSignal): Promise<FeeYearData> {
  const data = await requestJson(`/api/m09/fee/year?${new URLSearchParams({ year, pj: project })}`, signal ? { signal } : {});
  if (!v.is(feeYear, data) || data.year !== year || project && data.project !== project ||
    !data.records.every(r => new RegExp(`^${year}-(0[1-9]|1[0-2])$`).test(r.ym)) ||
    new Set(data.records.map(r => r.id)).size !== data.records.length ||
    !data.rows.every(r => (!r.manual || r.item_id !== undefined && Number.isSafeInteger(r.item_id) && r.item_id > 0) &&
      r.periods.every(ym => /^\d{4}-(0[1-9]|1[0-2])$/.test(ym) && ym <= `${year}-12`)) ||
    new Set(data.rows.map(r => r.business_key ?? r.item)).size !== data.rows.length) throw new ApiError('费用年度数据读取不完整，请重读。');
  return data;
}
