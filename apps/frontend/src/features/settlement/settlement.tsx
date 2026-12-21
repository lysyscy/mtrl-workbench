import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Segmented from 'antd/es/segmented';
import Select from 'antd/es/select';
import Tag from 'antd/es/tag';
import { createContext, useContext, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColDef, ICellRendererParams } from 'ag-grid-community';
import type { Identity } from '@/shared/api/api';
import { gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { reportMonth } from '@/shared/ui/ledger-controls';
import { TimePicker } from '@/shared/ui/time-picker';
import { money } from '@/shared/api/api';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { balanced, getExtract, getSettlement, kinds, saveBalance, settlementTotal } from './settlement-api';
import type { AnnualRow, ExtractKind, SettlementRow } from './settlement-api';
import { SettlementExport } from './settlement-export';
import { I8ReportFetch, useReportFetchPending } from '@/shared/i8/i8-report-fetch';
import { useHistoryGuard } from '@/shared/history/history';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';
const settlementRowId = (row: SettlementRow) => row.id;
const annualRowId = (row: AnnualRow) => row.warehouse;
const emptySettlement: SettlementRow[] = [];
const balancePlaceholder = '未录入';

const settlementColumns: ColDef<SettlementRow>[] = [
  {field:'name',headerName:'仓库名',pinned:'left',wrapText:true,autoHeight:true,
    ...contentColumn('demand',undefined,measure=>measure.px(144))},
  {field:'rows',headerName:'行数',cellClass:'money',...contentColumn<SettlementRow>('bounded',
    (row,measure,pinned)=>measure.text(row.rows,{tabular:true,weight:pinned?600:400}))},
  ...([['begin','期初金额'],['in','收金额'],['out','发金额'],['end','结存金额']] as const).map(([field,headerName]):ColDef<SettlementRow>=>({
    field,headerName,cellClass:'money',valueFormatter:p=>money(String(p.value)),
    ...contentColumn<SettlementRow>('bounded',(row,measure,pinned)=>measure.text(money(row[field]),{tabular:true,weight:pinned?600:400}),
      undefined,{expand:true}),
  })),
  {colId:'check',headerName:'校验',
    ...contentColumn('bounded',undefined,measure=>measure.text('未对平')+measure.px(14)+2),
    cellRenderer:(p: ICellRendererParams<SettlementRow>) => p.data && <Tag className={`status-tag ${balanced(p.data) ? 'status-positive' : 'status-negative'}`}>{balanced(p.data) ? '已对平' : '未对平'}</Tag>},
];

type Props = { me: Identity | null; blocked: boolean; active: boolean };
export function SettlementPage(props: Props) {
  const [tab,setTab] = useState('month');
  return <section className={`wb-surface settlement-page page-shell page-shell--flow${tab==='month'?' settlement-month-page':''}`} data-page-layout="flow" aria-label="收发结存与提取">
    <div data-page-chrome className="wb-toolbar settlement-tabs"><Segmented aria-label="收发结存页面" value={tab} options={[{value:'month',label:'收发结存月报'},{value:'extract',label:'焊材 / 气体提取'}]} onChange={setTab} disabled={props.blocked} /></div>
    <div hidden={tab !== 'month'} inert={tab !== 'month'}><Monthly {...props} active={props.active && tab === 'month'} /></div>
    <div hidden={tab !== 'extract'} inert={tab !== 'extract'}><Extract {...props} active={props.active && tab === 'extract'} /></div>
  </section>;
}
function Monthly({ me, blocked, active }: Props) {
  const [ym,setYm] = useState(reportMonth), root = useRef<HTMLDivElement>(null);
  const [fetchMonth, setFetchMonth] = useState<string | null>(null);
  const client = useQueryClient(), paused = blocked || !active;
  const pending = useReportFetchPending('settlement', me?.account ?? '');
  useHistoryGuard('settlement-fetch-pending', () => pending.month ? '收发结存抓取正在处理或结果待核实，请先核对执行记录。' : '');
  async function refresh() {
    await client.invalidateQueries({refetchType: 'none'});
    await client.cancelQueries({queryKey: ['settlement', ym], exact: true});
    await client.fetchQuery({queryKey: ['settlement', ym], staleTime: 0, queryFn: ({signal}) => getSettlement(ym, signal)});
  }
  const query = useQuery({ queryKey:['settlement',ym], enabled: active && !blocked, queryFn:({signal}) => getSettlement(ym,signal) });
  const scale = Number(me?.ui_scale_css ?? 1);
  const rows = query.data?.rows ?? emptySettlement;
  const total = useMemo(() => query.data?.rows.length ? [{ id:'__total',name:'合计',rows:query.data.counts.rows,
    begin:settlementTotal(query.data.rows,'begin'),in:settlementTotal(query.data.rows,'in'),out:settlementTotal(query.data.rows,'out'),end:settlementTotal(query.data.rows,'end') }] : [],[query.data]);
  const presentation = useGridPresentation({table: 'settlement-month', root, active, rows, totals: total, columns: settlementColumns, rowId: settlementRowId, scale,
    contentWidths: { rows, totals: total }, scope: ym, identity: ym});
  const readState = readPhase(query, query.data !== undefined && query.data.rows.length === 0);
  const placeheld = query.data === undefined;
  return <>
    <div data-page-chrome className="wb-toolbar settlement-toolbar"><label>核算月<TimePicker value={ym} onChange={setYm} modes={['月']} label="收发结存核算月" disabled={paused} /></label>
      <div className="wb-toolbar-actions"><Button htmlType="button" disabled={paused || !me} onClick={() => setFetchMonth(pending.month ?? ym)}>{pending.month ? '核对抓取…' : '抓取 i8…'}</Button>
      <SettlementExport scope={`${ym} 收发结存`} url={`/api/m07/settlement/export?${new URLSearchParams({period:ym})}`} paused={!active || blocked} disabled={!query.data?.rows.length || query.isFetching || query.isError}>
        <p>{query.data?.counts.warehouses} 个分仓库工作簿 ＋ 1 个总表，打包 ZIP。</p>
        <ul className="settlement-export-list">{query.data?.rows.map(row => <li key={row.id}>{row.name}，{row.rows} 行</li>)}</ul>
      </SettlementExport>
      </div>
    </div>
    {pending.error && <p className="notice" role="alert">{pending.error}</p>}
    <ReadStatusLane phase={readState} announce="正在读取收发结存…" className="settlement-read-status">
      {(readState === 'error' || readState === 'stale') && <ReadFailure read={query} retained="收发结存更新失败，保留上次结果。" />}
    </ReadStatusLane>
    {placeheld ? <div className="settlement-grid settlement-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={8} quiet={readState === 'error'} /></div> : query.data && <>
      <p className="settlement-summary">{ym}，{query.data.counts.warehouses} 仓，{query.data.counts.rows} 行，{query.data.counts.files} 个文件{query.data.rows.length > 0 && <Tag className={`status-tag ${query.data.balance_ok ? 'status-positive' : 'status-negative'}`}>{query.data.balance_ok ? '全部对平' : '存在未对平'}</Tag>}</p>
      <PreparedGrid presentation={presentation} className={`settlement-grid${query.data.rows.length ? '' : ' is-empty'}`} grid={{theme:gridTheme,domLayout:'autoHeight',
        getRowId:p=>p.data.id,defaultColDef:{resizable: true,sortable:false,suppressMovable:true},
        overlayNoRowsTemplate:'该核算月没有收发结存数据',suppressColumnVirtualisation:true,suppressScrollOnNewData:true}} />
    </>}
    <DialogPresence>{fetchMonth !== null && <I8ReportFetch source="settlement" month={fetchMonth} me={me} paused={paused} close={() => setFetchMonth(null)} refresh={refresh} pending={Boolean(pending.month)} onPending={pending.update}/>}</DialogPresence>
  </>;
}

interface Draft { kind: ExtractKind; warehouse: string; value: string; original: string; error: string }
const keyOf = (kind: ExtractKind, warehouse: string) => JSON.stringify([kind,warehouse]);
interface BalanceCells { drafts: Record<string,Draft>; disabled: boolean; change: (kind: ExtractKind, warehouse: string, original: string, value: string) => void; save: (key: string) => void; cancel: (key: string) => void }
const Cells = createContext<BalanceCells | null>(null);
function BalanceInput({data,node,colDef}: ICellRendererParams<AnnualRow>) {
  const cells = useContext(Cells)!, kind = colDef?.context.kind as ExtractKind;
  if (!data || node.rowPinned) return null;
  const key = keyOf(kind,data.warehouse), draft = cells.drafts[key];
  return <Input className="record-value" aria-label={`${kind}，${data.warehouse}，2025-11及之前`} value={draft?.value ?? data.balance ?? ''} placeholder={balancePlaceholder} disabled={cells.disabled}
    status={draft?.error ? 'error' : ''} onChange={e => cells.change(kind,data.warehouse,data.balance ?? '',e.target.value)} onBlur={() => cells.save(key)}
    onKeyDown={e => { if(e.nativeEvent.isComposing) return; if(e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur(); } if(e.key === 'Escape') {e.stopPropagation(); cells.cancel(key);} }} />;
}
function Extract({ me, blocked, active }: Props) {
  const [year,setYear] = useState(() => reportMonth().slice(0,4)), [status,setStatus] = useState('在建');
  const client=useQueryClient();
  const queryKey=['extract',year,status];
  const query=useQuery({queryKey,enabled:active&&!blocked,queryFn:({signal})=>getExtract(year,status,signal)});
  const saves=useCellSaveQueue<Draft,Awaited<ReturnType<typeof getExtract>>>({
    enabled:active&&!blocked&&Boolean(me),canWrite:!query.isError&&!query.isPending,
    recoverInterrupted:true,
    read:reload,write:(draft,signal)=>saveBalance(draft.kind,draft.warehouse,draft.value,signal),
    acknowledge:(current,submitted)=>current.value===submitted.value?undefined:current,
    saved:()=>'',
  },{key:'extract-balances',label:'历史结余'});
  const {drafts,busy,uncertain,verified,error}=saves;
  async function reload() {
    await client.invalidateQueries({refetchType:'none'});
    await client.cancelQueries({queryKey,exact:true});
    if(me)void client.invalidateQueries({queryKey:['history',`${me.id}:${me.account}`],exact:true});
    return client.fetchQuery({queryKey,staleTime:0,queryFn:({signal}) => getExtract(year,status,signal)});
  }
  const save=saves.save;
  const dirty = Object.keys(drafts).length > 0;
  const disabled = blocked || !active || !me || uncertain || query.isError || query.isPending;
  const readState = readPhase(query, query.data !== undefined && kinds.every(kind => query.data!.annual[kind].rows.length === 0));
  const placeheld = query.data === undefined;
  return <>
    <div data-page-chrome className="wb-toolbar settlement-toolbar"><div><label>年份<TimePicker value={year} onChange={setYear} modes={['年']} label="提取年份" disabled={blocked} /></label>
      <label>项目状态<Select aria-label="提取项目状态" value={status} onChange={setStatus} options={['在建','归档','全部'].map(value => ({value,label:value}))} disabled={blocked} /></label></div>
      <div className="wb-toolbar-actions"><SettlementExport scope={`${year} 焊材 / 气体`} url={`/api/m07/extract/export?${new URLSearchParams({period:year,status})}`} paused={!active || blocked} disabled={!query.data || query.isFetching || query.isError || busy || dirty || uncertain}>
        <p>{year}，{status}，焊材 {query.data?.annual.焊材.rows.length} 仓 / 气体 {query.data?.annual.气体.rows.length} 仓</p>
        <p>保留原模板，并附年度汇总；合计包含历史值与所选年 12 个月，2025 年 1–11 月留空。</p>
      </SettlementExport></div>
    </div>
    {(error || uncertain) && <p className="notice" role="alert">{error || '核对刚才的操作结果后再继续。'}<Button htmlType="button" disabled={busy || blocked} onClick={() => {
      void saves.reread();
    }}>重读核对</Button></p>}
    {uncertain && <p className="notice" role="alert">核对刚才的操作结果后再继续。<Button htmlType="button" disabled={!verified || busy || query.isFetching || query.isError} onClick={() => {saves.confirm();}}>已核对，保留输入继续</Button></p>}
    <ReadStatusLane phase={readState} announce="正在读取库存年度汇总…" className="settlement-read-status">
      {(readState === 'error' || readState === 'stale') && <ReadFailure read={query} retained="库存年度汇总更新失败，保留上次结果。" />}
    </ReadStatusLane>
    {Object.entries(drafts).filter(([,d])=>d.error).map(([key,d]) => <div className="settlement-draft" key={key}><span>{d.kind}，{d.warehouse}，2025-11及之前：{d.value || '清空'}<span role="alert">，{d.error}</span></span>
      <Button htmlType="button" disabled={disabled || busy} onMouseDown={e => e.preventDefault()} onClick={() => {save(key,true);}}>保存这项</Button>
      <Button htmlType="button" disabled={blocked||busy||uncertain} onMouseDown={e => e.preventDefault()} onClick={() => {saves.update(drafts=>{const next={...drafts};delete next[key];return next;});}}>取消修改</Button></div>)}
    {placeheld ? <div className="settlement-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={8} quiet={readState === 'error'} /></div> : query.data && <Cells.Provider value={{drafts,disabled,save,
      change:(kind,warehouse,original,value)=>{const key=keyOf(kind,warehouse);saves.update((drafts,writing)=>{const old=drafts[key],next={...drafts,[key]:{kind,warehouse,original:old?.original??original,value,error:''}};if(value===(old?.original??original)&&!writing)delete next[key];return next;});},
      cancel:key=>saves.update((drafts,writing)=>{if(writing)return drafts;const next={...drafts};delete next[key];return next;})}}>
      {kinds.map(kind => <AnnualTable key={kind} grid={query.data!.annual[kind]} active={active} scale={Number(me?.ui_scale_css ?? 1)} />)}
    </Cells.Provider>}
  </>;
}
function AnnualTable({grid,scale,active}:{grid: import('./settlement-api').AnnualGrid;scale:number;active:boolean}) {
  const root = useRef<HTMLDivElement>(null), history = grid.year <= '2025';
  const columns = useMemo<ColDef<AnnualRow>[]>(() => {
    const amountWidth = (value: (row: AnnualRow) => string | null | undefined) =>
      contentColumn<AnnualRow>('bounded', (row,measure,pinned) => {
        const amount = value(row);
        return measure.text(amount == null ? '' : money(amount), {tabular:true,weight:pinned?600:400});
      },undefined,{expand:true});
    const balanceWidth = contentColumn<AnnualRow>('bounded', (row,measure,pinned) => pinned ? 0 :
      measure.text(row.balance || balancePlaceholder, {tabular:true}) + measure.px(16) + 2,undefined,{expand:true});
    return [
      {field:'warehouse',headerName:'仓库名',pinned:'left',wrapText:true,autoHeight:true,...contentColumn('demand',undefined,measure=>measure.px(144))},
      {field:'prior',headerName:'往年金额',cellClass:'money',valueFormatter:p => p.value == null ? '' : money(p.value),...amountWidth(row=>row.prior)},
      ...grid.months.map((_month,i):ColDef<AnnualRow> => ({colId:`month-${i+1}`,headerName:`${i+1}月`,valueGetter:layoutCallback(p => p.data?.cells[i]),valueFormatter:p => p.value == null ? '' : money(p.value),cellClass:'money',...amountWidth(row=>row.cells[i])})),
      {field:'total',headerName:'合计',cellClass:'money',valueFormatter:p => p.value == null ? '' : money(p.value),...amountWidth(row=>row.total)},
      ...(history ? [{field:'balance' as const,headerName:'2025-11及之前',cellRenderer:BalanceInput,...balanceWidth,context:{...balanceWidth.context,kind:grid.kind}}] : []),
    ];
  },[grid.months,grid.kind,history]);
  const total = useMemo<AnnualRow[]>(() => [{warehouse:`${grid.kind}合计`,prior:grid.sum_row[0]!,cells:grid.sum_row.slice(1,13),total:grid.sum_row[13]!,balance:null}], [grid]);
  const presentation = useGridPresentation({table: `extract-${grid.kind}`, root, active, rows: grid.rows, totals: total, columns, rowId: annualRowId, scale,
    contentWidths: {rows:grid.rows,totals:total,retainBy:annualRowId}, scope: grid.year, identity: grid.year});
  return <section className="settlement-annual" aria-label={`${grid.kind}年度汇总`}><h2>{grid.kind}</h2><PreparedGrid presentation={presentation} className={`settlement-grid annual-grid${grid.rows.length ? '' : ' is-empty'}`} grid={{theme:gridTheme,domLayout:'autoHeight',
    getRowId:p=>p.data.warehouse,defaultColDef:{resizable:true,sortable:false,suppressMovable:true},
    overlayNoRowsTemplate:`当前筛选条件下没有${grid.kind}数据`,suppressScrollOnNewData:true,suppressColumnVirtualisation:true}} /></section>;
}
