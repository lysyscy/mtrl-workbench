import { ApiError, assertAmountText, cents, decimal, money, record, requestJson } from '@/shared/api/api';
import { body } from '@/shared/api/api';
import { is, picklist } from 'valibot';
import type { InferOutput } from 'valibot';

export const categories = ['主辅材','工具','劳保','周转材料','临时设施'];
export const mechLabels = ['租分公司设备','内租设备','外租零租含税','外租包月含税','外租零租不含税','外租包月不含税'];
export const mechKeys = mechLabels.map((_, i) => `mech_${i}`);
export const companyRentalColumn = 'mech_0';
export const materialKeys = ['in','out'].flatMap(direction => categories.map(name => `${direction}_${name}`));
export const dataKeys = [...materialKeys,...mechKeys];
export interface HoverSumGroup { key:'in'|'out'|'mech_tax'|'mech_net'; label:string; fields:readonly string[] }
export const hoverSumGroups:readonly HoverSumGroup[] = [
  { key:'in', label:'入库合计', fields:categories.map(name => `in_${name}`) },
  { key:'out', label:'出库合计', fields:categories.map(name => `out_${name}`) },
  { key:'mech_tax', label:'零租+包月（含税）', fields:['mech_2','mech_3'] },
  { key:'mech_net', label:'零租+包月（不含税）', fields:['mech_4','mech_5'] },
];
const hoverGroupByField = new Map(hoverSumGroups.flatMap(group => group.fields.map(field => [field, group] as const)));
export interface HoverGroupSummary { key:HoverSumGroup['key']; label:string; ym:string; total:string|null }
export function hoverGroupSummary(row:ProcessRow,field:string):HoverGroupSummary|null {
  const group = hoverGroupByField.get(field);
  if (!group) return null;
  let sum = 0n, hasValue = false;
  for (const key of group.fields) {
    const raw = row[key];
    if (raw == null || !raw.trim()) continue;
    sum += cents(raw);
    hasValue = true;
  }
  return { key:group.key, label:group.label, ym:row.ym, total:hasValue ? money(decimal(sum)) : null };
}
export const tabLabels = ['表① 原始表','表② 调整后表','差异表'];
export type Amounts = Record<string,string|null>;
const companyRentalSource = picklist(['unlinked', 'history', 'equipment', 'unopened', 'unconfirmed']);
export type ProcessRow = Amounts & { ym:string; materialEditable:string; mech_0_source:InferOutput<typeof companyRentalSource>|null };
export interface Difference { id:number; doc_no:string; seq:string; material:string; warehouse:string; before:string|null; after:string|null; delta:string|null; remark:string; changes?:string; operator:string; at:string }
export interface Matrix { raw:ProcessRow[]; adjusted:ProcessRow[]; totals:{raw:Amounts;adjusted:Amounts}; segments:{raw:{name:string;total:string|null}[];adjusted:{name:string;total:string|null}[]}; diffs:Difference[]; diff_totals:Amounts }
export interface Confirmation { confirmed:true; effective_signature:string; detail_signature:string }
export interface ProcessData { effectiveValues:Record<string,Record<string,Amounts>>; manualMonths:Record<string,Set<string>>; detailSignatures:Record<string,Record<string,string>>; projects:string[]; matrices:Record<string,Matrix>; sources:Record<string,Record<string,Record<string,{mode:string}>>>; signatures:Record<string,Record<string,string>> }
const invalid = () => new ApiError('过程资料读取不完整，请重读。');
function amount(value:unknown):string|null {
  if (value === null) return null;
  if (typeof value !== 'string' && typeof value !== 'number') throw invalid();
  const text=String(value); assertAmountText(text); return text;
}
function amounts(value:unknown,keys=dataKeys):Amounts {
  if(!record(value)) throw invalid();
  return Object.fromEntries(keys.map(key => [key,amount(value[key])]));
}
function rows(value:unknown):ProcessRow[] {
  if(!Array.isArray(value)) throw invalid();
  const result=value.map(row => {
    if(!record(row) || typeof row.ym !== 'string' || !/^\d{4}-(0[1-9]|1[0-2])$/.test(row.ym)) throw invalid();
    if(typeof row.material_editable !== 'boolean' || !is(companyRentalSource, row.mech_0_source)) throw invalid();
    return {...amounts(row),ym:row.ym,materialEditable:row.material_editable?'yes':'no',mech_0_source:row.mech_0_source};
  });
  if(new Set(result.map(r=>r.ym)).size!==result.length) throw invalid();
  return result;
}
export function readProcess(value:unknown,mechanical:unknown):ProcessData {
  if(!record(value) || value.ok!==true || !Array.isArray(value.projects) || !value.projects.every(p=>typeof p==='string') || !record(value.matrices) || !record(mechanical) || !record(mechanical.sources) || !record(mechanical.effective_signatures) || !record(mechanical.detail_signatures) || !record(mechanical.effective_values)) throw invalid();
  const matrices:Record<string,Matrix>={};
  for(const warehouse of value.projects as string[]) {
    const m=value.matrices[warehouse];
    if(!record(m) || !record(m.totals) || !record(m.segments) || !Array.isArray(m.diffs)) throw invalid();
    const raw=rows(m.raw),adjusted=rows(m.adjusted);
    if(raw.length!==adjusted.length || raw.some((r,i)=>r.ym!==adjusted[i]?.ym)) throw invalid();
    function segments(value:unknown) {
      if(!Array.isArray(value) || value.length!==4) throw invalid();
      return value.map(s=>{if(!record(s) || typeof s.name!=='string') throw invalid();return {name:s.name,total:amount(s.total)};});
    }
    const diffs=m.diffs.map((d:unknown):Difference=>{
      if(!record(d) || typeof d.id!=='number' || !Number.isSafeInteger(d.id) || typeof d.doc_no !== 'string' || typeof d.material !== 'string' ||
        typeof d.warehouse !== 'string' || typeof d.remark !== 'string' || typeof d.operator !== 'string' || typeof d.at !== 'string' ||
        !(typeof d.seq === 'string' || typeof d.seq === 'number') ||
        !(d.changes === undefined || typeof d.changes === 'string')) throw invalid();
      return { ...d, id: d.id, doc_no: d.doc_no, seq: String(d.seq), material: d.material, warehouse: d.warehouse,
        before: amount(d.before), after: amount(d.after), delta: amount(d.delta), remark: d.remark,
        ...(d.changes === undefined ? {} : { changes: d.changes }), operator: d.operator, at: d.at };
    });
    matrices[warehouse]={raw,adjusted,totals:{raw:amounts(m.totals.raw),adjusted:amounts(m.totals.adjusted)},segments:{raw:segments(m.segments.raw),adjusted:segments(m.segments.adjusted)},diffs,diff_totals:amounts(m.diff_totals,['before','after','delta'])};
  }
  for(const [warehouse,months] of Object.entries(mechanical.sources)) {
    if(!record(months)) throw invalid();
    for(const [ym,columns] of Object.entries(months)) {
      if(!record(columns)) throw invalid();
      for(const key of mechKeys) if(!record(columns[key]) || typeof columns[key].mode!=='string') throw invalid();
      const signatures=mechanical.effective_signatures[warehouse];
      if(!record(signatures) || typeof signatures[ym]!=='string') throw invalid();
      const effective=mechanical.effective_values[warehouse];
      if(!record(effective)) throw invalid();
      amounts(effective[ym],mechKeys);
    }
  }
  for(const [warehouse,months] of Object.entries(mechanical.detail_signatures)) {
    if(!record(months)) throw invalid();
    for(const [ym,signature] of Object.entries(months)) {
      if(typeof signature!=='string' || !record(mechanical.effective_signatures[warehouse]) || typeof mechanical.effective_signatures[warehouse][ym]!=='string') throw invalid();
    }
  }
  if (!record(mechanical.manual_months)) throw invalid();
  const manualMonths: ProcessData['manualMonths'] = {};
  for (const [warehouse, months] of Object.entries(mechanical.manual_months)) {
    if (!Array.isArray(months) || !months.every((ym: unknown) => typeof ym === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(ym))) throw invalid();
    manualMonths[warehouse] = new Set(months);
  }
  return {manualMonths,effectiveValues:mechanical.effective_values as ProcessData['effectiveValues'],detailSignatures:mechanical.detail_signatures as ProcessData['detailSignatures'],projects:value.projects as string[],matrices,sources:mechanical.sources as ProcessData['sources'],signatures:mechanical.effective_signatures as ProcessData['signatures']};
}
export async function getProcess(signal?:AbortSignal) {
  const init=signal ? {signal} : {};
  const [matrix,mechanical]=await Promise.all([requestJson('/api/m06/matrix',init),requestJson('/api/m06/mech-screen',init)]);
  return readProcess(matrix,mechanical);
}
export async function saveProcess(warehouse:string,ym:string,column:string,value:string,expected:string|null,signal:AbortSignal,confirmation?:Confirmation) {
  if (column === companyRentalColumn) throw new ApiError('租分公司设备金额为只读。');
  const material=materialKeys.includes(column);
  const result=await requestJson(material?'/api/m06/material':'/api/m06/mech-cell',{method:'POST',signal,...body(material?{warehouse,ym,column,value,expected}:{warehouse,ym,values:{[column]:value},...confirmation})});
  if(!record(result) || result.ok!==true || result.warehouse!==warehouse || result.ym!==ym || material&&result.column!==column) throw new ApiError('保存回执未确认，请重读核对，勿重复提交。',0,'invalid_response');
}
