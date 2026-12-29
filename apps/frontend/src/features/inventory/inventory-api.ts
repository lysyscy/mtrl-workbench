import { ApiError, assertAmountText, body, cents, confirmWrite, decimal, record, requestJson } from '@/shared/api/api';
import { timeMatches } from '@/shared/api/business-time';
import type { QueryClient } from '@tanstack/react-query';

export const fields = [
  ['doc_no','单据编号','text'],['seq','序号','text'],['material','物料','text'],['material_property','物料性质','enum'],
  ['spec','规格','text'],['unit','单位','enum'],['qty','数量','num'],['price_excl','不含税单价','num'],
  ['price_incl','含税单价','num'],['amount','原始金额','num'],['adj_amount','调整后金额','num'],['tax_total','价税合计','num'],
  ['biz_type','业务类型','enum'],['vendor','供应商 / 班组','text'],['doc_date','单据日期','text'],
  ['warehouse','仓库','enum'],['wbs_name','wbs 名称','text'],['cbs_name','cbs 名称','text'],
] as const;
export type Field = typeof fields[number][0];
export const numericFields = ['qty','price_excl','price_incl','amount','tax_total'] as const;
export type NumericField = typeof numericFields[number];
export type InventoryValues = Record<NumericField | 'material_property',string>;
export type CalculationBasis = Record<'amount'|'tax_total','unchanged'|'price'|'amount'>;
export type InventoryRow = Record<Field,string> & { id:number; ym:string; direction:string; project_full_name:string; adjusted:boolean; missing_in_i8:boolean; original_values:InventoryValues; edit_token:string; adjusted_values?:Partial<InventoryValues> };
export interface Adjustment { id:number; row_id:number; before_amount:string; amount:string; remark:string; operator:string; changed_at:string; values:Partial<InventoryValues>; before_values:Partial<InventoryValues>|null }
export interface Inventory { rows:InventoryRow[]; adjustments:Adjustment[]; projects:string[]; materialProperties:string[] }
const invalid = () => new ApiError('库存读取不完整，请重读。');
function numeric(value:unknown):string {
  if (typeof value !== 'number' && typeof value !== 'string') throw invalid();
  const text = String(value); assertAmountText(text); return text;
}
function readValues(value:unknown,partial=false):Partial<InventoryValues> {
  if(!record(value)) throw invalid();
  const result:Partial<InventoryValues>={};
  for(const key of [...numericFields,'material_property'] as const) {
    if(partial && value[key]===undefined) continue;
    if(key==='material_property') {if(typeof value[key]!=='string') throw invalid();result[key]=value[key];}
    else result[key]=numeric(value[key]);
  }
  return result;
}
export function effectiveValues(row:InventoryRow,adjustment?:Adjustment):InventoryValues {return {...row.original_values,...(adjustment?.values ?? row.adjusted_values)};}
export function readInventory(value:unknown):Inventory {
  if (!record(value) || !Array.isArray(value.rows) || !Array.isArray(value.adjustments) || !Array.isArray(value.projects) || !value.projects.every(p => typeof p === 'string') || !Array.isArray(value.material_properties) || !value.material_properties.every(p=>typeof p==='string')) throw invalid();
  const rows = value.rows.map((row:unknown) => {
    if (!record(row) || !Number.isSafeInteger(row.id) || typeof row.ym !== 'string' || typeof row.project_full_name !== 'string' || typeof row.adjusted !== 'boolean') throw invalid();
    if(typeof row.direction!=='string' || typeof row.edit_token!=='string') throw invalid();
    if(row.missing_in_i8 !== undefined && typeof row.missing_in_i8 !== 'boolean') throw invalid();
    const result = {...row,missing_in_i8:row.missing_in_i8 === true,original_values:readValues(row.original_values),...(row.adjusted_values ? {adjusted_values:readValues(row.adjusted_values,true)} : {})} as InventoryRow;
    for (const [key,,type] of fields) {
      if (key === 'adj_amount' && row[key] == null) result[key] = '';
      else if (type === 'num') result[key] = numeric(row[key]);
      else if (typeof row[key] !== 'string') throw invalid();
    }
    return result;
  });
  const adjustments = value.adjustments.map((a:unknown) => {
    if (!record(a) || typeof a.id !== 'number' || !Number.isSafeInteger(a.id) || typeof a.row_id !== 'number' || !Number.isSafeInteger(a.row_id) ||
      typeof a.remark !== 'string' || typeof a.operator !== 'string' || typeof a.changed_at !== 'string') throw invalid();
    return { ...a, id: a.id, row_id: a.row_id, remark: a.remark, operator: a.operator, changed_at: a.changed_at,
      before_amount: numeric(a.before_amount), amount: numeric(a.amount), values: readValues(a.values, true),
      before_values: a.before_values === null ? null : readValues(a.before_values, true) } satisfies Adjustment;
  });
  const rowIds = new Set(rows.map(r => r.id));
  if (rowIds.size !== rows.length) throw invalid();
  const adjustmentRowIds = new Set(adjustments.map(a => a.row_id));
  if (adjustmentRowIds.size !== adjustments.length || rows.some(r => r.adjusted !== adjustmentRowIds.has(r.id))) throw invalid();
  return {rows,adjustments,projects:value.projects as string[],materialProperties:value.material_properties as string[]};
}
export async function getInventory(period?: string, signal?: AbortSignal) {
  const scope = period && period !== '全部' && period !== 'all' ? `?period=${encodeURIComponent(period)}` : '';
  return readInventory(await requestJson(`/api/m08/inventory${scope}`, signal ? {signal} : {}));
}
export function inventoryQuery(period: string, row?: InventoryRow | null) {
  const scope = row && !timeMatches(period, row.ym + '-01') ? row.ym : period;
  return {queryKey: ['inventory', scope || 'all'], queryFn: ({signal}: {signal: AbortSignal}) => getInventory(scope, signal)};
}

