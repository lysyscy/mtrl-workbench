import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import App from 'antd/es/app';
import Button from 'antd/es/button';
import Popconfirm from 'antd/es/popconfirm';
import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import type { Identity } from '@/shared/api/api';
import { readProjects, requestJson } from '@/shared/api/api';
import { gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { ProjectPicker, reportMonth } from '@/shared/ui/ledger-controls';
import { TimePicker } from '@/shared/ui/time-picker';
import { money } from '@/shared/api/api';
import { feeWrite, getFeeYear } from './fees-api';
import type { FeeYearData, FeeYearRow } from './fees-api';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { discardReadModeCellDraft, MissingRowDrafts, ReadModeCell } from '@/shared/grid/read-mode-cell';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { FirstReadRegion, ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';

const rowId=(row:FeeYearRow)=>row.item_id ? `item-${row.item_id}` : `auto-${encodeURIComponent(row.business_key ?? row.item)}`;
const amountText = (value: string | null | undefined) => value==null?'':money(value);
type Draft = { itemId: number; label: string; ym: string; field: 'name' | 'amount'; value: string; error: string };
type FeeSaves = ReturnType<typeof useCellSaveQueue<Draft, FeeYearData>>;
const feeGridTheme = gridTheme.withParams({
  rowBorder: { width: 1, color: 'var(--bd2)' },
  headerRowBorder: { width: 1, color: 'var(--bd2)' },
  pinnedColumnBorder: { width: 1, color: 'var(--bd2)' },
  pinnedRowBorder: { width: 1, color: 'var(--bd2)' },
  oddRowBackgroundColor: 'var(--sf2)',
});
interface Cells { saves: FeeSaves; disabled: boolean; structuralDisabled: boolean; remove: (row: FeeYearRow) => Promise<void> }
const FeeCells=createContext<Cells | null>(null);
function FeeCell({ itemId, label, field, ym = '', original }: Pick<Draft, 'itemId' | 'field'> & { label: string; ym?: string; original: string }) {
  const cells = useContext(FeeCells)!;
  const { saves } = cells;
  const cellKey = `${itemId}:${field}:${ym}`;
  const isAmount = field === 'amount';
  const renameHint = useId();
  function cancel() {
    if (!saves.drafts[cellKey]) return;
    if (!saves.uncertain && saves.drafts[cellKey]?.error === saves.error) saves.clearFeedback();
    saves.update(drafts => discardReadModeCellDraft(drafts, cellKey));
  }
  return <ReadModeCell cellKey={cellKey} label={label} value={original} saves={saves} disabled={cells.disabled}
    inputMode={isAmount ? 'decimal' : 'text'}
    renderEditor={isAmount ? undefined : ({ value, label, invalid, change }) => <>
      <input type="text" size={1} data-read-mode-select aria-label={label} aria-invalid={invalid || undefined}
        aria-describedby={renameHint} value={value} onChange={event => change(event.currentTarget.value)} />
      <span id={renameHint} className="fee-rename-hint">改名适用于本项目全部年月</span>
    </>}
    renderRead={(value, hasDraft) => value && (isAmount && !hasDraft ? amountText(value) : value)}
    onChange={value => {
      if (value === original) cancel();
      else saves.update(drafts => ({ ...drafts, [cellKey]: { itemId, label, field, ym, value, error: '' } }));
    }} onCancel={cancel} />;
}
function NameCell({data,node}:ICellRendererParams<FeeYearRow>) {
  const cells=useContext(FeeCells)!;if(!data)return null;
  if(node.rowPinned || !data.manual || !data.item_id)return data.item;
  // Ant Design 等待 onConfirm 返回的 Promise 后再关闭确认框。
  const deleteConfirmation = {
    title: `删除「${data.item}」及全部月份金额？`,
    description: '往年及其他年份的记录也会一并移除。',
    disabled: cells.structuralDisabled,
    onConfirm: () => cells.remove(data),
  };
  return <div className="fee-record-names"><FeeCell itemId={data.item_id} label={`${data.item}费用项名称`} field="name" original={data.item} />
    <Popconfirm {...deleteConfirmation} okText="删除" cancelText="取消">
      <Button size="small" danger disabled={cells.structuralDisabled} aria-label={`删除费用项 ${data.item}`}>删除</Button>
    </Popconfirm></div>;
}
function AmountCell({data,node,colDef}:ICellRendererParams<FeeYearRow>) {
  if(!data)return null;const index=Number(colDef?.colId?.slice(6))-1,value=data.months[index];
  if(node.rowPinned || !data.manual || !data.item_id)return amountText(value);
  const ym = `${colDef?.headerTooltip}-${String(index+1).padStart(2,'0')}`;
  return <FeeCell itemId={data.item_id} label={`${ym} ${data.item}金额`} field="amount" ym={ym} original={value??''} />;
}
export function FeesPage({me,blocked,active}:{me:Identity|null;blocked:boolean;active:boolean}) {
  const [year,setYear]=useState(()=>reportMonth().slice(0,4)),[project,setProject]=useState('');
  const client=useQueryClient(),root=useRef<HTMLDivElement>(null);
  const gridApi=useRef<GridApi<FeeYearRow> | null>(null);
  const {message}=App.useApp();
  const queryKey=['fees-year-inline',year,project];
  const projects=useQuery({queryKey:['projects','all'],enabled:active&&!blocked,queryFn:async({signal})=>readProjects(await requestJson('/api/m01/projects?status=all&keyword=',{signal}))});
  const query=useQuery({queryKey,enabled:active&&!blocked,queryFn:({signal})=>getFeeYear(year,project,signal)});
  const ready=query.data?.year===year && query.data.project===project;
  const saves=useCellSaveQueue<Draft,FeeYearData>({
    enabled:active&&!blocked&&Boolean(me),canWrite:Boolean(ready&&query.data?.can_edit&&!query.isError),
    recoverInterrupted:true,
    read:reload,write:async(d,signal)=>{await feeWrite(`item/${d.field==='name'?'rename':'amount'}`,{project,item_id:d.itemId,ym:d.ym,value:d.value},signal);},
    acknowledge:(current,submitted)=>current.value===submitted.value?undefined:current,
    saved:()=>'',
  },{key:`fees:${year}:${project}`,label:'特殊费用'});
  async function reload() {
    await client.invalidateQueries({refetchType:'none'});
    await client.cancelQueries({queryKey,exact:true});
    if(me)void client.invalidateQueries({queryKey:['history',`${me.id}:${me.account}`],exact:true});
    return client.fetchQuery({queryKey,staleTime:0,queryFn:({signal})=>getFeeYear(year,project,signal)});
  }
  const {drafts,busy,uncertain,verified,error}=saves,dirty=Object.keys(drafts).length>0;
  const disabled=blocked||!active||!me||uncertain||!ready||!query.data?.can_edit||query.isError;
  const paused=blocked||busy||dirty||uncertain;
  const readState = readPhase(query) === 'stale' && !ready ? 'error' as const
    : query.data !== undefined && !ready ? 'reading' as const
    : readPhase(query, query.data !== undefined && query.data.rows.length === 0);
  const placeheld = query.data === undefined || !ready;
  async function add() {
    if(disabled||busy||dirty||query.isFetching)return;
    const names=new Set(query.data?.rows.map(row=>row.item));let name='新项';for(let n=2;names.has(name);n++)name=`新项${n}`;
    if(await saves.run(async signal=>{const id=await feeWrite('item/create',{project,name},signal);if(!id)throw new Error('新增回执不完整，请重读核对。');},()=>'','新增费用项：')==='saved')void message.success(`已增加「${name}」`);
  }
  async function remove(row:FeeYearRow) {
    if(disabled||busy||dirty||!row.item_id)return;
    if(await saves.run(async signal=>{await feeWrite('item/delete',{project,item_id:row.item_id},signal);},()=>'','删除费用项：')==='saved')void message.success(`已删除「${row.item}」及其月度记录`);
  }
  const rows=useMemo(()=>query.data?.rows??[],[query.data]);const scale=Number(me?.ui_scale_css??1);
  const rowKeys=useMemo(()=>ready ? new Set(rows.map(rowId)) : undefined,[ready,rows]);
  const itemSignature=rows.map(row=>`${row.item_id ?? ''}:${row.item}`).join('\0');
  useEffect(()=>{
    const api=gridApi.current;
    if(api&&!api.isDestroyed())api.refreshCells({force:true});
  },[itemSignature]);
  const columns=useMemo<ColDef<FeeYearRow>[]>(()=>{
    const width=(value:(row:FeeYearRow)=>string|null|undefined,editable=false)=>
      contentColumn<FeeYearRow>('bounded',(row,measure,pinned)=>{
        const amount=value(row), font={tabular:true,weight:pinned?600:400};
        const display=measure.text(amountText(amount),font);
        return editable&&row.manual&&row.item_id
          ? Math.max(display,measure.text(amount,font))+measure.px(8)+2
          : display;
      },measure=>measure.text('-999,999.99',{tabular:true,weight:600})+measure.px(8)+2,{expand:true,growOnReadback:true});
    return [
      {field:'item',headerName:'费用项名称',pinned:'left',autoHeight:true,wrapText:true,cellRenderer:NameCell,
        ...contentColumn<FeeYearRow>('demand',(row,measure,pinned)=>
          measure.text(row.item,{weight:pinned?600:400})+(row.manual&&row.item_id
            ? measure.buttons(['删除'],{padding:6})+measure.px(22)+2:0),measure=>measure.px(224))},
      {field:'prior',headerName:'往年',cellClass:'money fee-summary-column',headerClass:'fee-summary-column',valueFormatter:p=>amountText(p.value),...width(row=>row.prior)},
      ...Array.from({length:12},(_,i):ColDef<FeeYearRow>=>({colId:`month-${i+1}`,headerName:`${i+1}月`,headerTooltip:year,
        cellClass:p=>p.node.rowPinned||p.data?.manual&&p.data.item_id?'money':'money fee-auto-amount',autoHeight:true,
        valueGetter:layoutCallback(p=>p.data?.months[i]),cellRenderer:AmountCell,...width(row=>row.months[i],true)})),
      {field:'total',headerName:'累计',cellClass:'money fee-summary-column',headerClass:'fee-summary-column',valueFormatter:p=>money(p.value),...width(row=>row.total)},
    ];
  },[year]);
  const totals=useMemo<FeeYearRow[]>(()=>query.data?[{item:'合计',manual:false,prior:query.data.prior,months:query.data.months,total:query.data.total,periods:[]}]:[],[query.data]);
  const scope = `${year}:${project}`;
  const contentWidths=useMemo(()=>({rows,totals,retainBy:rowId,retainWidthScope:scope}),[rows,totals,scope]);
  const presentation=useGridPresentation({table:'fees',root,active:active&&Boolean(ready),rows,totals,columns,rowId,scale,
    rowMinimum:35*scale,contentWidths,scope,identity:scope});
  useEffect(()=>{if(!project&&query.data?.project)setProject(query.data.project);},[project,query.data]);
  return <section className="wb-surface fees-page page-shell page-shell--flow" data-page-layout="flow" aria-label="特殊费用">
    <div data-page-chrome className="wb-toolbar fee-filters"><label>年份<TimePicker label="费用年份" modes={['年']} value={year} onChange={setYear} disabled={paused} /></label>
      <label>项目<ProjectPicker projects={(projects.data??[]).filter(p=>p.warehouse_name&&p.project_type!=='shell')} selected={(projects.data??[]).filter(p=>p.warehouse_name===project).map(p=>p.id)} pick={ids=>{const next=projects.data?.find(p=>p.id===ids[0])?.warehouse_name;if(next)setProject(next);}} label="费用项目" disabled={paused||projects.isPending} /></label></div>
    <div data-page-chrome className="wb-toolbar fee-toolbar"><span className="muted">随逐月欠款台账导出，特殊费用月报表</span><div className="wb-toolbar-actions"><Button htmlType="button" type="primary" disabled={disabled||busy||dirty||query.isFetching} onClick={()=>void add()}>增加手填项</Button></div></div>
    {(uncertain||error&&!dirty)&&<p role="alert" className="notice">{error||'核对刚才的操作结果后再继续。'}<Button htmlType="button" disabled={busy||blocked} onClick={()=>void saves.reread()}>重读核对</Button></p>}
    {uncertain&&<p className="notice" role="alert">核对刚才的操作结果后再继续。<Button htmlType="button" disabled={!verified||busy} onClick={()=>saves.confirm()}>已核对，保留输入继续</Button></p>}
    <MissingRowDrafts drafts={drafts} rowKeys={rowKeys} draftRowKey={draft => `item-${draft.itemId}`}
      label={draft => draft.label} disabled={blocked || busy || uncertain}
      cancel={(key, draft) => {
        if (draft.error && draft.error === error) saves.clearFeedback();
        saves.update(current => discardReadModeCellDraft(current, key));
      }} />
    <ReadStatusLane phase={readState} announce="正在读取费用…" className="fees-read-status">
      {(readState==='error'||readState==='stale')&&<ReadFailure read={query} retained="费用更新失败，保留上次结果。"/>}
      {projects.isError&&<ReadFailure read={projects} label="项目清单" retained="项目清单更新未成功，保留上次结果。"/>}
    </ReadStatusLane>
    <FirstReadRegion phase={!placeheld ? 'content' : readState==='error' ? 'error' : 'pending'} placeholder={<div className="fees-grid fees-annual-grid fees-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={readState==='error'}/></div>}>
    {placeheld?<div className="fees-grid fees-annual-grid fees-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={readState==='error'}/></div>:<FeeCells.Provider value={{saves,disabled,structuralDisabled:disabled||busy||dirty||query.isFetching,remove}}><PreparedGrid presentation={presentation} className="fees-grid fees-annual-grid" aria-label="特殊费用年度表" grid={{theme:feeGridTheme,domLayout:'autoHeight',getRowId:p=>rowId(p.data),defaultColDef:{resizable:true,sortable:false,suppressMovable:true,wrapHeaderText:true},suppressScrollOnNewData:true,suppressColumnVirtualisation:true,animateRows:false,onGridReady:event=>{gridApi.current=event.api;}}} /></FeeCells.Provider>}
    </FirstReadRegion>
  </section>;
}
