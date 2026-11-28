import { layoutCallback } from './grid-layout-callback';
import { DialogPresence } from './workspace-motion';
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Button, Checkbox, Input, Select } from 'antd';
import { requestJson } from './api';
import type { Identity } from './api';
import { randomUUID } from './random-id';
import { body } from './notices-api';
import { MechanicalDialog } from './mechanical-details';
import { detailSum, historyInitialization, mechanicalMoney as money, readI8Preview, readWorkResult } from './mechanical-api';
import type { Workbench, Relation, SourceRow, Discovery, Matter, I8Preview, HistoryBase, HistoryBaseDraft } from './mechanical-api';
import { useHistoryGuard } from './history';
import { BoundedGrid } from './bounded-grid';
import { I8FetchActions, I8FetchStatus, useI8FetchAction } from './i8-fetch';
import { numberColumnWidth, textWidth } from './grid';
import { EllipsisText } from './grid-text';
import type { ColDef,ColGroupDef } from 'ag-grid-community';
import { PageActivity } from './page-activity';

const kinds = [['usage','班组使用累计'],['project','项目结算累计'],['team','班组审批累计']] as const;
function ReconciledDetails({ count, children }: { count: number; children: ReactNode }) {
  const active = useContext(PageActivity), [open, setOpen] = useState(false);
  return <details onToggle={event=>setOpen(event.currentTarget.open)}><summary>已对平／已忽略（{count}）</summary>
    <PageActivity.Provider value={active && open}>{children}</PageActivity.Provider>
  </details>;
}
const metadataLabels: Record<string,string> = {origin:'关联月份',due:'约定月份',amount:'约定金额',mode:'处理方式',evidence:'依据',status:'历史状态',flow:'核查进度',reply:'项目回复'};
const AdoptionSelection=createContext<{selected:string[];disabled:boolean;label:(warehouse:string)=>string;toggle:(warehouse:string,checked:boolean)=>void}>(null!);
function AdoptionCheckbox({data:project}:{data:I8Preview['projects'][number]}) {
  const controls=useContext(AdoptionSelection);
  return <Checkbox aria-label={'采用'+controls.label(project.warehouse)} checked={controls.selected.includes(project.warehouse)} disabled={!project.complete||controls.disabled} onChange={e=>controls.toggle(project.warehouse,e.target.checked)}/>;
}
const text = (value: unknown) => typeof value === 'string' ? value : value == null ? '未取得' : JSON.stringify(value);
const nonzero = (value: string | null | undefined) => value != null && Number(value) !== 0;
function snapshotTime(value: string | null | undefined) {
  if (!value) return;
  const date = /(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? new Date(value) : null;
  if (!date || !Number.isFinite(date.getTime())) return value;
  const stamp = date.toISOString();
  return <time dateTime={value} title={value}><span style={{whiteSpace:'nowrap'}}>{stamp.slice(0, 10)}</span>{' '}<span style={{whiteSpace:'nowrap'}}>{stamp.slice(11, 19)} UTC</span></time>;
}
function change(before: string | null | undefined, after: string | null | undefined, complete: boolean) {
  if (!complete || after == null) return '待核实';
  if (before == null) return '首次取得';
  const difference = detailSum([after, before.startsWith('-') ? before.slice(1) : '-'+before]);
  return difference === '0.00' ? '未变化' : `${difference?.startsWith('-') ? '' : '+'}${money(difference)}`;
}
function Sources({ sources = {} }: { sources?: Record<string,SourceRow[]> }) {
  return <>{kinds.map(([kind,label])=><details key={kind}><summary>{label}（{sources[kind]?.length??0}条）</summary><BoundedGrid maxHeight="calc(260px * var(--fscale))" minRows={3} table={'mechanical-sources-'+kind} className="mechanical-modal-table" label={label+'单据'} rows={sources[kind]??[]} rowId={row=>String(row.id)} columns={[
    {colId:'bill',headerName:'单号',valueGetter:layoutCallback(p=>p.data!.bill||p.data!.id)},
    {colId:'period',headerName:'来源周期',valueGetter:layoutCallback(p=>p.data!.periodName||p.data!.periodKey||'未可靠映射')},
    {colId:'amount',headerName:'本期结算额',...numberColumnWidth((sources[kind]??[]).map(row=>money(row.amount))),cellClass:'money',valueGetter:layoutCallback(p=>money(p.data!.amount))},
    {colId:'approval',headerName:'本期审批额',...numberColumnWidth((sources[kind]??[]).map(row=>money(row.approval))),cellClass:'money',valueGetter:layoutCallback(p=>money(p.data!.approval))},
  ]}/></details>)}</>;
}
export function MechanicalWork({ me, data, warehouses, label, writable, busy, paused, operate, refresh, added }: {
  me: Identity | null; data: Workbench; warehouses: string[]; label: (warehouse:string)=>string; writable:boolean; busy:boolean; paused:boolean;
  operate:(action:()=>Promise<void>)=>Promise<void>; refresh:()=>Promise<boolean>; added:(warehouse:string)=>void;
}) {
  const scale=Number(getComputedStyle(document.documentElement).getPropertyValue('--fscale'))||1;
  const [filter,setFilter]=useState<'pending'|'findings'|'all'>('pending');
  const [dialog,setDialog]=useState<'fetch'|'history'|'initialize'|'matters'|'edit'|'discovery'|null>(null);
  const [warehouse,setWarehouse]=useState('');
  const [preview,setPreview]=useState<I8Preview|null>(null);
  const [selected,setSelected]=useState<string[]>([]);
  const [allowReduction,setAllowReduction]=useState(false),[reason,setReason]=useState('');
  const [matter,setMatter]=useState<Partial<Matter>>({}),[discovery,setDiscovery]=useState<Discovery|null>(null),[note,setNote]=useState('');
  const [historyBase,setHistoryBase]=useState<HistoryBase|null>(null);
  const [historyDraft,setHistoryDraft]=useState<HistoryBaseDraft>({base_month:'',zero:'',monthly:'',internal:'',i6:'',note:''});
  const historyDirty=dialog==='initialize'&&Object.values(historyDraft).some(Boolean);
  const [feedback,setFeedback]=useState('');
  const [feedbackKind,setFeedbackKind]=useState<'success'|'error'>('success');
  function failed(message:string){setFeedbackKind('error');setFeedback(message);}
  const [working,setWorking]=useState(false);
  const lock=useRef(false),mounted=useRef(true);
  const scopeKey=JSON.stringify(warehouses),currentScope=useRef(scopeKey);currentScope.current=scopeKey;
  const fetchRefreshed=useRef(false);
  const fetchAction=useI8FetchAction({me,paused,source:'mechanical',scopeKey,refresh:async()=>{
    fetchRefreshed.current=await refresh();
    if(!fetchRefreshed.current)throw new Error('未能重读机械费核对数据。');
  }});
  const blocked=busy||working||fetchAction.busy;
  const fetchBlocked=!writable||blocked||fetchAction.unavailable;
  function closeFetch(){fetchAction.cancelWaiting();fetchAction.cancelKick();setDialog(null);}
  useHistoryGuard('mechanical-history-base',()=>working?'累计起点正在保存，请稍候。':historyDirty?'请先处理累计起点未保存的修改。':'');
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  useEffect(()=>{setDialog(null);setPreview(null);setSelected([]);setFeedback('');},[scopeKey]);
  const findings=data.discoveries.filter(d=>d.status==='pending');
  const relations=(wh:string)=>data.relations.filter(r=>r.warehouse===wh);
  const documents=(wh:string)=>data.billDifferences.filter(d=>d.warehouse===wh);
  const matters=(wh:string)=>data.matters.filter(m=>m.warehouse===wh);
  function hasData(wh:string) {
    return relations(wh).some(r=>r.left!=null||r.right!=null||r.recorded_total!=null)||documents(wh).length>0||data.effective.some(e=>e.warehouse===wh&&Object.values(e.values).some(v=>v!=null))||data.details.some(d=>d.warehouse===wh&&d.rows.length>0)||data.i8.some(s=>s.warehouse===wh&&Object.values(s.sources).some(rows=>rows.length>0));
  }
  const pending=(wh:string)=>(hasData(wh)&&relations(wh).some(r=>r.pending==null||nonzero(r.pending)))||documents(wh).some(d=>!d.ignored)||matters(wh).some(m=>!m.completed);
  const scope=filter==='findings'?data.warehouses.filter(wh=>findings.some(d=>d.warehouse===wh)):warehouses;
  const rows=filter==='pending'?scope.filter(pending):scope;
  const normal=filter==='pending'?scope.filter(wh=>hasData(wh)&&!pending(wh)):[];
  function open(next:typeof dialog,wh='') {if(blocked)return;setFeedback('');setWarehouse(wh);setDialog(next);}
  function initialize(wh:string) {
    const base=data.history_bases.find(item=>item.warehouse===wh&&item.can_initialize);
    if(!base||!writable||blocked)return;
    setHistoryBase(base);setHistoryDraft({base_month:'',zero:'',monthly:'',internal:'',i6:'',note:''});open('initialize',wh);
  }
  async function post(action:string,payload:Record<string,unknown>) {
    readWorkResult(await requestJson('/api/m06/workbench/'+action,{method:'POST',...body(payload)}),action,payload);
  }
  async function commit(action:()=>Promise<unknown>, message:string, after?:()=>void) {
    if(!writable||blocked||lock.current)return;
    lock.current=true;setWorking(true);const scope=scopeKey;
    try {await operate(async()=>{
      setFeedback('');
      try {await action();if(!mounted.current||currentScope.current!==scope){await refresh();return;}after?.();setFeedbackKind('success');setFeedback(message);if(!await refresh()&&mounted.current&&currentScope.current===scope)failed(message+' 重新读取失败，请先重新读取。');}
      catch(error){await refresh();if(mounted.current&&currentScope.current===scope)failed(error instanceof Error?error.message:'操作未完成，请重新核对后再试。');}
    });}finally{lock.current=false;if(mounted.current)setWorking(false);}
  }
  function ignore(row:Relation,undo:boolean) {
    void commit(()=>post('ignore',{warehouse:row.warehouse,relation:row.relation,revision:row.revision,raw:row.raw,i8_revision:row.i8_revision,undo}),undo?'已恢复差额提醒。':'已留底忽略金额，以后只提示新增差额。');
  }
  async function fetchPreview(wh='') {
    if(fetchBlocked||fetchAction.kickMessage||lock.current)return;
    const scope=scopeKey;
    setWarehouse(wh);setDialog('fetch');setPreview(null);setSelected([]);setAllowReduction(false);setReason('');
    setFeedback('');
    if(fetchAction.pending)fetchAction.acknowledge();
    fetchRefreshed.current=false;
    await fetchAction.run({
      path:'/api/m06/workbench/i8-fetch',
      payload:{request_id:randomUUID()},
      parse:readI8Preview,
      operate,
      onSuccess: result => {
        if(!fetchRefreshed.current||!mounted.current||currentScope.current!==scope)return;
        setPreview(result);setSelected(result.projects.filter(p=>p.complete&&(!wh||p.warehouse===wh)).map(p=>p.warehouse));
      },
    });
  }
  function table(items:string[]) {
    type WorkRow={warehouse:string};
    const columns:(ColDef<WorkRow>|ColGroupDef<WorkRow>)[]=[
      {colId:'project',headerName:'项目',pinned:'left',...textWidth(180,260,scale),valueGetter:layoutCallback(p=>label(p.data!.warehouse)),cellRenderer:({data}:{data:WorkRow})=>{const wh=data.warehouse,row=relations(wh).find(r=>r.relation==='report');return <><EllipsisText text={label(wh)}/>{row?.fetched_at?<small>已采用 {snapshotTime(row.fetched_at)}</small>:<small>{hasData(wh)?'i8尚未采用':'尚未录入'}</small>}{row?.i8_checked_at&&<small>本次检查 {snapshotTime(row.i8_checked_at)}{row.i8_source_status==='no-records'?'，来源无记录':''}</small>}{filter==='findings'&&findings.filter(d=>d.warehouse===wh).map(d=><Button key={d.id} className="mechanical-link" disabled={blocked} onClick={()=>{setDiscovery(d);setNote(d.note||'');open('discovery',wh);}}>{d.kind==='first'?'首次取数，核实':'取数变化，核实'}</Button>)}</>;}},
      ...(['report','internal'] as const).map(relation=>({headerName:relation==='report'?'报表核对':'i8内部核对',children:(['left','right','pending'] as const).map((field,index):ColDef<WorkRow>=>({
        colId:relation+'-'+field,headerName:relation==='report'?['报表费用累计','班组使用累计（含i6历史数据）','待处理差额'][index]!:['班组使用累计','项目结算＋班组审批','待处理差额'][index]!,
        ...numberColumnWidth(items.map(wh=>money(relations(wh).find(r=>r.relation===relation)?.[field]))),
        minWidth:Math.max((field==='pending'?150:108)*scale,numberColumnWidth(items.map(wh=>money(relations(wh).find(r=>r.relation===relation)?.[field]))).minWidth),cellClass:'money',
        autoHeight:field==='pending',
        valueGetter:layoutCallback(p=>money(relations(p.data!.warehouse).find(r=>r.relation===relation)?.[field])),
        cellRenderer:({data}:{data:WorkRow})=>{
          const wh=data.warehouse,row=relations(wh).find(r=>r.relation===relation);
          if(field==='left'&&relation==='report'&&row?.left==null)return <><span>累计起点待补</span>{row?.recorded_total!=null&&<small>已录入 {money(row.recorded_total)}（{row.recorded_months.join('、')}）</small>}</>;
          if(field==='right'&&relation==='report'&&row?.right==null)return <>{money(row?.right)}{row?.i8_usage!=null&&<small>已采用i8 {money(row.i8_usage)}</small>}{row?.i6==null&&<small>固定i6待补</small>}</>;
          if(field!=='pending')return money(row?.[field]);
          return <div className={`mechanical-pending-cell${nonzero(row?.pending)?' mechanical-difference':''}`}><span>{money(row?.pending)}</span>{row?.pending==null?<small>{row?.missing_reasons.length?row.missing_reasons.join('；'):hasData(wh)?'来源待核实':'尚未录入'}</small>:nonzero(row.pending)?<Button className="mechanical-link" disabled={!writable||blocked} onClick={()=>ignore(row,false)}>忽略新增差额</Button>:nonzero(row.ignored)?<Button className="mechanical-link" disabled={!writable||blocked} onClick={()=>ignore(row,true)}>已忽略，撤销</Button>:null}</div>;
        },
      }))})),
      {colId:'documents',headerName:'结算／审批不同',minWidth:180,initialFlex:1,cellRenderer:({data}:{data:WorkRow})=>{const wh=data.warehouse;return <>{documents(wh).map(document=><div className={document.ignored?'':'mechanical-difference'} key={document.fact}><div>结 {money(document.settlement)}<br/>审 {money(document.approval)}</div><Button className="mechanical-link" disabled={!writable||blocked} onClick={()=>void commit(()=>post('document-ignore',{warehouse:wh,document_id:document.document_id,fact:document.fact,revision:document.revision,undo:document.ignored}),document.ignored?'已恢复该单差额提醒。':'已忽略该单这次结算／审批差额。')}>{document.ignored?'已忽略，撤销':'忽略此单差额'}</Button><small>{document.bill||document.id}，{document.periodName||document.periodKey||'周期未取得'}</small></div>)}</>;}},
      {colId:'matters',headerName:'跟进事项',cellRenderer:({data}:{data:WorkRow})=><><Button className="mechanical-link" disabled={blocked} onClick={()=>open('matters',data.warehouse)}>{matters(data.warehouse).some(m=>!m.completed)?matters(data.warehouse).filter(m=>!m.completed).length+'项未完成':'记录跟进'}</Button><small><EllipsisText text={matters(data.warehouse).find(m=>!m.completed)?.text??''}/></small></>},
      {colId:'actions',headerName:'操作',minWidth:160,cellRenderer:({data:entry}:{data:WorkRow})=>{const wh=entry.warehouse;return <><Button disabled={fetchBlocked} onClick={()=>void fetchPreview(wh)}>更新i8</Button>{data.history_bases.some(base=>base.warehouse===wh&&base.can_initialize)&&<Button disabled={!writable||blocked} onClick={()=>initialize(wh)}>补齐累计起点</Button>}{filter==='findings'&&!warehouses.includes(wh)&&<Button disabled={!writable||blocked} onClick={()=>void commit(()=>post('settings',{revision:data.settings.revision,shown_projects:[...new Set([...data.shown,wh])]}),'已加入显示名单，金额保持原样。',()=>added(wh))}>加入显示</Button>}</>;}},
    ];
    return <div className="mechanical-work-table"><BoundedGrid maxHeight="52dvh" minRows={3} table="mechanical-reconciliation" label={items===normal?'已对平／已忽略':'当前累计核对'} rows={items.map(warehouse=>({warehouse}))} rowId={row=>row.warehouse} columns={columns} grid={{overlayNoRowsTemplate:'当前范围没有此类项目。'}}/></div>;
  }
  const reduction=preview?.projects.some(p=>selected.includes(p.warehouse)&&p.reduction)??false;
  const reviewProjects=preview?.projects??[];
  const initialization=historyInitialization(historyBase??undefined,historyDraft);
  const fetchStatus=<><I8FetchStatus action={fetchAction} me={me} alwaysShowMode/>{fetchAction.pending&&!fetchAction.busy&&<p className="notice" role="alert">本次预览结果未确认，尚未自动采用。可点击抓取重新获取预览，再选择需要采用的项目。</p>}</>;
  return <div className="mechanical-work">
    <div className="mechanical-work-tools"><div role="group" aria-label="核对筛选">{([['pending','待处理'],['findings',`取数变化（${findings.length}）`],['all','全部显示项目']] as const).map(([id,name])=><Button key={id} disabled={blocked} aria-pressed={filter===id} onClick={()=>setFilter(id)}>{name}</Button>)}</div><div><Button disabled={blocked} onClick={()=>open('history')}>i6历史数据</Button><Button disabled={fetchBlocked} onClick={()=>void fetchPreview()}>抓取i8</Button></div></div>
    <p className="muted">核对当前累计，不随查看月份截断。累计差额与单据差额分别处理。</p>
    {dialog!=='fetch'&&fetchStatus}
    {filter==='findings'&&findings.some(d=>!d.warehouse)&&<><h3>归属待确认</h3><div className="mechanical-work-table"><BoundedGrid maxHeight="52dvh" minRows={3} table="mechanical-unmapped" label="归属待确认" rows={findings.filter(d=>!d.warehouse)} rowId={d=>String(d.id)} columns={[
      {colId:'project',headerName:'i8项目',valueGetter:layoutCallback(p=>p.data!.projectName||p.data!.projectId)},
      ...kinds.map(([kind,name])=>({colId:kind,headerName:name,...numberColumnWidth(findings.filter(d=>!d.warehouse).map(d=>money(d.totals?.[kind]))),cellClass:'money',valueGetter:layoutCallback((p:{data:Discovery|undefined})=>money(p.data!.totals?.[kind]))})),
      {colId:'actions',headerName:'操作',cellRenderer:({data:d}:{data:Discovery})=><Button disabled={blocked} onClick={()=>{setDiscovery(d);setNote(d.note||'');open('discovery');}}>核实发现</Button>},
    ]}/></div></>}
    {table(rows)}{normal.length>0&&<ReconciledDetails count={normal.length}>{table(normal)}</ReconciledDetails>}
    {feedback&&!dialog&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}
    <DialogPresence>{dialog&&<MechanicalDialog layout={dialog==='fetch'||dialog==='history'||dialog==='matters'?'pane':'scroll-body'} className={dialog==='fetch'?'mechanical-i8-dialog':dialog==='initialize'?'mechanical-history-base-dialog':dialog==='edit'||dialog==='discovery'?'mechanical-note-dialog':''} title={dialog==='fetch'?(warehouse?'更新本项目i8累计':'抓取 i8，累计变化核对'):dialog==='history'?'i6历史数据':dialog==='initialize'?'补齐累计起点，'+label(warehouse):dialog==='matters'?'跟进事项，'+label(warehouse):dialog==='edit'?(matter.id?'处理跟进事项':'新增跟进事项'):'取数变化，'+(discovery?.warehouse?label(discovery.warehouse):discovery?.projectName||discovery?.projectId||'')} busy={blocked} dirty={historyDirty} paused={paused} close={dialog==='fetch'?closeFetch:()=>setDialog(null)}>{requestClose=><>
      {dialog==='fetch'&&(!preview?<>{fetchStatus}{fetchAction.kickMessage
        ? <I8FetchActions action={fetchAction} close={closeFetch} canRun={!fetchBlocked} onRun={()=>void fetchPreview(warehouse)} />
        : <>{!blocked&&!fetchAction.waiting&&<p>本次未取得可采用的预览。</p>}<div className="dialog-actions"><Button disabled={blocked} onClick={closeFetch}>关闭</Button>{fetchAction.waiting
          ? <Button onClick={fetchAction.cancelWaiting}>取消等待</Button>
          : !blocked&&<Button disabled={fetchBlocked} onClick={()=>void fetchPreview(warehouse)}>重新获取预览</Button>}</div></>}</>:<>
        <p>已读取班组使用 {preview.counts.usage} 条、项目结算 {preview.counts.project} 条、班组消耗 {preview.counts.team} 条。确认只更新勾选项目。</p>
        <AdoptionSelection.Provider value={{selected,disabled:!writable||blocked,label,toggle:(warehouse,checked)=>setSelected(previous=>checked?[...new Set([...previous,warehouse])]:previous.filter(wh=>wh!==warehouse))}}><BoundedGrid fill minRows={4} table="mechanical-i8-review" className="mechanical-modal-table mechanical-i8-review" label="i8累计采用预览" rows={reviewProjects} rowId={p=>p.warehouse} columns={[
      {colId:'pick',headerName:'采用',minWidth:60,maxWidth:80,cellRenderer:AdoptionCheckbox},
      {colId:'project',headerName:'项目',valueGetter:layoutCallback(p=>label(p.data!.warehouse))},
      ...kinds.map(([kind,name])=>({headerName:name,children:(['old','new','delta'] as const).map((field,index)=>({colId:kind+'-'+field,headerName:['原值','本次取得','变化额'][index]!,...numberColumnWidth(reviewProjects.map(p=>field==='old'?money(p.before?.totals?.[kind]):field==='new'?money(p.totals[kind]):change(p.before?.totals?.[kind],p.totals[kind],p.complete))),cellClass:'money',valueGetter:layoutCallback((p:{data:I8Preview['projects'][number]|undefined})=>field==='old'?money(p.data!.before?.totals?.[kind]):field==='new'?money(p.data!.totals[kind]):change(p.data!.before?.totals?.[kind],p.data!.totals[kind],p.data!.complete))}))})),
      {colId:'status',headerName:'状态',minWidth:200,valueGetter:layoutCallback(p=>{const row=p.data!;return (row.source_status==='no-records'?'本次来源无记录，未按0采用':!row.complete?'来源未齐，保留旧值':row.reduction?'含减少，需核实':!row.before||!Object.keys(row.before).length?'首次发现':row.changed?'单据或金额有变化':'未变化')+(row.missing.length?'，单据减少 '+row.missing.length+' 条':'');})},
    ]}/></AdoptionSelection.Provider>
        {!reviewProjects.length&&<p>本次没有可采用的项目。</p>}{preview.unmapped_projects.length>0&&<p>发现 {preview.unmapped_projects.length} 个未对应档案的项目；在“取数变化”核实来源。</p>}
        {reduction&&<div className="mechanical-reduction-fields"><label><Checkbox checked={allowReduction} disabled={blocked} onChange={e=>setAllowReduction(e.target.checked)}/>已核实查询范围及单据减少</label><label>减少采用依据<Input.TextArea value={reason} disabled={blocked} onChange={e=>setReason(e.target.value)}/></label></div>}
        {feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}
        <div className="dialog-actions"><Button disabled={blocked} onClick={()=>setDialog(null)}>暂不采用</Button><Button type="primary" disabled={!writable||blocked||!selected.length||(reduction&&(!allowReduction||!reason.trim()))} onClick={()=>void commit(()=>post('i8-confirm',{preview_id:preview.preview_id,warehouses:selected,allow_reduction:allowReduction,reduction_reason:reason}),'已更新所选项目的i8累计。',()=>{setPreview(null);setDialog(null);})}>确认所选项目</Button></div>
      </>)}
      {dialog==='history'&&<><p>i6仅计入报表核对；退出显示名单后历史依据保留。</p><BoundedGrid fill minRows={4} table="mechanical-i6" className="mechanical-modal-table" label="i6历史数据" rows={data.relations.filter(r=>r.relation==='report')} rowId={row=>row.warehouse} columns={[
      {colId:'project',headerName:'项目',valueGetter:layoutCallback(p=>label(p.data!.warehouse))},
      {field:'i6',headerName:'固定i6（元）',...numberColumnWidth(data.relations.filter(r=>r.relation==='report').map(r=>money(r.i6))),cellClass:'money',valueFormatter:p=>money(p.value)},
    ]}/>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</>}
      {dialog==='initialize'&&<><div className="dialog-body"><p>填写截至该月的累计，须已包含现有月值；之后按月增量接续。未知金额请先核实，明确为零时填写0。</p><div className="mechanical-history-base-fields"><label>累计截止月<Input aria-label="累计截止月" type="month" value={historyDraft.base_month} disabled={blocked} onChange={e=>setHistoryDraft({...historyDraft,base_month:e.target.value})}/></label>{([['zero','零租累计（元）'],['monthly','包月累计（元）'],['internal','租赁公司内租累计（元）'],['i6','固定i6（元）']] as const).map(([field,name])=><label key={field}>{name}<Input aria-label={name} inputMode="decimal" value={historyDraft[field]} disabled={blocked} onChange={e=>setHistoryDraft({...historyDraft,[field]:e.target.value})}/></label>)}</div><label className="mechanical-history-base-note">来源说明<Input.TextArea aria-label="累计起点来源说明" autoSize={{minRows:3,maxRows:6}} value={historyDraft.note} disabled={blocked} onChange={e=>setHistoryDraft({...historyDraft,note:e.target.value})}/></label>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</div><div className="dialog-actions"><Button disabled={blocked} onClick={()=>requestClose()}>取消</Button><Button type="primary" disabled={!writable||blocked||!initialization||!data.history_bases.some(base=>base.warehouse===warehouse&&base.can_initialize)} onClick={()=>{if(initialization)void commit(()=>post('history-initialize',initialization),'已补齐累计起点。',()=>{setHistoryDraft({base_month:'',zero:'',monthly:'',internal:'',i6:'',note:''});setDialog(null);});}}>保存累计起点</Button></div></>}
      {dialog==='matters'&&<><div className="mechanical-work-tools"><span>事项保存／完成不改变费用或忽略记录。</span><Button disabled={!writable||blocked} onClick={()=>{setMatter({warehouse,text:''});setDialog('edit');}}>新增跟进</Button></div><BoundedGrid fill minRows={4} table="mechanical-matters" className="mechanical-modal-table" label="跟进事项" rows={matters(warehouse)} rowId={item=>String(item.id)} columns={[
      {field:'text',headerName:'事项／处理备注',cellRenderer:({data:item}:{data:Matter})=><>{item.text}{Object.entries(metadataLabels).filter(([key])=>item.metadata?.[key]!=null&&item.metadata[key]!=='').map(([key,name])=><small key={key}>{name}：{text(item.metadata[key])}</small>)}</>},
      {colId:'status',headerName:'状态',valueGetter:layoutCallback(p=>p.data!.completed?'已确认完成':'未完成')},
      {colId:'actions',headerName:'操作',cellRenderer:({data:item}:{data:Matter})=><Button disabled={!writable||blocked} onClick={()=>{setMatter(item);setDialog('edit');setFeedback('');}}>处理</Button>},
    ]}/>{!matters(warehouse).length&&<p>当前项目没有跟进事项。</p>}{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</>}
      {dialog==='edit'&&<><div className="dialog-body"><label>项目<Select aria-label="跟进事项项目" value={matter.warehouse||undefined} placeholder="请选择项目" disabled={blocked} options={data.warehouses.map(wh=>({value:wh,label:label(wh)}))} onChange={value=>setMatter({...matter,warehouse:value??''})}/></label><label>事项／处理备注<Input.TextArea value={matter.text||''} disabled={blocked} onChange={e=>setMatter({...matter,text:e.target.value})}/></label>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</div><div className="dialog-actions"><Button disabled={blocked} onClick={()=>setDialog('matters')}>返回跟进</Button>{[false,true].map(completed=><Button key={String(completed)} disabled={!writable||blocked||!matter.warehouse||!matter.text?.trim()} onClick={()=>void commit(()=>post('matter-save',{id:matter.id,revision:matter.revision??0,warehouse:matter.warehouse,text:matter.text?.trim(),completed}),completed?'事项已确认完成，金额保持原样。':'事项已保存。',()=>{setWarehouse(matter.warehouse!);setDialog('matters');})}>{completed?'确认完成':'保存'}</Button>)}</div></>}
      {dialog==='discovery'&&discovery&&<><div className="dialog-body"><p>{discovery.kind==='unmapped'?'归属尚未唯一确定，金额未分配；请先核实对应项目。':discovery.kind==='first'?'首次发现，不据历史非零直接认定漏报。':discovery.kind==='missing-project'?'原有项目本轮未返回，旧值保留。':'i8单据或金额有变化，请核实报表是否覆盖。'}</p>{discovery.sources&&<Sources sources={discovery.sources}/>}<label>本轮无需补报的核实说明<Input.TextArea value={note} disabled={blocked} onChange={e=>setNote(e.target.value)}/></label>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</div><div className="dialog-actions"><Button disabled={blocked} onClick={()=>setDialog(null)}>返回</Button><Button disabled={!writable||blocked||!note.trim()} onClick={()=>void commit(()=>post('discovery-resolve',{id:discovery.id,revision:discovery.revision,note:note.trim()}),'本轮取数变化已核实，以后有新变化仍会提示。',()=>setDialog(null))}>已核实，本轮无需补报</Button></div></>}
    </>}</MechanicalDialog>}</DialogPresence>
  </div>;
}
