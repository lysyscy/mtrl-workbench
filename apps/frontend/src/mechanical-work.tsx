import { layoutCallback } from './grid-layout-callback';
import { DialogPresence } from './workspace-motion';
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Button, Checkbox, Input } from 'antd';
import Segmented from 'antd/es/segmented';
import { requestJson } from './api';
import type { Identity } from './api';
import { randomUUID } from './random-id';
import { body } from './notices-api';
import { MechanicalDialog } from './mechanical-details';
import { detailSum, historyInitialization, mechanicalMoney as money, readI8Preview, readWorkResult } from './mechanical-api';
import type { ReconciliationState, ReconciliationMode, SourceRow, Discovery, I8Preview, HistoryBase, HistoryBaseDraft } from './mechanical-api';
import { useHistoryGuard } from './history';
import { BoundedGrid } from './bounded-grid';
import { I8FetchActions, I8FetchStatus, useI8FetchAction } from './i8-fetch';
import { numberColumnWidth } from './grid';
import { ProjectQueue, ProjectDesk } from './mechanical-project-desk';
import type { WorkWrite } from './mechanical-months';

const kinds = [['usage','班组使用累计'],['project','项目结算累计'],['team','班组审批累计']] as const;
const AdoptionSelection=createContext<{selected:string[];disabled:boolean;label:(warehouse:string)=>string;toggle:(warehouse:string,checked:boolean)=>void}>(null!);
function AdoptionCheckbox({data:project}:{data:I8Preview['projects'][number]}) {
  const controls=useContext(AdoptionSelection);
  return <Checkbox aria-label={'采用'+controls.label(project.warehouse)} checked={controls.selected.includes(project.warehouse)} disabled={!project.complete||controls.disabled} onChange={e=>controls.toggle(project.warehouse,e.target.checked)}/>;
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
  me: Identity | null; data: ReconciliationState; warehouses: string[]; label: (warehouse:string)=>string; writable:boolean; busy:boolean; paused:boolean;
  operate:(action:()=>Promise<void>)=>Promise<void>; refresh:()=>Promise<boolean>; added:(warehouse:string)=>void;
}) {
  const [mode,setMode] = useState<ReconciliationMode>('report');
  const [scope,setScope] = useState<'shown'|'all'>('shown');
  const [query,setQuery] = useState(''), [current,setCurrent] = useState('');
  const [dialog,setDialog]=useState<'fetch'|'history'|'initialize'|'sources'|'queue'|'discovery'|null>(null);
  const [warehouse,setWarehouse]=useState('');
  const [preview,setPreview]=useState<I8Preview|null>(null);
  const [selected,setSelected]=useState<string[]>([]);
  const [allowReduction,setAllowReduction]=useState(false),[reason,setReason]=useState('');
  const [discovery,setDiscovery]=useState<Discovery|null>(null),[note,setNote]=useState('');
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
  const ordered = scope==='all' ? data.projects : warehouses.flatMap(wh=>data.projects.filter(p=>p.warehouse===wh));
  const visible = ordered.filter(p=>(p.name+' '+p.warehouse).toLowerCase().includes(query.trim().toLowerCase())).sort((a,b)=>a.tier-b.tier);
  const project = visible.find(p=>p.warehouse===current) ?? visible[0];
  const activeWarehouse = project?.warehouse;
  useEffect(()=>{if(activeWarehouse) setCurrent(activeWarehouse);},[activeWarehouse]);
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
  const write:WorkWrite = (action,payload,message,after)=>{void commit(()=>post(action,payload),message,after);};
  async function fetchPreview(wh='') {
    if(!writable||blocked||fetchAction.kickMessage||lock.current)return;
    const scope=scopeKey;
    setWarehouse(wh);setDialog('fetch');setPreview(null);setSelected([]);setAllowReduction(false);setReason('');
    setFeedback('');
    if(fetchAction.unavailable)return;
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
  const reduction=preview?.projects.some(p=>selected.includes(p.warehouse)&&p.reduction)??false;
  const reviewProjects=preview?.projects??[];
  const initialization=historyInitialization(historyBase??undefined,historyDraft);
  const fetchStatus=<><I8FetchStatus action={fetchAction} me={me} alwaysShowMode={dialog==='fetch'}/>{fetchAction.pending&&!fetchAction.busy&&<p className="notice" role="alert">本次预览结果未确认，尚未自动采用。可点击抓取重新获取预览，再选择需要采用的项目。</p>}</>;
  return <div className="mechanical-work">
    <div className="recon-toolbar"><Segmented<ReconciliationMode> aria-label="核对关系" value={mode} disabled={blocked} onChange={setMode}
      options={[{label:'报表核对',value:'report'},{label:'i8 内部核对',value:'internal'}]}/>
      <div className="recon-toolbar-end"><Segmented<'shown'|'all'> aria-label="项目范围" value={scope} disabled={blocked} onChange={setScope}
        options={[{label:'显示名单',value:'shown'},{label:'全部项目',value:'all'}]}/>
        <Input aria-label="搜索项目" placeholder="搜索项目" allowClear value={query} disabled={blocked} onChange={e=>setQuery(e.target.value)}/>
        <Button disabled={blocked} onClick={()=>open('sources')}>来源发现（{findings.length}）</Button>
        <Button disabled={blocked} onClick={()=>open('history')}>i6历史数据</Button><Button disabled={!writable||blocked} onClick={()=>void fetchPreview()}>抓取 i8</Button></div>
    </div>
    {dialog!=='fetch'&&(fetchAction.pending||fetchAction.refreshError||fetchAction.storageError||fetchAction.revocationNotice)&&fetchStatus}
    <div className="recon-shell"><aside aria-label="项目队列"><ProjectQueue data={data} projects={visible} current={project?.warehouse??''} mode={mode} disabled={blocked} choose={setCurrent}/></aside>
      <div className="recon-main"><Button className="recon-choose" disabled={blocked} onClick={()=>open('queue')}>切换项目（{visible.length}）</Button>
      {project ? <ProjectDesk key={project.warehouse+'|'+mode} data={data} project={project} mode={mode} disabled={!writable||blocked} write={write}
        initialize={()=>initialize(project.warehouse)} fetch={()=>void fetchPreview(project.warehouse)} fetchBlocked={!writable||blocked}/> : <p className="recon-empty">请选择项目或调整搜索范围。</p>}</div>
    </div>
    {feedback&&!dialog&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}
    <DialogPresence>{dialog&&<MechanicalDialog layout={dialog==='fetch'||dialog==='history'||dialog==='sources'?'pane':'scroll-body'} className={dialog==='fetch'?'mechanical-i8-dialog':dialog==='initialize'?'mechanical-history-base-dialog':dialog==='discovery'?'mechanical-note-dialog':''} title={dialog==='fetch'?(warehouse?'更新本项目i8累计':'抓取 i8，累计变化核对'):dialog==='history'?'i6历史数据':dialog==='initialize'?'补齐累计起点，'+label(warehouse):dialog==='queue'?'切换项目':dialog==='sources'?'来源发现':'取数变化，'+(discovery?.warehouse?label(discovery.warehouse):discovery?.projectName||discovery?.projectId||'')} busy={blocked} dirty={historyDirty} paused={paused} close={dialog==='fetch'?closeFetch:()=>setDialog(null)}>{requestClose=><>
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
        {!reviewProjects.length&&<p>本次没有可采用的项目。</p>}{preview.unmapped_projects.length>0&&<p>发现 {preview.unmapped_projects.length} 个未对应档案的项目；在“来源发现”核实来源。</p>}
        {reduction&&<div className="mechanical-reduction-fields"><label><Checkbox checked={allowReduction} disabled={blocked} onChange={e=>setAllowReduction(e.target.checked)}/>已核实查询范围及单据减少</label><label>减少采用依据<Input.TextArea value={reason} disabled={blocked} onChange={e=>setReason(e.target.value)}/></label></div>}
        {feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}
        <div className="dialog-actions"><Button disabled={blocked} onClick={()=>setDialog(null)}>暂不采用</Button><Button type="primary" disabled={!writable||blocked||!selected.length||(reduction&&(!allowReduction||!reason.trim()))} onClick={()=>void commit(()=>post('i8-confirm',{preview_id:preview.preview_id,warehouses:selected,allow_reduction:allowReduction,reduction_reason:reason}),'已更新所选项目的i8累计。',()=>{setPreview(null);setDialog(null);})}>确认所选项目</Button></div>
      </>)}
      {dialog==='history'&&<><p>i6仅计入报表核对；退出显示名单后历史依据保留。</p><BoundedGrid fill minRows={4} table="mechanical-i6" className="mechanical-modal-table" label="i6历史数据" rows={data.relations.filter(r=>r.relation==='report')} rowId={row=>row.warehouse} columns={[
      {colId:'project',headerName:'项目',valueGetter:layoutCallback(p=>label(p.data!.warehouse))},
      {field:'i6',headerName:'固定i6（元）',...numberColumnWidth(data.relations.filter(r=>r.relation==='report').map(r=>money(r.i6))),cellClass:'money',valueFormatter:p=>money(p.value)},
    ]}/>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</>}
      {dialog==='initialize'&&<><div className="dialog-body"><p>填写截至该月的累计，须已包含现有月值；之后按月增量接续。未知金额请先核实，明确为零时填写0。</p><div className="mechanical-history-base-fields"><label>累计截止月<Input aria-label="累计截止月" type="month" value={historyDraft.base_month} disabled={blocked} onChange={e=>setHistoryDraft({...historyDraft,base_month:e.target.value})}/></label>{([['zero','零租累计（元）'],['monthly','包月累计（元）'],['internal','租赁公司内租累计（元）'],['i6','固定i6（元）']] as const).map(([field,name])=><label key={field}>{name}<Input aria-label={name} inputMode="decimal" value={historyDraft[field]} disabled={blocked} onChange={e=>setHistoryDraft({...historyDraft,[field]:e.target.value})}/></label>)}</div><label className="mechanical-history-base-note">来源说明<Input.TextArea aria-label="累计起点来源说明" autoSize={{minRows:3,maxRows:6}} value={historyDraft.note} disabled={blocked} onChange={e=>setHistoryDraft({...historyDraft,note:e.target.value})}/></label>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</div><div className="dialog-actions"><Button disabled={blocked} onClick={()=>requestClose()}>取消</Button><Button type="primary" disabled={!writable||blocked||!initialization||!data.history_bases.some(base=>base.warehouse===warehouse&&base.can_initialize)} onClick={()=>{if(initialization)void commit(()=>post('history-initialize',initialization),'已补齐累计起点。',()=>{setHistoryDraft({base_month:'',zero:'',monthly:'',internal:'',i6:'',note:''});setDialog(null);});}}>保存累计起点</Button></div></>}
      {dialog==='queue'&&<div className="dialog-body"><ProjectQueue data={data} projects={visible} current={project?.warehouse??''} mode={mode} disabled={blocked} choose={wh=>{setCurrent(wh);setDialog(null);}}/></div>}
      {dialog==='sources'&&<BoundedGrid fill minRows={4} table="mechanical-discoveries" label="待核实来源发现" rows={findings} rowId={d=>d.id} columns={[
        {colId:'project',headerName:'项目',valueGetter:layoutCallback(p=>p.data!.warehouse?label(p.data!.warehouse):p.data!.projectName||p.data!.projectId||'归属待确认')},
        {colId:'kind',headerName:'发现',valueGetter:layoutCallback(p=>({first:'首次取数',changed:'取数变化',unmapped:'归属待确认','missing-project':'本次未返回'}[p.data!.kind]))},
        {colId:'actions',headerName:'操作',autoHeight:true,cellRenderer:({data:d}:{data:Discovery})=><div className="recon-actions"><Button disabled={blocked} onClick={()=>{setDiscovery(d);setNote(d.note||'');open('discovery',d.warehouse);}}>核实发现</Button>
          {d.warehouse&&!data.shown.includes(d.warehouse)&&<Button disabled={!writable||blocked} onClick={()=>write('settings',{revision:data.settings.revision,shown_projects:[...data.shown,d.warehouse]},'已加入显示名单。',()=>added(d.warehouse))}>加入显示</Button>}</div>},
      ]}/>}
      {dialog==='discovery'&&discovery&&<><div className="dialog-body"><p>{discovery.kind==='unmapped'?'归属尚未唯一确定，金额未分配；请先核实对应项目。':discovery.kind==='first'?'首次发现，不据历史非零直接认定漏报。':discovery.kind==='missing-project'?'原有项目本轮未返回，旧值保留。':'i8单据或金额有变化，请核实报表是否覆盖。'}</p>{discovery.sources&&<Sources sources={discovery.sources}/>}<label>本轮无需补报的核实说明<Input.TextArea value={note} disabled={blocked} onChange={e=>setNote(e.target.value)}/></label>{feedback&&<p className={'notice'+(feedbackKind==='success'?' mechanical-success':'')} role={feedbackKind==='success'?'status':'alert'}>{feedback}</p>}</div><div className="dialog-actions"><Button disabled={blocked} onClick={()=>setDialog('sources')}>返回</Button><Button disabled={!writable||blocked||!note.trim()} onClick={()=>void commit(()=>post('discovery-resolve',{id:discovery.id,revision:discovery.revision,note:note.trim()}),'本轮取数变化已核实，以后有新变化仍会提示。',()=>setDialog(null))}>已核实，本轮无需补报</Button></div></>}
    </>}</MechanicalDialog>}</DialogPresence>
  </div>;
}