export async function reloadInventory(client: QueryClient, period: string, row?: InventoryRow) {
  await client.cancelQueries({queryKey: ['inventory']});
  await client.invalidateQueries({refetchType: 'none'});
  const list = inventoryQuery(period), source = inventoryQuery(period, row);
  const current = client.fetchQuery(list);
  if (list.queryKey[1] === source.queryKey[1]) return current;
  const [, original] = await Promise.all([current, client.fetchQuery(source)]);
  return original;
}

export function inventoryAdjustment(data: Inventory | undefined, id: number) {
  const row = data?.rows.find(r => r.id === id);
  return {row, adjustment: data?.adjustments.find(a => a.row_id === id), missing: data !== undefined && !row};
}
export function coarseRows(rows:InventoryRow[], period:string, warehouses:string[], direction:string, adjusted:boolean, missingOnly=false) {
  if ((!period || period === '全部') && !warehouses.length && direction === '全部' && !adjusted && !missingOnly) return rows;
  return rows.filter(r => timeMatches(period,`${r.ym}-01`) && (!warehouses.length || warehouses.includes(r.warehouse)) && (direction === '全部' || direction === r.direction) && (!adjusted || r.adjusted) && (!missingOnly || r.missing_in_i8));
}
export function sumRows(rows:InventoryRow[], key:'qty'|'amount'|'adj_amount'|'tax_total') {
  let sum: bigint | undefined;
  for (const row of rows) {
    const value = row[key];
    if (value) sum = (sum ?? 0n) + cents(value);
  }
  return sum === undefined ? '' : decimal(sum);
}
export async function adjustInventory(rowId:number, values:InventoryValues, basis:CalculationBasis, remark:string, expected:string, clear:boolean,signal:AbortSignal) {
  const value = await requestJson(`/api/m08/adjust${clear ? '/clear' : ''}`, {method:'POST',signal,...body(clear ? {row_id:rowId,expected} : {row_id:rowId,values,basis,remark,expected})});
  confirmWrite(record(value) && value.ok === true && value.row_id === rowId, '操作回执未确认，请重读核对，勿重复提交。');
}
