import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Segmented from 'antd/es/segmented';
import { createContext, memo, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { CellMouseOverEvent, ColDef, ColGroupDef, ICellRendererParams, IHeaderParams } from 'ag-grid-community';
import { Link } from 'react-router';
import { readProjects, requestJson } from '@/shared/api/api';
import type { Identity, Project } from '@/shared/api/api';
import { fixedWidth, numberColumnWidth, gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { BusinessGrid } from '@/shared/grid/business-grid';
import { ProjectPicker } from '@/shared/ui/ledger-controls';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { BusinessModal } from '@/shared/ui/business-modal';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { cents, money } from '@/shared/api/api';
import { categories, companyRentalColumn, dataKeys, getProcess, hoverGroupSummary, mechKeys, mechLabels, saveProcess, tabLabels } from './process-api';
import type { Confirmation, Difference, HoverGroupSummary, ProcessData, ProcessRow } from './process-api';
import { ProcessExport } from './process-export';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { FirstReadRegion, ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';
import { ReadModeCell, type ReadModeCellProps } from '@/shared/grid/read-mode-cell';
type DifferenceSummary = Pick<Difference, 'id' | 'doc_no' | 'before' | 'after' | 'delta'>;
type DifferenceGridRow = Difference | DifferenceSummary;
const differenceRowId = (row: DifferenceGridRow) => String(row.id);
const autoHeightDiffLimit = 100;
const differenceMeasurement = { fixedHeight: ['locate'] };
const differenceColumns: ColDef<DifferenceGridRow>[] = [
  {field:'doc_no',headerName:'单据编号',pinned:'left',wrapText:true,autoHeight:true,...contentColumn('bounded')},
  {field:'seq',headerName:'序号',...contentColumn('bounded')},
  {field:'material',headerName:'物料',wrapText:true,autoHeight:true,...contentColumn('demand')},
  {field:'warehouse',headerName:'仓库',wrapText:true,autoHeight:true,...contentColumn('demand')},
  ...([['before','原值（i8）'],['after','调整后'],['delta','差额']] as const).map(([field,headerName]):ColDef<DifferenceGridRow> => ({
    field,headerName,cellClass:'money',valueFormatter:p=>show(p.value),
    ...contentColumn<DifferenceGridRow>('bounded',(row,measure,pinned)=>measure.text(show(row[field]),{tabular:true,weight:pinned?600:400})),
  })),
  {field:'changes',headerName:'调整内容',wrapText:true,autoHeight:true,...contentColumn('demand')},
  {field:'remark',headerName:'备注',wrapText:true,autoHeight:true,...contentColumn('demand')},
  {field:'operator',headerName:'操作人',...contentColumn('bounded')},
  {field:'at',headerName:'时间',...contentColumn('bounded')},
  {colId:'locate',headerName:'操作',pinned:'right',
    ...contentColumn('bounded',undefined,measure=>measure.text('定位原行')+measure.px(20)+2),
    cellRenderer:(p:ICellRendererParams<DifferenceGridRow>)=>p.data&&!p.node.rowPinned&&<Link className="row-button" to={`/inventory?row=${p.data.id}`}>定位原行</Link>},
];

interface Draft { warehouse:string; ym:string; column:string; value:string; expected:string|null; revision:number; error:string }
const acknowledgeDraft=(current:Draft,submitted:Draft)=>current.revision===submitted.revision?undefined:{...current,expected:submitted.value.trim()?submitted.value:null};
const keyOf=(warehouse:string,ym:string,column:string)=>JSON.stringify([warehouse,ym,column]);
const approvalKey=(draft:Draft)=>JSON.stringify([draft.warehouse,draft.ym,draft.column,draft.revision]);
const show=(value:unknown)=>value==null?'':money(String(value));
const displayAmount=(value:unknown)=>{try{return show(value);}catch{return String(value??'');}};
const matrixColumns=[
  ...['in','out'].flatMap((direction,i)=>categories.map((label,j)=>({field:`${direction}_${label}`,label:`${i?'出库':'入库'}${label}`,header:label,segment:j===0}))),
  ...mechKeys.map((field,i)=>({field,label:mechLabels[i]!,header:i<4?mechLabels[i]!:i===4?'零租':'包月',segment:i===0||i===4})),
];
const matrixColumnByField = new Map(matrixColumns.map(column => [column.field, column]));
interface CellActions {
  change:(ym:string,column:string,value:string)=>void;
  save:(key:string,retry?:boolean)=>void;
  beforeActivate:(ym:string,column:string)=>boolean|Promise<boolean>;
}
interface Cells {
  saves:ReadModeCellProps<Draft>['saves']; warehouse:string; disabled:boolean;
  detail:(ym:string,column:string)=>boolean; actions:CellActions;
}
type MechanicalConfirmation =
  | {kind:'activate'; ym:string; column:string; amount:string|null; settle:(approved:boolean)=>void}
  | {kind:'save'; draft:Draft; signature:string; details:string};
const ProcessCells=createContext<Cells|null>(null);
function ProcessAmountCell({data,column,label,mechanical=false,adjusted=false}:{data:ProcessRow;column:string;label:string;mechanical?:boolean;adjusted?:boolean}) {
  const cells=useContext(ProcessCells)!;
  const key=keyOf(cells.warehouse,data.ym,column);
  // constraint: Native input events record an explicit zero over the matrix's fallback zero.
  const editor=<ReadModeCell cellKey={key} label={`${data.ym} ${label}`} value={data[column]??''}
    saves={cells.saves} disabled={cells.disabled} compactRead allowEditWhileSaving allowCancelWhileUnknown
    readDescription={adjusted ? '与原表不同' : undefined}
    renderRead={displayAmount} onChange={value=>cells.actions.change(data.ym,column,value)}
    renderEditor={({value,label,invalid,change})=><input type="text" size={1} inputMode="decimal" data-read-mode-select
      aria-label={label} aria-invalid={invalid||undefined} value={value}
      onInput={event=>change(event.currentTarget.value)}/>}
    onSave={retry=>cells.actions.save(key,retry)}
    {...(mechanical?{beforeActivate:()=>cells.actions.beforeActivate(data.ym,column)}:{})}/>;
  return mechanical&&cells.detail(data.ym,column)
    ? <div className="process-detail-cell">{editor}<small>明细确认</small></div>
    : editor;
}

const unconfirmedRentalHint = '租赁费未确认';
function MechanicalCell({data,column}:{data:ProcessRow;column:string}) {
  if (column === companyRentalColumn) return data.mech_0_source === 'unconfirmed' ? unconfirmedRentalHint : show(data[column]);
  return <ProcessAmountCell data={data} column={column} label={mechLabels[mechKeys.indexOf(column)]!} mechanical/>;
}
function MaterialCell({data,column,label,adjusted}:{data:ProcessRow;column:string;label:string;adjusted:boolean}) {
  if(data.materialEditable!=='yes') {
    const amount=show(data[column]);
    return adjusted ? <span role="group" title="与原表不同" aria-label="与原表不同">{amount}</span> : amount;
  }
  return <ProcessAmountCell data={data} column={column} label={label} adjusted={adjusted}/>;
}
export function ProcessPage({me,blocked,active}:{me:Identity|null;blocked:boolean;active:boolean}) {
  const client=useQueryClient(),revision=useRef(0),attempt=useRef<Draft|null>(null);
  const [warehouse,setWarehouse]=useState(''),[tab,setTab]=useState(1);
  const [newMonth,setNewMonth]=useState(''),[extraMonths,setExtraMonths]=useState<Record<string,string[]>>({});
  const [confirmation,setConfirmation]=useState<MechanicalConfirmation|null>(null);
  const approvals=useRef(new Map<string,Confirmation>());
  const query=useQuery({queryKey:['process'],enabled:active&&!blocked,queryFn:({signal})=>getProcess(signal)});
  const projects=useQuery({queryKey:['projects','all'],enabled:active&&!blocked,queryFn:async({signal})=>readProjects(await requestJson('/api/m01/projects?status=all&keyword=',{signal}))});
  const projectsByWarehouse=useMemo(()=>{
    const index=new Map<string,Project>();
    for(const project of projects.data??[]) if(project.warehouse_name && !index.has(project.warehouse_name)) index.set(project.warehouse_name,project);
    return index;
  },[projects.data]);
  const candidates=useMemo(()=>{
    const order=new Map((projects.data??[]).map((project,index)=>[project.warehouse_name,index]));
    const rank=(key:string)=>order.get(key)??Number.MAX_SAFE_INTEGER;
    return [...query.data?.projects??[]].sort((a,b)=>rank(a)-rank(b)).map((key,index):Project=>projectsByWarehouse.get(key)??{id:-index-1,disp:`未建档项目 ${index+1}`,name_full:'',warehouse_name:key,project_type:'normal',status:'active',ord:index,phid:''});
  },[query.data,projects.data,projectsByWarehouse]);
  useEffect(()=>{
    if(warehouse||!candidates.length||!(projects.data||projects.isError))return;
    setWarehouse((candidates.find(project=>project.status==='active')??candidates[0])?.warehouse_name??'');
  },[warehouse,candidates,projects.data,projects.isError]);
  const saves=useCellSaveQueue<Draft,Awaited<ReturnType<typeof getProcess>>>({
    enabled:active&&!blocked&&Boolean(me),canWrite:!query.isError&&!projects.isError,
    read:reload,write:(draft,signal)=>{
      attempt.current={...draft};
      const approval=approvals.current.get(approvalKey(draft));approvals.current.delete(approvalKey(draft));
      return saveProcess(draft.warehouse,draft.ym,draft.column,draft.value,draft.expected,signal,approval);
    },
    validate:draft=>{
      if(mechKeys.includes(draft.column)) {
        try {if(cents(draft.value.trim()||'0')<0n)return '机械费不能为负数。';} catch {return '请输入有效金额，最多两位小数。';}
        if(requiresConfirmation(draft.warehouse,draft.ym,draft.column)&&!approvals.current.has(approvalKey(draft)))return '同项目同月已有机械明细，请确认后保存。';
      }
      return '';
    },
    acknowledge:acknowledgeDraft,
    recoverInterrupted:true,
    describe:draft=>`${name(draft.warehouse)}，${draft.ym} ${matrixColumnByField.get(draft.column)?.label??draft.column} `,
    saved:()=>'',
  },{key:'process',label:'过程资料'});
  const {drafts,busy,uncertain,verified,error}=saves;
  const name=(key:string)=>candidates.find(p=>p.warehouse_name===key)?.disp??'项目';
  const detailSource=(ym:string,column:string)=>query.data?.sources[warehouse]?.[ym]?.[column]?.mode==='detail';
  async function reload(){
    await client.cancelQueries({queryKey:['process'],exact:true});
    await client.invalidateQueries({refetchType:'none'});
    if(me)void client.invalidateQueries({queryKey:['history',`${me.id}:${me.account}`],exact:true});
    return client.fetchQuery({queryKey:['process'],staleTime:0,queryFn:({signal})=>getProcess(signal)});
  }
  function change(ym:string,column:string,value:string){
    if (column === companyRentalColumn) return;
    const key=keyOf(warehouse,ym,column);
    const expected=query.data?.matrices[warehouse]?.[kind].find(row=>row.ym===ym)?.[column]??null;
    saves.update(drafts=>({...drafts,[key]:{warehouse,ym,column,value,expected:drafts[key]&&!drafts[key].error?drafts[key].expected:expected,revision:++revision.current,error:''}}));
  }
  function requiresConfirmation(warehouse:string,ym:string,column:string) {
    return Boolean(query.data?.detailSignatures[warehouse]?.[ym]) || query.data?.sources[warehouse]?.[ym]?.[column]?.mode==='detail';
  }
  function beforeActivate(ym:string,column:string) {
    if(confirmation||disabled)return false;
    if(!requiresConfirmation(warehouse,ym,column))return true;
    const amount=query.data?.effectiveValues[warehouse]?.[ym]?.[column]??null;
    return new Promise<boolean>(settle=>setConfirmation({kind:'activate',ym,column,amount,settle}));
  }
  function save(key:string,retry=false) {
    const draft=drafts[key];if(!draft||disabled||confirmation||draft.error&&!retry)return;
    if(mechKeys.includes(draft.column)) {
      try {
        const next=draft.value.trim()?cents(draft.value):null;
        const signed=query.data?.effectiveValues[draft.warehouse]?.[draft.ym];
        const expected=signed?signed[draft.column]??null:query.data?.matrices[draft.warehouse]?.[kind].find(row=>row.ym===draft.ym)?.[draft.column]??null;
        const hasManualRow=query.data?.manualMonths[draft.warehouse]?.has(draft.ym);
        if(signed&&(hasManualRow||next!==null)&&next===(expected===null?null:cents(expected))) {
          saves.update(current=>{const result={...current};if(result[key]?.revision===draft.revision)delete result[key];return result;});return;
        }
        if((next===null||next>=0n)&&requiresConfirmation(draft.warehouse,draft.ym,draft.column)) {
          const signature=query.data?.signatures[draft.warehouse]?.[draft.ym];if(!signature)return;
          setConfirmation({kind:'save',draft:{...draft,expected},signature,details:query.data?.detailSignatures[draft.warehouse]?.[draft.ym]??''});return;
        }
      } catch {
        saves.save(key,retry);
        return;
      }
    }
    saves.save(key,retry);
  }
  const reread=()=>saves.reread(uncertain?'已重读，请核对刚才的保存结果。':'已重读，未保存输入仍保留。');
  function confirmResult(){
    if(!verified||busy||paused||!me||query.isFetching||query.isError||projects.isError)return;
    const submitted=attempt.current;
    if(submitted)saves.update(current=>{
      const key=keyOf(submitted.warehouse,submitted.ym,submitted.column),draft=current[key];
      if(!draft)return current;
      const expected=query.data?.matrices[submitted.warehouse]?.[kind].find(row=>row.ym===submitted.ym)?.[submitted.column]??null;
      const hasRecord=!mechKeys.includes(submitted.column)||query.data?.manualMonths[submitted.warehouse]?.has(submitted.ym)===true;
      let matches=false;
      try{matches=hasRecord&&(submitted.value.trim()?cents(submitted.value):null)===(expected===null?null:cents(expected));}catch{return current;}
      if(!matches)return current;
      const next={...current},retained=acknowledgeDraft(draft,submitted);
      if(retained)next[key]=retained;else delete next[key];
      return next;
    });
    saves.confirm();
  }
  function confirmSave(){
    if(confirmation?.kind!=='save'||busy||disabled)return;
    const source=confirmation;
    const draft=source.draft,key=keyOf(draft.warehouse,draft.ym,draft.column);
    if(drafts[key]?.revision!==draft.revision){setConfirmation(null);return;}
    approvals.current.set(approvalKey(draft),{confirmed:true,effective_signature:source.signature,detail_signature:source.details});
    setConfirmation(null);saves.save(key,true);
  }
  function closeConfirmation(approved=false){
    setConfirmation(null);
    if(confirmation?.kind==='activate')confirmation.settle(approved);
  }
  const editingDisabled=blocked||!active||!me||query.isError||projects.isError;
  const disabled=editingDisabled||uncertain;
  const paused=blocked||!active;
  const closing=useDialogClose({busy,dirty:false,close:closeConfirmation,open:Boolean(confirmation),active});
  const matrix=query.data?.matrices[warehouse],kind=tab===0?'raw':'adjusted',scale=Number(me?.ui_scale_css??1);
  const displayRows=useMemo(()=>{
    const rows=matrix?.[kind]??[];
    const added=(extraMonths[warehouse]??[]).filter(ym=>!rows.some(row=>row.ym===ym)).map((ym):ProcessRow=>({...Object.fromEntries(dataKeys.map(key=>[key,null])),ym,materialEditable:'yes',mech_0_source:null}));
    return [...rows,...added].sort((a,b)=>a.ym.localeCompare(b.ym));
  },[matrix,kind,extraMonths,warehouse]);
  const dirty=Object.keys(drafts).length>0,reason=uncertain?'先重读核对保存结果':busy?'正在保存':dirty?'先处理未保存输入':query.isError||projects.isError?'先重读资料':query.isFetching?'正在重读':'';
  const currentDrafts=Object.entries(drafts).filter(([,d])=>d.warehouse===warehouse);
  const errors=JSON.stringify(currentDrafts.filter(([,draft])=>draft.error).map(([key,draft])=>[key,draft.error]));
  const source=confirmation?.kind==='save'?confirmation:null;
  const activation=confirmation?.kind==='activate'?confirmation:null;
  const readState=readPhase(query,(query.data?.projects.length??0)===0);
  const settled=readState==='ready'||readState==='empty';
  const regionNote=!matrix&&settled?(readState==='empty'||Boolean(warehouse)?'暂无有数据的项目。':'请选择项目查看资料。'):'';
  const regionBody=regionNote?<p className="process-read-note">{regionNote}</p>:<ReadPlaceholder rows={6} quiet={readState==='error'} />;
  const pageLayout = tab === 2 && (matrix?.diffs.length ?? 0) <= autoHeightDiffLimit ? 'flow' : 'fill';
  const readBodyClass = pageLayout === 'fill' ? 'process-read-body page-fill-stage read-reserve' : 'process-read-body';
  return <section className={`wb-surface process-page page-shell page-shell--${pageLayout}`} data-page-layout={pageLayout} aria-label="过程资料">
    <div data-page-chrome className="wb-toolbar process-toolbar process-filters"><span>项目</span><ProjectPicker label="过程资料项目" projects={candidates} selected={candidates.filter(p=>p.warehouse_name===warehouse).map(p=>p.id)} pick={ids=>{const p=candidates.find(p=>p.id===ids[0]);if(p?.warehouse_name){setWarehouse(p.warehouse_name);saves.clearFeedback();}}} disabled={paused||projects.isPending||projects.isError||query.isPending} />
      <div className="wb-toolbar-actions">
        {tab!==2&&matrix&&<div className="process-history"><label>增加历史月份 <Input type="month" aria-label="增加历史月份" max="2025-11" value={newMonth} onChange={e=>setNewMonth(e.target.value)} /></label><Button htmlType="button" disabled={disabled||!/^\d{4}-(0[1-9]|1[0-2])$/.test(newMonth)||newMonth>'2025-11'||displayRows.some(row=>row.ym===newMonth)} onClick={()=>{setExtraMonths(current=>({...current,[warehouse]:[...(current[warehouse]??[]),newMonth]}));setNewMonth('');}}>增加月份</Button><span>填写金额后保存月份</span></div>}
        <ProcessExport owner={me ? `${me.id}:${me.account}` : 'anonymous'} projects={candidates.filter(p=>p.id>0)} current={warehouse} tab={tab} paused={paused} reason={reason} />
      </div>
    </div>
    <div data-page-chrome className="wb-toolbar process-tabs"><Segmented aria-label="过程资料表" value={tab} options={tabLabels.map((label,value)=>({label:value===2?<span>{label}{matrix&&<span className="process-diff-count">{matrix.diffs.length}</span>}</span>:label,value}))} onChange={value=>setTab(Number(value))} disabled={paused} />{Object.values(drafts).some(draft=>draft.error)&&<span>有未保存的修改，请查看对应金额格。</span>}</div>
    <ReadStatusLane phase={readState} announce="正在读取过程资料…" className="process-read-status">
      {(readState==='error'||readState==='stale')&&<ReadFailure read={query}/>}
      {projects.isError&&<ReadFailure read={projects} label="项目清单" retained="项目清单更新未成功，保留上次结果。"/>}
    </ReadStatusLane>
    {uncertain&&<div className="notice" role="alert">{error||'保存结果待核实，请重读核对；输入已保留。'}<Button htmlType="button" disabled={paused||busy||query.isFetching} onClick={()=>void reread()}>重读核对</Button></div>}
    {uncertain&&<div className="notice process-uncertain" role="alert">{attempt.current&&<p>{name(attempt.current.warehouse)}，{attempt.current.ym} {matrixColumns.find(column=>column.field===attempt.current!.column)?.label}，本次输入：{attempt.current.value.trim()?displayAmount(attempt.current.value):'留空'}。</p>}<p>{query.isFetching?'正在重新核对…':verified?'已重读，请对照当前金额和本次输入核对结果。':'保存结果待核实，核对前暂停后续保存。'}</p><Button htmlType="button" disabled={paused||!me||busy||!verified||query.isFetching||query.isError||projects.isError} onClick={confirmResult}>已核对，保留输入继续</Button></div>}
    <FirstReadRegion className={pageLayout === 'fill' ? 'page-fill-stage' : undefined} phase={query.data !== undefined ? 'content' : readState==='error' ? 'error' : 'pending'} canPublish={!query.data?.projects.length || Boolean(warehouse)} placeholder={<div className={readBodyClass}><ReadPlaceholder rows={6} quiet={readState==='error'} /></div>}>
    {matrix?<>
      {tab===2?<DifferenceGrid matrix={matrix} warehouse={warehouse} scale={scale} active={active} />:<>
      <ProcessCells.Provider value={{saves,warehouse,disabled:editingDisabled,detail:detailSource,actions:{change,save,beforeActivate}}}>
        <MatrixGrid matrix={matrix} rows={displayRows} kind={kind} warehouse={warehouse} scale={scale} sources={query.data?.sources[warehouse]} errors={errors}/>
      </ProcessCells.Provider></>}
    </>:<div className={readBodyClass}>{regionBody}</div>}
    </FirstReadRegion>
    <DialogPresence>{confirmation&&<BusinessModal open={active&&!blocked} titleId="process-source-title" requestClose={closing.requestClose} className="process-source-dialog"><DialogContents title={source?'确认保存机械费':'确认手填机械费'} titleId="process-source-title" closing={closing}>
      <p>{name(warehouse)}，{source?.draft.ym??activation?.ym} {matrixColumnByField.get(source?.draft.column??activation?.column??'')?.label}</p>
      <p>该项目本月已有机械明细。保存手填金额后，原明细保留。</p>
      {source&&<p>原金额 {source.draft.expected===null?'未录入':show(source.draft.expected)+' 元'} → 新金额 {source.draft.value.trim()?show(source.draft.value)+' 元':'留空'}</p>}
      {activation&&<p>原金额 {activation.amount===null?'未录入':show(activation.amount)+' 元'}</p>}
      <div className="dialog-actions"><Button htmlType="button" disabled={busy} onClick={closing.requestClose}>取消</Button>
        {source?<Button htmlType="button" type="primary" loading={busy} disabled={disabled} onClick={confirmSave}>确认保存</Button>
          :<Button htmlType="button" type="primary" disabled={disabled} onClick={()=>closeConfirmation(true)}>继续编辑</Button>}
      </div>
    </DialogContents></BusinessModal>}</DialogPresence>
  </section>;
}

type MatrixRow=ProcessRow&{rowkind?:'total'|'segments'};
type HoverTip=HoverGroupSummary&{left:number;top:number;placement:'above'|'below'};
function MatrixHeader(p:IHeaderParams){useLayoutEffect(()=>{const label=p.column.getColDef().headerTooltip;p.eGridHeader.setAttribute('aria-label',typeof label==='string'?label:p.displayName);},[p]);return <span>{p.displayName}</span>;}
function MatrixCell(p:ICellRendererParams<MatrixRow>&{adjusted?:(row:MatrixRow|undefined,field:string)=>boolean}){
  const row=p.data!,field=p.colDef!.field!;
  if(row.rowkind==='segments'){
    if(!row[field])return '';
    const [label,...amount]=String(row[field]).split(' ');
    return <span className="process-segment-total"><span>{label}</span>{' '}<span>{amount.join(' ')}</span></span>;
  }
  if(p.node.rowPinned)return show(row[field]);
  const column=matrixColumnByField.get(field)!;return field.startsWith('mech_')?<MechanicalCell data={row} column={field}/>:<MaterialCell data={row} column={field} label={column.label} adjusted={Boolean(p.adjusted?.(row,field))}/>;
}
const matrixRowId=(row:MatrixRow)=>row.ym;
const MatrixGrid=memo(function MatrixGrid({matrix,rows,kind,warehouse,scale,sources,errors}:{
  matrix:ProcessData['matrices'][string]; rows:ProcessRow[]; kind:'raw'|'adjusted'; warehouse:string;
  scale:number; sources:ProcessData['sources'][string]|undefined; errors:string;
}){
  const measurement=useMemo(()=>{
    const messages=new Map<string,string>(JSON.parse(errors));
    const fixedHeight = matrixColumns.filter(column => !column.segment && !rows.some(row =>
      messages.has(keyOf(warehouse,row.ym,column.field)) || sources?.[row.ym]?.[column.field]?.mode === 'detail'
    )).map(column => column.field);
    return {fixedHeight,signature:(row:MatrixRow,column:string,pinned:boolean)=>{
      if (pinned) return JSON.stringify(row);
      if (column === companyRentalColumn && row.mech_0_source === 'unconfirmed') return unconfirmedRentalHint;
      if (column === companyRentalColumn || !column.startsWith('mech_') && row.materialEditable!=='yes') return row[column]==null?'empty':'amount';
      return JSON.stringify(['amount',messages.get(keyOf(warehouse,row.ym,column))??'',sources?.[row.ym]?.[column]?.mode==='detail']);
    }};
  },[errors,warehouse,sources,rows]);
  const totals=useMemo<MatrixRow[]>(()=>[
    {...matrix.totals[kind],ym:'合计',rowkind:'total'} as MatrixRow,
    {...Object.fromEntries(dataKeys.map(field=>[field,null])),ym:'总求和（本表）',rowkind:'segments',...Object.fromEntries([0,5,10,14].map((start,index)=>[matrixColumns[start]!.field,['入库合计','出库合计','机械合计','不含税合计'][index]+' '+show(matrix.segments[kind][index]!.total)]))} as MatrixRow,
  ],[matrix,kind]);
  const columns=useMemo<(ColDef<MatrixRow>|ColGroupDef<MatrixRow>)[]>(()=>{
    const rawByMonth=new Map(matrix.raw.map(row=>[row.ym,row]));
    const isAdjusted=(row:MatrixRow|undefined,field:string)=>{
      if(kind!=='adjusted'||!row||field.startsWith('mech_'))return false;
      const raw=rawByMonth.get(row.ym);
      return Boolean(raw&&raw[field]!==row[field]);
    };
    return [
      {field:'ym',headerName:'核算月',pinned:'left',...fixedWidth(112,scale)},
      ...([['入库',0,5,''],['出库',5,10,' process-group-tint'],['机械',10,14,''],['机械（不含税）',14,16,' process-group-tint']] as const).map(([name,start,end,tint])=>({
        headerName:name,headerClass:'process-segment'+tint,
        children:matrixColumns.slice(start,end).map((column,index):ColDef<MatrixRow>=>({
          field:column.field,headerName:column.header,headerTooltip:column.label,headerClass:(column.segment?'process-segment':'')+tint,
          headerComponentParams:{innerHeaderComponent:MatrixHeader},
          ...numberColumnWidth([...rows.map(row=>column.field===companyRentalColumn && row.mech_0_source==='unconfirmed'
            ? unconfirmedRentalHint : show(row[column.field])),show(matrix.totals[kind][column.field])],scale,column.field!==companyRentalColumn,1),
          wrapText:false,
          cellClass:p=>'money'+tint+(column.segment?' process-segment':'')+(isAdjusted(p.data,column.field)?' process-adjusted':''),
          colSpan:layoutCallback(p=>p.data?.rowkind==='segments'&&index===0?end-start:1),
          cellRenderer:MatrixCell,
          cellRendererParams:{adjusted:isAdjusted},
        })),
      })),
    ];
  },[matrix,rows,kind,scale]);
  const [hoverTip,setHoverTip]=useState<HoverTip|null>(null);
  useEffect(()=>{setHoverTip(null);},[warehouse,kind,rows]);
  const clearHoverTip=useCallback(()=>setHoverTip(null),[]);
  const handleCellMouseOver=useCallback((event:CellMouseOverEvent<MatrixRow>)=>{
    if(event.node.rowPinned||!event.data||event.data.rowkind){setHoverTip(null);return;}
    const field=event.colDef.field;
    if(!field){setHoverTip(null);return;}
    const summary=hoverGroupSummary(event.data,field);
    if(!summary){setHoverTip(null);return;}
    const target=event.event?.target instanceof Element?event.event.target:null;
    if(target?.closest('.read-mode-cell-editor')){setHoverTip(null);return;}
    const cell=target?.closest<HTMLElement>('.ag-cell')??null;
    if(!cell||cell.querySelector('input')){setHoverTip(null);return;}
    const rect=cell.getBoundingClientRect();
    const placement=rect.top<72?'below':'above';
    const margin=Math.min(120,window.innerWidth/2);
    const left=Math.min(Math.max(rect.left+rect.width/2,margin),window.innerWidth-margin);
    const top=placement==='above'?rect.top-8:rect.bottom+8;
    setHoverTip(current=>current&&current.ym===summary.ym&&current.key===summary.key
      &&current.total===summary.total&&current.placement===placement
      &&Math.abs(current.left-left)<1&&Math.abs(current.top-top)<1
      ?current:{...summary,left,top,placement});
  },[]);
  return <div className="process-matrix-scroll page-fill-stage" role="region" aria-label="过程资料月度表，可横向滚动"
    onMouseLeave={clearHoverTip} onFocusCapture={clearHoverTip} onPointerDownCapture={clearHoverTip} onWheel={clearHoverTip}>
    <BusinessGrid table="process-matrix" className="process-matrix-view" gridClassName="process-matrix" label={tabLabels[kind==='raw'?0:1]+'，金额单位：元'} domLayout="normal" rows={rows} totals={totals} columns={columns} measurement={measurement} rowId={matrixRowId} scope={warehouse+':'+kind} scale={scale} rowMinimum={56*scale} style={{height:'100%'}} grid={{overlayNoRowsTemplate:'当前项目没有月度记录',groupHeaderHeight:34*scale,rowBuffer:1,onCellMouseOver:handleCellMouseOver,onBodyScroll:clearHoverTip}}/>
    {hoverTip&&createPortal(<div className="process-hover-sum" role="tooltip" data-placement={hoverTip.placement} style={{left:hoverTip.left,top:hoverTip.top}}>
      <span className="process-hover-sum-label">{hoverTip.ym} {hoverTip.label}</span>
      <strong className="process-hover-sum-value">{hoverTip.total??'—'}</strong>
    </div>,document.body)}
  </div>;
});
function DifferenceGrid({matrix,warehouse,scale,active}: {
  matrix: ProcessData['matrices'][string]; warehouse: string; scale: number; active: boolean;
}) {
  const root = useRef<HTMLDivElement>(null);
  const diffRows = matrix.diffs;
  const scroll = diffRows.length > autoHeightDiffLimit;
  const [scrollbar, setScrollbar] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    if (!scroll) return;
    const grid = root.current, stage = grid?.parentElement, page = grid?.closest<HTMLElement>('.page-view');
    if (!grid || !stage || !page || !scrollbar) return;
    // constraint: AG Grid subtracts the native vertical scrollbar from the available column width.
    const fitScrollbar = () => {
      const room = page.getBoundingClientRect().left + page.clientLeft + page.clientWidth - stage.getBoundingClientRect().right;
      const width = scrollbar.matches('.ag-hidden,.ag-invisible') ? 0 : scrollbar.offsetWidth;
      grid.style.setProperty('--difference-scrollbar', Math.min(width, Math.max(0, room)) + 'px');
    };
    const observer = new ResizeObserver(fitScrollbar);
    observer.observe(stage);
    observer.observe(scrollbar);
    fitScrollbar();
    return () => { observer.disconnect(); grid.style.removeProperty('--difference-scrollbar'); };
  }, [scroll, scrollbar]);
  const diffTotals = useMemo<DifferenceSummary[]>(() => [{id:-1,doc_no:'合计',before:matrix.diff_totals.before ?? null,after:matrix.diff_totals.after ?? null,delta:matrix.diff_totals.delta ?? null}], [matrix]);
  const presentation = useGridPresentation({table:'process-differences',root,active,rows:diffRows,totals:diffTotals,columns:differenceColumns,rowId:differenceRowId,scale,
    measurement:differenceMeasurement,contentWidths:{rows:diffRows,totals:diffTotals},scope:warehouse,identity:warehouse});
  return <PreparedGrid presentation={presentation} className={scroll ? 'process-grid page-fill-stage' : 'process-grid'} grid={{domLayout:scroll ? 'normal' : 'autoHeight',theme:gridTheme,
    onGridReady:()=>setScrollbar(root.current?.querySelector('.ag-body-vertical-scroll') ?? null),
    getRowId:p=>String(p.data.id),defaultColDef:{resizable:true,sortable:false,suppressMovable:true,wrapHeaderText:true},suppressScrollOnNewData:true,suppressColumnVirtualisation:true,overlayNoRowsTemplate:'当前项目没有调整差异',animateRows:false}} />;
}
