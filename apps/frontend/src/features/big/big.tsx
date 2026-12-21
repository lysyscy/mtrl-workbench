import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import App from 'antd/es/app';
import Button from 'antd/es/button';
import { createContext, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColDef, ColGroupDef, ICellRendererParams } from 'ag-grid-community';
import { readProjects, requestJson } from '@/shared/api/api';
import type { Identity, Project } from '@/shared/api/api';
import { pageGridGeometry, gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { ProjectSelectionOrder, reportMonth } from '@/shared/ui/ledger-controls';
import { TimePicker } from '@/shared/ui/time-picker';
import { BusinessModal } from '@/shared/ui/business-modal';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { useReloadProtection } from '@/shared/history/history';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';
import { money } from '@/shared/api/api';
import { SettlementExport } from '@/features/settlement/public';
import { getBig, saveBigCell, saveBigSelection } from './big-api';
import type { AutoKey, BigData, BigRow, DerivedKey, EditableManualKey, ManualKey, TotalKey } from './big-api';
import { bigManualAmount, bigManualRead, bigManualText } from './big-manual';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { discardReadModeCellDraft, MissingRowDrafts, ReadModeCell } from '@/shared/grid/read-mode-cell';
import { FirstReadRegion, ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';
import type { ReadLike } from '@/shared/ui/read-region';
type BigSummaryRow = { warehouse: '__total'; display: string; totals: BigData['totals']; seq?: never };
type BigGridRow = BigRow | BigSummaryRow;
const bigRowId = (row: BigGridRow) => row.warehouse;
const emptyBig: BigRow[] = [];

type MonthWork = { editing: Set<string>; exports: Set<string> };
type Props = { me: Identity | null; blocked: boolean; active: boolean };
const labels: Record<ManualKey,string> = {open_ym:'开工时间',mech_est:'机械费测算',contract:'合同（预估）价',output_cum:'产值累计（含税）',oil:'工程用油',note:'备注'};
const oilPendingLabel = '待接续核对';
// constraint: Editable values, their totals, and the derived rates must keep the same width after reload.
const manualWidths: Record<EditableManualKey, number> = { open_ym: 102, mech_est: 108, contract: 108, output_cum: 108, note: 64 };
const halfScreenQuery = '(max-width: 1100px)';
const halfScreenNoteWidth = 156;
const rateWidths = { use_rate: 50, output_rate: 58 };
const wrappingValueColumns = [...Object.keys(manualWidths), ...Object.keys(rateWidths)];
const isEditableColumn = (id: string): id is EditableManualKey => Object.hasOwn(manualWidths,id);
const bigTheme = gridTheme.withParams({ pinnedColumnBorder: { color: 'var(--bd2)', width: 1 } });

interface Draft { warehouse: string; key: EditableManualKey; value: string; original: string; error: string; revision: number }
const keyOf = (warehouse: string,key: EditableManualKey) => JSON.stringify([warehouse,key]);
interface Cells {
  saves: ReturnType<typeof useCellSaveQueue<Draft, BigData>>;
  disabled: boolean;
  change: (row: BigRow, key: EditableManualKey, value: string) => void;
}
const BigCells = createContext<Cells | null>(null);
function ManualCell({data, field}: ICellRendererParams<BigGridRow> & { field: EditableManualKey }) {
  const cells = useContext(BigCells)!;
  if (!data || 'totals' in data) return null;
  const cell = data.manual[field], id = keyOf(data.warehouse,field);
  const carriedFrom = !cells.saves.drafts[id] && cell.value !== null ? cell.from : '';
  return <ReadModeCell cellKey={id} label={`${data.display}，${labels[field]}`}
    value={cell.value ?? ''} saves={cells.saves} disabled={cells.disabled}
    readDescription={carriedFrom ? `带入自 ${carriedFrom}` : undefined}
    inputMode={bigManualAmount(field) ? 'decimal' : 'text'} onChange={value => cells.change(data,field,value)}
    onCancel={() => {
      if (cells.saves.drafts[id]?.error) cells.saves.clearFeedback();
      cells.saves.update(drafts => discardReadModeCellDraft(drafts,id));
    }}
    renderRead={(raw, hasDraft) => {
      const { text, sourceMonth } = bigManualRead(field, cell, hasDraft ? raw : undefined);
      return sourceMonth ? <span className="big-carried-value">
        <span>{text}</span><span className="big-carry-tag" title={`带入自 ${sourceMonth}`}>{sourceMonth.slice(2)}</span>
      </span> : text;
    }} />;
}

export function BigPage(props: Props) {
  const [ym,setYm] = useState(reportMonth), [visited,setVisited] = useState(() => [ym]);
  const [halfScreen, setHalfScreen] = useState(() => window.matchMedia(halfScreenQuery).matches);
  useLayoutEffect(() => {
    const viewport = window.matchMedia(halfScreenQuery);
    const update = () => setHalfScreen(viewport.matches);
    viewport.addEventListener('change', update);
    update();
    return () => viewport.removeEventListener('change', update);
  }, []);
  const protectedWork = useReloadProtection();
  const [work] = useState<MonthWork>(() => ({ editing: new Set(), exports: new Set() }));
  const projects = useQuery({queryKey:['projects','all'],enabled:props.active && !props.blocked,queryFn:async({signal}) => readProjects(await requestJson('/api/m01/projects?status=all&keyword=',{signal}))});
  function choose(value: string) {
    const keepExports = Boolean(protectedWork());
    setVisited(old => [value, ...old.filter(month => month !== value)].filter((month, index) =>
      index < 3 || work.editing.has(month) || (keepExports && work.exports.has(month))));
    setYm(value);
  }
  return <section className="wb-surface big-page page-shell page-shell--flow" data-page-layout="flow" aria-label="月度会大表">
    <div data-page-chrome className="wb-toolbar big-period"><div className="big-period-picker"><span>核算月</span><TimePicker label="大表核算月" value={ym} onChange={choose} modes={['月']} singleEntry disabled={props.blocked} /></div></div>
    {visited.map((month, index) => <div className="big-month" key={month} hidden={month !== ym} inert={month !== ym}><BigMonth {...props} work={work} keepGrid={index < 3} ym={month} active={props.active && month === ym} projects={projects.data ?? []} projectsRead={projects}
      noteMinimum={halfScreen ? halfScreenNoteWidth : manualWidths.note} /></div>)}
  </section>;
}

function BigMonth({ym,me,blocked,active,projects,projectsRead,keepGrid,work,noteMinimum}: Props & {
  work:MonthWork;keepGrid:boolean;ym:string;projects:Project[];projectsRead:ReadLike<Project[]>;noteMinimum:number;
}) {
  const projectsError = projectsRead.error?.message ?? '';
  const root = useRef<HTMLDivElement>(null), client = useQueryClient();
  const {message}=App.useApp();
  const queryKey = ['big',ym];
  const query = useQuery({queryKey,enabled:active && !blocked,queryFn:({signal}) => getBig(ym,signal)});
  const [picking,setPicking]=useState(false),revision=useRef(0);
  const saves=useCellSaveQueue<Draft,BigData>({
    enabled:active&&!blocked&&Boolean(me),canWrite:!query.isPending&&!query.isError,stopOnRejection:true,recoverInterrupted:true,
    read:reload,
    write:(draft,signal)=>saveBigCell(ym,draft.warehouse,draft.key,draft.value,signal),
    validate:draft=>query.data?.rows.some(row=>row.warehouse===draft.warehouse)?'':'项目已不在大表中，请取消此项或重新选题。',
    acknowledge:(current,submitted)=>current.revision===submitted.revision?undefined:{...current,original:submitted.value},
    saved:()=>'',
  },{key:`big:${ym}`,label:'大表',pending:picking});
  const {drafts,busy,uncertain,verified,error}=saves;
  const dirty = Object.keys(drafts).length > 0;
  const retain = picking || dirty || busy || uncertain;
  useLayoutEffect(() => {
    if (retain) work.editing.add(ym);
    return () => { work.editing.delete(ym); };
  }, [work, ym, retain]);
  // constraint: a POST export may outlive its paused dialog until its readback settles.
  const markExportDialog = useCallback((list: HTMLOListElement | null) => {
    if (list) work.exports.add(ym);
  }, [work, ym]);
  useLayoutEffect(() => () => { work.exports.delete(ym); }, [work, ym]);
  const disabled = blocked || !active || !me || uncertain || query.isPending || query.isError;
  const controlsDisabled = disabled || busy || dirty || query.isFetching;
  const readState = readPhase(query);
  const placeheld = query.data === undefined;
  async function reload() {
    await client.invalidateQueries({refetchType:'none'});
    await client.cancelQueries({queryKey,exact:true});
    if(me)void client.invalidateQueries({queryKey:['history',`${me.id}:${me.account}`],exact:true});
    return client.fetchQuery({queryKey,staleTime:0,queryFn:({signal}) => getBig(ym,signal)});
  }
  async function selection(selected: string[]) {
    if(controlsDisabled)return false;
    const saved=await saves.run(signal=>saveBigSelection(ym,selected,signal),()=>'')==='saved';
    if(saved)void message.success('项目与顺序已保存。');
    return saved;
  }
  const reconcileExport=()=>saves.reconcile('导出结果待核实，请重读核对本月名单。').finally(() => { work.exports.delete(ym); });
  const scale=Number(me?.ui_scale_css ?? 1);
  const columns=useMemo<(ColDef<BigGridRow>|ColGroupDef<BigGridRow>)[]>(() => {
    function value(key: AutoKey|DerivedKey|ManualKey,row: BigGridRow|undefined) {
      if (!row) return null;
      if ('totals' in row) return row.totals[key as TotalKey] ?? null;
      return key in row.auto ? row.auto[key as AutoKey] : key in row.derived ? row.derived[key as DerivedKey] : row.manual[key as ManualKey].value;
    }
    const formatNumber = (key: AutoKey|DerivedKey, amount: unknown, pinned: boolean) =>
      amount==null ? (pinned?'':'—') : key.endsWith('rate') ? `${(Number(amount)*100).toFixed(1)}%` : money(String(amount));
    const number=(key:AutoKey|DerivedKey,label:string,tip?:string):ColDef<BigGridRow> => {
      const rateWidth = key === 'use_rate' || key === 'output_rate' ? rateWidths[key] : undefined;
      return {
        colId:key,headerName:label,headerTooltip:tip??label,
        cellClass:'big-money',wrapText: rateWidth !== undefined,
        valueGetter:layoutCallback(p=>value(key,p.data)),valueFormatter:p=>formatNumber(key,p.value,Boolean(p.node?.rowPinned)),
        ...(rateWidth === undefined ? contentColumn<BigGridRow>('bounded',(row,measure,pinned)=>
          measure.text(formatNumber(key,value(key,row),pinned),{tabular:true,weight:pinned?600:400}))
          : contentColumn<BigGridRow>('bounded',undefined,measure=>measure.px(rateWidth))),
      };
    };
    const manual=(key:EditableManualKey):ColDef<BigGridRow> => {
      const headerName = key==='contract' ? '合同\n（预估）价' : key==='output_cum' ? '产值累计\n（含税）' : labels[key];
      return {colId:key,headerName,headerTooltip:key==='open_ym'?'开工时间，YYYY-MM':labels[key],
        cellClass:key==='note'?'big-manual-cell':'big-manual-cell big-money',wrapText:true,
        valueGetter:layoutCallback(p=>value(key,p.data)),
        cellRendererSelector:p=>p.node.rowPinned?undefined:{component:ManualCell,params:{field:key}},
        valueFormatter:p=>bigManualText(key,p.value ?? null),
        ...contentColumn<BigGridRow>(key==='note'?'demand':'bounded',undefined,measure=>measure.px(key==='note'?noteMinimum:manualWidths[key])),
      };
    };
    const grouped = (column: ColDef<BigGridRow>, style: string): ColDef<BigGridRow> => ({
      ...column, headerClass: style, cellClass: `${column.cellClass ?? ''} ${style}`,
    });
    const boundary = (column: ColDef<BigGridRow>) => grouped(column, 'big-group-start');
    const shaded = (column: ColDef<BigGridRow>, index: number) =>
      grouped(column, index === 0 ? 'big-group-start big-group-tint' : 'big-group-tint');
    return [
      {headerName:'项目',marryChildren:true,children:[
        {field:'seq',headerName:'序号',pinned:'left',valueGetter:layoutCallback(p=>p.node?.rowPinned?'':p.data?.seq),...contentColumn('bounded')},
        {field:'display',headerName:'项目名称',pinned:'left',wrapText:true,autoHeight:true,
          ...contentColumn('demand',undefined,measure=>measure.px(100))},
        {...manual('open_ym'),pinned:'left'},
      ]},
      {headerName:'辅材使用（不含税）',headerClass:'big-group-start big-group-tint',marryChildren:true,children:[
        number('hw_cum','焊材累计','提取合计：历史值＋所选年12个月，原单入库金额'),number('hw_mon','焊材当月'),
        number('qt_cum','三气累计','气体提取合计：历史值＋所选年12个月，原单入库金额'),number('qt_mon','三气当月'),
      ].map(shaded)},
      {headerName:'机械使用与测算',headerClass:'big-group-start',marryChildren:true,children:[boundary(number('rent_cum','外租机械\n开工累计','有效零租含税＋包月含税，开工累计')),number('rent_mon','外租机械当月'),number('lease_cum','设备租赁\n开工累计','有效内租设备，开工累计'),number('lease_mon','设备租赁当月'),number('total_cum','合计','外租机械开工累计＋设备租赁开工累计'),manual('mech_est'),number('use_rate','使用率','合计÷机械费测算；零分母留空')]},
      {headerName:'产值',headerClass:'big-group-start big-group-tint',marryChildren:true,children:[
        number('output_rate','产值完成率','产值累计÷合同（预估）价；零分母留空'),manual('contract'),manual('output_cum'),
      ].map(shaded)},
      boundary(number('mat_cum','主材累计\n（含税）','本项目纳入集采台账的合同结算合计')),
      boundary({colId:'oil',headerName:labels.oil,headerTooltip:'油卡累计充值＋累计特殊费用自定义额＋截至月大表额外值；在油卡管理维护',cellClass:'big-money',valueGetter:layoutCallback(p=>value('oil',p.data)),
        ...contentColumn<BigGridRow>('bounded',(row,measure,pinned)=>{
          const amount = value('oil',row);
          const pending = 'oil_linked' in row && !row.oil_linked;
          const text = amount==null && (pinned||pending)?'':money(String(amount));
          return measure.text(text,{tabular:true,weight:pinned?600:400})+(pending?measure.text(' '+oilPendingLabel):0);
        }),
        cellRenderer:(p:ICellRendererParams<BigGridRow>)=>p.node.rowPinned ? p.value==null?'':money(String(p.value)) : p.data && 'oil_linked' in p.data && p.data.oil_linked ? money(String(p.value)) : <span title="旧用油完整总额，待接续核对；请在油卡管理查看">{p.value==null?'':money(String(p.value))}<span className="muted"> {oilPendingLabel}</span></span>}),boundary(manual('note')),
    ];
  },[noteMinimum]);
  const total=useMemo<BigSummaryRow[]>(() => query.data?.rows.length ? [{warehouse:'__total',display:'合计',totals:query.data.totals}] : [],[query.data]);
  const rows = query.data?.rows ?? emptyBig;
  const rowKeys = useMemo(() => query.data && new Set(rows.map(row => row.warehouse)), [query.data, rows]);
  const contentWidths = useMemo(() => ({ rows, totals: total }), [rows, total]);
  const cellErrors = JSON.stringify(Object.entries(drafts).filter(([, draft]) => draft.error).map(([id, draft]) => [id, draft.error]));
  const measurement = useMemo(() => ({
    remeasureOnValueChange: wrappingValueColumns,
    signature: (row: BigGridRow, column: string) => 'totals' in row || !isEditableColumn(column)
      ? JSON.stringify(row) : JSON.stringify([row.manual[column], cellErrors]),
  }), [cellErrors]);
  const presentation = useGridPresentation({table: 'monthly-big', root, active, rows, totals: total, columns, rowId: bigRowId, scale,
    contentWidths, measurement, scope: ym, identity: ym});
  return <>
    <div data-page-chrome className="wb-toolbar big-toolbar"><div className="big-project-state"><span className="big-count">{query.data ? `${query.data.rows.length} 个项目` : readState === 'error' ? '项目数尚未读取' : readState === 'reading' ? '正在读取项目数…' : '尚未读取项目数'}</span>{query.data && <span className="big-selection-source">{query.data.selection.fixed ? `${ym} 名单已固定` : query.data.selection.source === 'legacy' ? '沿用原项目名单，待固定' : query.data.selection.source === 'default' ? '默认项目名单，待固定' : `名单沿用 ${query.data.selection.source}，待固定`}</span>}</div><div className="big-export-actions wb-toolbar-actions">
      <Button htmlType="button" disabled={controlsDisabled || !!projectsError || !query.data} onClick={()=>setPicking(true)}>选择项目与排序…</Button>
      <SettlementExport method="POST" onSettled={reconcileExport} scope={`${ym} 月度会大表`} url={`/api/m07/big/export?${new URLSearchParams({period:ym})}`} paused={!active || blocked} disabled={controlsDisabled || !query.data?.rows.length}>
        <p>{ym}，{query.data?.rows.length} 个项目，原模板 Excel</p><ol className="big-export-list" ref={markExportDialog}>{query.data?.rows.map(r=><li key={r.warehouse}>{r.display}</li>)}</ol>
      </SettlementExport>
    </div></div>
    {(uncertain || error && !dirty) && error && <p className="notice" role="alert">{error}<Button htmlType="button" disabled={busy || blocked} onClick={()=>{
      void projectsRead.refetch();void saves.reread();
    }}>重读核对</Button></p>}
    {uncertain && <p className="notice" role="alert">核对刚才的保存结果后再继续。<Button htmlType="button" disabled={!verified || busy || query.isFetching || query.isError} onClick={()=>{saves.confirm();}}>已核对，保留输入继续</Button></p>}
    <MissingRowDrafts drafts={drafts} rowKeys={rowKeys} draftRowKey={draft => draft.warehouse}
      label={draft => `${draft.warehouse} ${labels[draft.key]}`} disabled={blocked || busy || uncertain}
      cancel={(key, draft) => {
        if (draft.error && draft.error === error) saves.clearFeedback();
        saves.update(current => discardReadModeCellDraft(current, key));
      }} />
    <ReadStatusLane phase={readState} announce="正在读取月度会大表…" className="big-read-status">
      {(readState === 'error' || readState === 'stale') && <ReadFailure read={query} retained="大表更新失败，保留上次结果。" />}
      {projectsRead.isError && <ReadFailure read={projectsRead} label="项目清单" retained="项目清单更新未成功，保留上次结果。" />}
    </ReadStatusLane>
    {keepGrid && <FirstReadRegion phase={query.data ? 'content' : readState === 'error' ? 'error' : 'pending'} placeholder={<div className="big-grid big-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={readState === 'error'} /></div>}>
    {placeheld ? <div className="big-grid big-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={readState === 'error'} /></div> : query.data && <BigCells.Provider value={{saves,disabled,
      change:(row,key,value)=>{const id=keyOf(row.warehouse,key);saves.update((drafts,writing)=>{const old=drafts[id],next={...drafts,[id]:{warehouse:row.warehouse,key,value,original:old?.original??row.manual[key].value??'',error:'',revision:++revision.current}};if(!writing&&value===next[id]!.original)delete next[id];return next;});}}}>
      {!query.data.mat_available && <p className="notice">主材累计暂不可得，请先核对集采取数。</p>}
      <PreparedGrid presentation={presentation} className={`big-grid${query.data.rows.length ? '' : ' is-empty'}`} grid={{theme:bigTheme,domLayout:'autoHeight',
        getRowId:p=>p.data.warehouse,defaultColDef:{resizable: true,sortable:false,suppressMovable:true,wrapHeaderText:true},
        groupHeaderHeight:pageGridGeometry(scale).groupHeaderHeight,suppressScrollOnNewData:true,suppressColumnVirtualisation:true,
        overlayNoRowsTemplate:`<span>${query.data.candidates.length ? '未选择项目，请使用“选择项目与排序”。' : '当前没有在建非壳项目，请核对项目档案。'}</span>`,
}} />
    </BigCells.Provider>}
    </FirstReadRegion>}
    <DialogPresence>{picking && query.data && <ProjectOrder data={query.data} projects={projects} busy={busy} disabled={controlsDisabled} paused={!active || blocked} save={selection} close={()=>setPicking(false)} />}</DialogPresence>
  </>;
}

function ProjectOrder({data,projects,busy,disabled,paused,save,close}:{data:BigData;projects:Project[];busy:boolean;disabled:boolean;paused:boolean;save:(selected:string[])=>Promise<boolean>;close:()=>void}) {
  const available=projects.filter(p=>data.candidates.some(c=>c.warehouse===p.warehouse_name));
  const [selected,setSelected]=useState(()=>[...data.selected]);
  const [order,setOrder]=useState(()=>[...data.selected,...data.candidates.map(c=>c.warehouse).filter(wh=>!data.selected.includes(wh))]);
  const ordered=order.flatMap(wh=>available.filter(p=>p.warehouse_name===wh));
  const dirty=selected.join('\0')!==data.selected.join('\0');
  const closing=useDialogClose({busy,dirty,close,active:!paused});
  function move(index:number,offset:number) {const next=[...order];[next[index],next[index+offset]]=[next[index+offset]!,next[index]!];setOrder(next);setSelected(next.filter(wh=>selected.includes(wh)));}
  const missing=data.candidates.some(c=>!available.some(p=>p.warehouse_name===c.warehouse));
  return <BusinessModal open={!paused} layout="pane" requestClose={closing.requestClose} titleId="big-order-title" className="big-order-dialog"><DialogContents title={`${data.month}，选择项目与排序`} titleId="big-order-title" closing={closing}>
    <ProjectSelectionOrder projects={ordered} selected={selected.flatMap(wh=>available.filter(p=>p.warehouse_name===wh).map(p=>p.id))} choose={ids=>setSelected(ids.flatMap(id=>{const p=available.find(p=>p.id===id);return p?.warehouse_name?[p.warehouse_name]:[];}))} move={move} disabled={busy || disabled || missing} label="大表项目选择与顺序" />
    <p className="big-order-summary">{selected.length} 个项目，页面与导出同序</p>
    {missing && <p className="notice" role="alert">项目档案已变化，请关闭后重读再选。</p>}
    {!selected.length && <p>保存后大表为空；以后可重新选择项目。</p>}
    <div className="dialog-actions"><Button htmlType="button" disabled={busy} onClick={closing.requestClose}>取消</Button><Button htmlType="button" type="primary" loading={busy} disabled={disabled || missing || (!dirty && data.selection.fixed)} onClick={()=>void save([...selected]).then(ok=>{if(ok)close();})}>保存项目与顺序</Button></div>
  </DialogContents></BusinessModal>;
}
