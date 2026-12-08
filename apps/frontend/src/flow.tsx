import { layoutCallback } from './grid-layout-callback';
import { useAmountComparator } from './use-amount-comparator';
import { searchWithinRows } from './grid-search';
import { DialogPresence } from './workspace-motion';
import App from 'antd/es/app';
import Input from 'antd/es/input';
import Popover from 'antd/es/popover';
import Select from 'antd/es/select';
import Tag from 'antd/es/tag';
import Button from 'antd/es/button';
import { EnumTag } from './enum-tag';
import { useEffect, useMemo, useRef, useState, useTransition } from 'react';
import type { ComponentProps, ReactElement, ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';
import type { ColDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import { ApiError, decodeBase64, record, requestJson, readProjects, saveBlob } from './api';
import { LedgerPage } from './ledger';
import { ProjectPicker } from './ledger-controls';
import { body, cents, currentMonth, decimal, money, searchKey } from './notices-api';
import { loadFlows, loadSupplierDebt, readDebt, readPaymentStats } from './flow-api';
import type { DebtCategory, Flow, PaymentBar } from './flow-api';
import { FlowRevoke } from './flow-revoke';
import { PreparedGrid, useGridPresentation } from './grid-presentation';
import { ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from './read-region';
import { gridTheme } from './grid';
import { contentColumn } from './grid-content-widths';
import { TimePicker, timeMatches } from './time-picker';
const flowColumnDefaults: ColDef<Flow> = {cellDataType:false,sortable:true,resizable:true,suppressMovable:true,wrapHeaderText:true};
const flowColumnValues = {
  doc_no: (row: Flow) => row.doc_no,
  category_label: (row: Flow) => row.category_label,
  pay_method: (row: Flow) => row.pay_method,
  status_label: (row: Flow) => [row.status_label, row.revoke_reason, row.status],
  actions: (row: Flow) => row.status,
};
function isFlowColumn(id: string): id is keyof typeof flowColumnValues {
  return Object.hasOwn(flowColumnValues, id);
}
function flowColumnValue(row: Flow, id: string) {
  return isFlowColumn(id) ? flowColumnValues[id](row) : undefined;
}
const flowRowId = (row: Flow) => row.id == null ? 'flow-total' : String(row.id);
const initial = () => ({ period:currentMonth(), projects: [] as number[], method:'', status:'effective', keyword:'', notice:0 });
function Bars<Row extends PaymentBar>({ rows, choose, selected, renderRow }: {
  rows: Row[]; choose?: (key: string) => void; selected?: string[] | undefined;
  renderRow?: (row: Row, content: ReactNode) => ReactElement;
}) {
  const max=rows.reduce((value,row)=> { const n=cents(row.amount);return n<0n ? -n>value?-n:value : n>value?n:value; },1n);
  return <div className="flow-bars">{rows.map(row => {
    const value=cents(row.amount), width=Number((value<0n?-value:value)*10000n/max)/100;
    const content=[<span key="name" className="bar-name" title={choose ? row.label : undefined}>{row.label}</span>,<span key="track" className="bar-track" aria-hidden="true"><i style={{width:`${width}%`}} /></span>,<span key="amount" className="money">{money(row.amount)}</span>];
    if (renderRow) return renderRow(row, content);
    return choose ? <Button htmlType="submit" key={row.key} className="flow-bar" aria-pressed={selected?.includes(row.key)??false} onClick={()=>choose(row.key)} title="筛选下方付款流水，再点一次取消">{content}</Button> : <div key={row.key} className="flow-bar">{content}</div>;
  })}</div>;
}

type SupplierDebtScope = {
  category: DebtCategory; projectId?: number | null; summaryVersion: number; label: string;
};

function SupplierDebtContent({ category, projectId, summaryVersion, label }: SupplierDebtScope) {
  const read = useQuery({
    queryKey: ['debt-suppliers', category, projectId === undefined ? 'company' : projectId ?? 0, summaryVersion],
    queryFn: ({ signal }) => loadSupplierDebt({ category, projectId, signal }),
    staleTime: Infinity,
  });
  const phase = readPhase(read, read.data?.items.length === 0);
  return <section className="debt-supplier-popup" aria-label={label}>
    <h3>{label}</h3>
    <ReadStatusLane phase={phase} announce="正在读取供应商欠款…">
      {read.isError && <ReadFailure read={read} />}
    </ReadStatusLane>
    {phase === 'reading' && <ReadPlaceholder rows={3} />}
    {read.data && <>
      {read.data.items.length ? <dl className="debt-supplier-list" aria-label="供应商余额列表" tabIndex={0}>
        {read.data.items.map(item => <div key={JSON.stringify([item.is_opening, item.supplier])}>
          <dt className={item.is_opening ? 'muted' : undefined}>{item.supplier}</dt>
          <dd data-negative={cents(item.amount) < 0n}>{money(item.amount)}</dd>
        </div>)}
      </dl> : <p className="muted">暂无未结清的供应商余额</p>}
      <div className="debt-supplier-sum"><span>合计</span><strong>{money(read.data.total_debt)}</strong></div>
      {read.data.hidden_zero_count > 0 && <p className="muted">已隐藏 {read.data.hidden_zero_count} 条零余额</p>}
    </>}
  </section>;
}

function SupplierDebtPopover({ active, trigger, ...scope }: SupplierDebtScope & {
  active: boolean; trigger: (open: boolean) => ReactElement;
}) {
  const [requestedOpen, setOpen] = useState(false);
  const open = active && requestedOpen;
  useEffect(() => { if (!active) setOpen(false); }, [active]);
  return <Popover trigger="click" placement="bottom" open={open} onOpenChange={setOpen} destroyOnHidden
    content={<SupplierDebtContent {...scope} />}>
    {trigger(open)}
  </Popover>;
}

const debtCategories = [
  { key: 'jc', label: '集采', category: 'jc' },
  { key: 'material', label: '辅材', category: 'material' },
  { key: 'mech', label: '机械', category: 'mechanical' },
] as const satisfies readonly { key: 'jc' | 'material' | 'mech'; label: string; category: DebtCategory }[];

export function DebtPage(props: ComponentProps<typeof LedgerPage>) {
  const enabled=props.active&&!props.blocked;
  const debt=useQuery({queryKey:['debt'],enabled,queryFn:async({signal})=>readDebt(await requestJson('/api/m05/debt',{signal}))});
  const phase=readPhase(debt,(debt.data?.length??0)===0);
  const [summarySettled, setSummarySettled] = useState(false);
  useEffect(() => { if (debt.data !== undefined || debt.isError) setSummarySettled(true); }, [debt.data, debt.isError]);
  const placeholder=phase==='idle'||phase==='reading'||phase==='error';
  return <div className="debt-workspace page-shell page-shell--flow" data-page-layout="flow">
    <div className="debt-overviews" role="region" data-read-phase={phase} aria-label="按项目看的欠款汇总"
      aria-busy={phase==='reading'}>
      {/* Visible failures take their own line above the cards, without covering headings or values. */}
      <ReadStatusLane phase={phase} announce="正在读取欠款汇总…" className="debt-overviews-status">
        {(phase==='error'||phase==='stale')&&<ReadFailure read={debt}/>}
      </ReadStatusLane>
      <div className="debt-overviews-grid">
        {debtCategories.map(({ key, label, category })=>{
          const projects = (debt.data ?? []).map(row => ({
            key: String(row.project_id ?? 0), projectId: row.project_id, label: row.project, amount: row[key], value: cents(row[key]),
          }));
          const total = money(decimal(projects.reduce((sum, row) => sum + row.value, 0n)));
          const items = projects.filter(row => row.value !== 0n).sort((a, b) => a.value === b.value ? 0 : a.value > b.value ? -1 : 1);
          return <section className="wb-surface flow-card" key={key}>
            <div className="debt-card-head">
              <h2>按项目看{label}欠款</h2>
              {!placeholder && <SupplierDebtPopover active={enabled} category={category} summaryVersion={debt.dataUpdatedAt}
                label={`全公司${label}供应商欠款`}
                trigger={open => <Button type="text" size="small" className="debt-supplier-trigger" aria-expanded={open}
                  aria-label={`全公司${label}欠款 ${total}，按供应商查看`}>
                  <span className="money">{total}</span><span className="debt-supplier-trigger-label">按供应商</span>
                </Button>} />}
            </div>
            <div className="flow-card-body">
              {placeholder ? <ReadPlaceholder rows={8} quiet={phase==='error'}/> : items.length ? <Bars rows={items}
                renderRow={(row, content) => <SupplierDebtPopover key={row.key} active={enabled} category={category}
                  projectId={row.projectId} summaryVersion={debt.dataUpdatedAt} label={`${row.label}的${label}供应商欠款`}
                  trigger={open => <Button className="flow-bar" aria-expanded={open}
                    aria-label={`${row.label}${label}欠款 ${money(row.amount)}，按供应商查看`}>{content}</Button>} />}
              /> : <p className="muted">暂无{label}未结清欠款</p>}
          </div></section>;
        })}
      </div>
    </div>
    {/* The summary's first natural height determines the ledger's vertical position. Reads and
        table preparation still run in parallel while that position is not yet known. */}
    <div inert={!summarySettled} style={{visibility: summarySettled ? undefined : 'hidden'}}>
      <LedgerPage {...props}/>
    </div>
  </div>;
}
function flowSummary(rows: Flow[]) {
  let count = 0, sum = 0n;
  for (const row of rows) if (row.status === 'effective') { count++; sum += cents(row.amount); }
  return [{ doc_no: `合计（生效 ${count} 条）`, amount: decimal(sum) }];
}

export function FlowPage(props: ComponentProps<typeof LedgerPage> & { exportGuard: string }) {
  const [params] = useSearchParams();
  const { message } = App.useApp();
  const [filter,setFilter]=useState(initial), [search,setSearch]=useState(''), [revoke,setRevoke]=useState<Flow|null>(null), [feedback,setFeedback]=useState(''), [error,setError]=useState(''), [exporting,setExporting]=useState(false);
  const [gran,setGran]=useState('week'),[year,setYear]=useState(Number(currentMonth().slice(0,4))),[quarter,setQuarter]=useState(Math.ceil(Number(currentMonth().slice(5))/3)),[bucket,setBucket]=useState('');
  const api=useRef<GridApi<Flow>|null>(null), gridRoot=useRef<HTMLDivElement>(null), flowSection=useRef<HTMLElement>(null), locatePending=useRef(false), searchComposing=useRef(false);
  const [publishingSearch, startSearch] = useTransition();
  const searchPending = publishingSearch || search !== filter.keyword;
  const applyKeyword = (keyword: string) => startSearch(() => setFilter(previous => previous.keyword === keyword ? previous : { ...previous, keyword }));
  const guard=props.exportGuard;
  const enabled=props.active && !props.blocked;
  const flows=useQuery({queryKey:['flows'],enabled,queryFn:({signal})=>loadFlows(signal)});
  const stats=useQuery({queryKey:['payment-stats',gran,year,quarter,bucket],enabled,queryFn:async({signal})=>readPaymentStats(await requestJson(`/api/m05/stats?${new URLSearchParams({granularity:gran,year:String(year),quarter:String(quarter),bucket})}`,{signal}))});
  useEffect(()=>{ if (!props.active) return; const id=Number(params.get('notice'));if(id>0){locatePending.current=true;setFilter({...initial(),period:'全部',status:'',notice:id});setSearch('');} },[params.get('notice'),props.active]);
  useEffect(()=>{if(enabled&&!flows.isPending&&locatePending.current){locatePending.current=false;requestAnimationFrame(()=>flowSection.current?.scrollIntoView({block:'start'}));}},[params,enabled,flows.isPending]);
  const projectQuery=useQuery({queryKey:['projects', 'all'],enabled,queryFn:async({signal})=>readProjects(await requestJson('/api/m01/projects?status=all&keyword=',{signal}))});
  const projects = useMemo(() => {
    const ids = new Set((flows.data ?? []).map(row => row.project_id));
    for (const id of filter.projects) ids.add(id);
    return (projectQuery.data ?? []).filter(project => ids.has(project.id));
  }, [projectQuery.data, flows.data, filter.projects]);
  const scope = useMemo(() => {
    const selected = new Set(filter.projects);
    return (flows.data ?? []).filter(row => timeMatches(filter.period, row.pay_date)
      && (!selected.size || selected.has(row.project_id ?? 0))
      && (!filter.notice || filter.notice === row.notice_id)
      && (!filter.method || filter.method === row.pay_method)
      && (!filter.status || filter.status === row.status));
  }, [flows.data, filter.period, filter.projects, filter.notice, filter.method, filter.status]);
  const find = useMemo(() => searchWithinRows(scope, (row, needle) =>
    Object.values(row).some(value => value !== null && searchKey(String(value)).includes(needle))), [scope]);
  const rows = useMemo(() => find(searchKey(filter.keyword)), [find, filter.keyword]);
  const compareAmounts = useAmountComparator(scope);
  const fullSummary = useMemo(() => flowSummary(scope), [scope]);
  const summary = useMemo(() => rows === scope ? fullSummary : flowSummary(rows), [rows, scope, fullSummary]);
  const writable=Boolean(props.me)&&enabled&&!searchPending&&!flows.isFetching&&!flows.isError&&!guard;
  const current=useRef({writable,open:setRevoke});current.current={writable,open:setRevoke};
  const scale=Number(props.me?.ui_scale_css)||1;
  const totalRows = summary as Flow[];
  const columns=useMemo<ColDef<Flow>[]>(()=> { const list:ColDef<Flow>[]=[
    {field:'doc_no',tooltipField:'doc_no',headerName:'单据编码',wrapText:true,
      ...contentColumn<Flow>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(row.doc_no || '—')),
      colSpan:layoutCallback(p=>p.node?.rowPinned?2:1),cellRenderer:(p:ICellRendererParams<Flow>)=>p.node.rowPinned?p.value:p.data?.notice_id&&p.value?<Link className="text-link" to={`/notices?notice=${p.data.notice_id}`}>{p.value}</Link>:p.value||'—'},
    {field:'doc_date',tooltipField:'doc_date',headerName:'通知书日期',...contentColumn('bounded')},
    {field:'bill_name',headerName:'通知书名称',...contentColumn('demand'),wrapText:true},
    {field:'project_display',headerName:'付款项目',...contentColumn('demand'),wrapText:true},
    {field:'payee',headerName:'收款单位',...contentColumn('demand'),wrapText:true},
    {field:'category_label',headerName:'分类',
      ...contentColumn<Flow>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(row.category_label || '—') + measure.px(13.5) + 2),
      cellRenderer:(p:ICellRendererParams<Flow>)=>p.node.rowPinned?null:<EnumTag kind="category" value={p.value}/>},
    {field:'amount_approved',headerName:'审批金额',
      ...contentColumn<Flow>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(row.amount_approved == null ? '—' : money(row.amount_approved), { tabular: true })),
      cellClass:'money',valueFormatter:p=>p.node?.rowPinned?'':p.value===null||p.value===undefined?'—':money(p.value),comparator:(a,b)=>compareAmounts(a??'0',b??'0')},
    {field:'pay_date',tooltipField:'pay_date',headerName:'付款日期',...contentColumn('bounded')},
    {field:'amount',headerName:'付款金额',
      ...contentColumn<Flow>('bounded', (row, measure, pinned) => measure.text(money(row.amount), { tabular: true, weight: pinned ? 600 : 400 })),
      cellClass:'money',valueFormatter:p=>p.value?money(p.value):'',comparator:compareAmounts},
    {field:'pay_method',headerName:'实际付款方式',
      ...contentColumn<Flow>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(row.pay_method || '—') + measure.px(13.5) + 2),
      cellRenderer:(p:ICellRendererParams<Flow>)=>p.node.rowPinned?null:<EnumTag kind="payMethod" value={p.value}/>},
    {field:'remark',headerName:'备注',...contentColumn('demand'),wrapText:true},
    {field:'created_by',tooltipField:'created_by',headerName:'操作人',...contentColumn('bounded'),wrapText:true},
    {field:'status_label',headerName:'状态',...contentColumn<Flow>('bounded', (row, measure, pinned) => pinned ? 0 : measure.text(row.status_label, { size: 12 }) + measure.px(12) + 2),
      wrapText:true,cellRenderer:(p:ICellRendererParams<Flow>)=>p.node.rowPinned?null:p.data?<span><Tag className={`status-tag ${p.data.status==='effective'?'status-positive':'status-neutral'}`}>{p.data.status_label}</Tag>{p.data.revoke_reason&&<span>（{p.data.revoke_reason}）</span>}</span>:''},
    {colId:'actions',headerName:'操作',sortable:false,
      ...contentColumn<Flow>('bounded', (row, measure, pinned) => !pinned && row.status==='effective' ? measure.buttons(['撤销']) : 0),
      cellRenderer:(p:ICellRendererParams<Flow>)=>!p.node.rowPinned&&p.data?.status==='effective'?<Button htmlType="submit" className="danger" disabled={!current.current.writable} onClick={()=>{ if (current.current.writable) current.current.open(p.data!); }}>撤销</Button>:null},
  ]; return list; },[compareAmounts]);
  const measurement = useMemo(() => ({ textOnly: ['doc_no'],
    signature: (row: Flow, id: string, pinned: boolean) => JSON.stringify([pinned, flowColumnValue(row, id)]),
  }), []);
  const presentation = useGridPresentation({table: 'payment-flow', root: gridRoot, active: enabled, rows, totals: totalRows, columns, measurement, rowId: flowRowId, scale,
    contentWidths: { rows, totals: totalRows, fullRows: scope }, scope: JSON.stringify({...filter, keyword:rows === scope ? '' : filter.keyword}), identity: `${props.me?.account ?? ''}:${[...filter.projects].sort().join(',')}`});
  useEffect(() => {
    if (props.active) api.current?.refreshCells({force:true, columns:['actions']});
  }, [props.active, writable]);
  async function exportFlows() {
    if(exporting||searchPending||!props.me||!enabled||flows.isError)return;
    setExporting(true);setError('');
    try {
      const ids:number[]=[];api.current?.forEachNodeAfterFilterAndSort(node=>{if(node.data)ids.push(node.data.id);});
      const data=await requestJson('/api/m05/flows/export',{method:'POST',...body({ids})});
      if(!record(data)||typeof data.content_b64!=='string'||typeof data.filename!=='string')throw new ApiError('导出结果不完整，请重试。');
      const bytes=decodeBase64(data.content_b64);saveBlob(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}),data.filename);void message.success(`已导出 ${data.rows} 条付款流水。`);
    } catch(failure){setError(failure instanceof Error?failure.message:'导出失败，请重试。');}finally{setExporting(false);}
  }
  function chooseProject(key:string) {
    const project=projectQuery.data?.find(p=>p.warehouse_name===key);
    const id=project?.id??0;
    setFilter(f=>({...f,projects:f.projects.includes(id)?f.projects.filter(value=>value!==id):[...f.projects,id]}));
    flowSection.current?.scrollIntoView({block:'nearest'});
  }
  const trend=(stats.data?.buckets??[]).map((key,i)=>({key,label:gran==='month'?key:key+' 起',amount:stats.data!.right[i]!}));
  const statsPhase=readPhase(stats,(stats.data?.buckets.length??0)===0);
  const flowsPhase=readPhase(flows,rows.length===0);
  const statsPlaceheld=!stats.data;
  const flowsPlaceheld=flowsPhase==='idle'||flowsPhase==='reading'||flowsPhase==='error';
  return <div className="flow-workspace page-shell page-shell--fill" data-page-layout="fill">
    <section className="wb-surface flow-card payment-stats" aria-labelledby="stats-title"><div className="flow-card-head payment-stat-head wb-toolbar"><h2 id="stats-title">付款统计</h2><div><Button htmlType="submit" aria-pressed={gran==='week'} onClick={()=>{setGran('week');setBucket('');}}>按周（周一至周日）</Button><Button htmlType="submit" aria-pressed={gran==='month'} onClick={()=>{setGran('month');setBucket('');}}>按月</Button></div></div><div className="flow-card-body">
      <ReadStatusLane phase={statsPhase} announce="正在读取付款统计…" className="flow-read-status payment-stats-status">{(statsPhase==='error'||statsPhase==='stale')&&<ReadFailure read={stats} retained={statsPhase==='stale'?'统计更新失败，保留上次结果。':undefined}/>}</ReadStatusLane>
      {statsPlaceheld ? <div className="payment-stat-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={statsPhase==='error'}/></div> : stats.data && <div className="payment-stat-columns">
        <div className="payment-stat-projects">
          <div className="flow-toolbar wb-toolbar">
            <strong>按项目</strong>
            <TimePicker label={gran==='week'?'统计周':'统计月'} value={bucket||stats.data.selected.bucket.slice(0,gran==='week'?10:7)} modes={gran==='week'?['周']:['月']} onChange={setBucket}/>
            <span>合计 {money(stats.data.selected.total)} 元，{stats.data.selected.count} 笔</span>
          </div>
          {stats.data.selected.projects.length ? <Bars rows={stats.data.selected.projects} choose={chooseProject} selected={[...(projectQuery.data??[]).filter(p=>filter.projects.includes(p.id)).map(p=>p.warehouse_name??''),...(filter.projects.includes(0)?['']:[])]}/> : <p className="muted">该时段没有付款。</p>}
        </div>
        <div className="payment-stat-trend">
          <div className="flow-toolbar wb-toolbar">
            <strong>按{gran==='week'?'周':'月'}</strong>
            <TimePicker label="统计窗口" value={gran==='week'?`${year}Q${quarter}`:String(year)} modes={gran==='week'?['季度']:['年']} onChange={value=>{setYear(Number(value.slice(0,4)));if(gran==='week')setQuarter(Number(value.slice(5)));}}/>
            <span>窗口合计 {money(decimal(trend.reduce((n,row)=>n+cents(row.amount),0n)))} 元</span>
          </div>
          <Bars rows={trend}/>
        </div>
      </div>}
    </div></section>
    <section ref={flowSection} className="wb-surface flow-card flow-list page-fill-card" aria-labelledby="flows-title" aria-busy={searchPending}><div className="flow-card-head wb-toolbar"><h2 id="flows-title">付款流水（实际付款记录）</h2><Button htmlType="submit" disabled={!props.me||!enabled||searchPending||!rows.length||flows.isFetching||flows.isError||exporting||Boolean(guard)} title={guard||''} onClick={()=>void exportFlows()}>{exporting?'正在导出…':'导出 Excel'}</Button></div>
      <div className="flow-toolbar wb-toolbar"><div className="time-picker-field"><span>付款时间</span><TimePicker singleEntry label="付款时间" value={filter.period} modes={['月','跨月','年','全部']} onChange={period=>setFilter(f=>({...f,period}))} /></div>
      <div className="time-picker-field flow-project-field"><span>付款项目</span><ProjectPicker projects={projects} selected={filter.projects} multiple emptyLabel="全部项目" pick={ids=>setFilter(f=>({...f,projects:ids}))} label="付款项目"/></div>
      <label>实际付款方式<Select aria-label="实际付款方式" value={filter.method} onChange={value=>setFilter(f=>({...f,method:value}))} options={[{value:'',label:'全部'},...['现汇','承兑','供应链','其他'].map(value=>({value,label:value}))]}/></label><label>状态<Select aria-label="流水状态" value={filter.status} onChange={value=>setFilter(f=>({...f,status:value}))} options={[{value:'',label:'全部'},{value:'effective',label:'生效'},{value:'revoked',label:'已撤销'}]}/></label>
      <label className="flow-search-field">搜索<Input aria-label="流水关键词" allowClear placeholder="搜索各列内容" value={search} onChange={e=>{const value=e.target.value;setSearch(value);if(!searchComposing.current||!value)applyKeyword(value);}} onCompositionStart={()=>{searchComposing.current=true;}} onCompositionEnd={e=>{searchComposing.current=false;const value=e.currentTarget.value;setSearch(value);applyKeyword(value);}}/></label><Button htmlType="submit" onClick={()=>{setFilter(initial());setSearch('');}}>重置</Button><span>显示 {rows.length} 条</span>{filter.notice>0&&<Button htmlType="submit" onClick={()=>setFilter(f=>({...f,notice:0}))}>清除通知书定位</Button>}{filter.projects.includes(0)&&<span>待指定归属</span>}
      </div>
      <ReadStatusLane phase={flowsPhase} announce="正在读取付款流水…" className="flow-read-status flow-list-status">{(flowsPhase==='error'||flowsPhase==='stale')&&<ReadFailure read={flows} retained={flowsPhase==='stale'?'流水更新失败，保留上次结果。':undefined}/>}{projectQuery.isError&&<ReadFailure read={projectQuery} label="项目清单" retained="项目清单更新未成功，保留上次结果。"/>}</ReadStatusLane>{feedback&&<p role="status">{feedback}</p>}{error&&<p className="notice" role="alert">{error}</p>}{guard&&<p className="muted">{guard}</p>}
      {flowsPlaceheld ? <div className="flow-grid page-fill-stage flow-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={8} quiet={flowsPhase==='error'}/></div> : <PreparedGrid presentation={presentation} className="flow-grid page-fill-stage" grid={{theme:gridTheme,alwaysShowVerticalScroll:true,rowBuffer:25,suppressColumnVirtualisation:true,enableCellTextSelection:true,ensureDomOrder:true,defaultColDef:flowColumnDefaults,getRowId:p=>p.rowPinned?'flow-total':String(p.data.id),onGridReady:e=>{api.current=e.api;},overlayNoRowsTemplate:'当前筛选没有付款流水。'}} />}
    </section>
    <DialogPresence>{revoke&&<FlowRevoke key={revoke.id} flow={revoke} blocked={!writable} close={()=>setRevoke(null)} completed={(notice,text)=>{if(notice)window.dispatchEvent(new CustomEvent('payment-revoked',{detail:notice}));setFeedback(text);}}/>}</DialogPresence>
  </div>;
}
