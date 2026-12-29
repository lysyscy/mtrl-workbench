import { useAmountComparator } from '@/shared/api/use-amount-comparator';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import { searchWithinRows, useGridSearch } from '@/shared/grid/grid-search';
import { AnimatePresence } from 'motion/react';
import Button from 'antd/es/button';
import App from 'antd/es/app';
import Checkbox from 'antd/es/checkbox';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import { createContext, useContext, useEffect, useId, useMemo, useReducer, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AgGridReact } from 'ag-grid-react';
import type { CellDoubleClickedEvent, ColDef, GridApi, ICellRendererParams, IHeaderParams, ValueFormatterParams } from 'ag-grid-community';
import { readProjects, requestJson, uncertainWrite } from '@/shared/api/api';
import type { Identity } from '@/shared/api/api';
import { ProjectPicker } from '@/shared/ui/ledger-controls';
import { pageGridGeometry, fixedWidth, gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { createDomCellRenderer, syncEllipsisSpan, syncNativeButton, syncNativeCheckbox, syncStatusTag } from '@/shared/grid/grid-cell-dom';
import { useGridWidths } from '@/shared/grid/grid-widths';
import { GridColumnSettingsTrigger, useGridColumnSettings } from '@/shared/grid/grid-column-settings';
import { useRetainedGridColumns } from '@/shared/grid/grid-layout';
import { EnumTag } from '@/shared/ui/enum-tag';
import { contractApprovalStatuses, contractMoneyKeys, nextArchiveNumbers, contractWrite, readContracts, contractHistoryDate, contractRemarkText, historyContractRemark } from './contracts-api';
import { contractColumnWidth, contractTotalSamples, isContractAmount } from './contract-column-widths';
import type { ContractRow } from './contracts-api';
import { cents, decimal, money, receipt, searchKey } from '@/shared/api/api';
import { ContractEditor, archiveNoHint } from './contract-dialog';
import { createInlineFieldQueue } from '@/shared/api/inline-field-queue';
import { ReadModeCell, readModeEditorKey } from '@/shared/grid/read-mode-cell';
import { BusinessModal } from '@/shared/ui/business-modal';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { ContractFetch, ContractSettings } from './contract-tools';
import { ContractExports } from './contract-export';
import { ContractSubtableDialog } from './contract-subtables';
import { useContractSubtables } from './use-contract-subtables';
import { ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';

const defaultColumn: ColDef<ContractRow> = {sortable:true,resizable:true,suppressMovable:true,suppressAutoSize:true,wrapText:false,autoHeight:false,wrapHeaderText:false,autoHeaderHeight:false};
const contractRowId = (row: ContractRow) => row.id;

type ContractSelection={visibleCount:number;selectedVisible:number;pending:boolean;chooseAll:(checked:boolean)=>void};
const ContractSelectionContext=createContext<ContractSelection>(null!);
function ContractSelectionHeader(){
  const {visibleCount, selectedVisible, pending, chooseAll} = useContext(ContractSelectionContext);
  return <Checkbox aria-label="选择当前合同" disabled={pending}
    checked={visibleCount > 0 && selectedVisible === visibleCount}
    indeterminate={selectedVisible > 0 && selectedVisible < visibleCount}
    onChange={event => chooseAll(event.target.checked)} />;
}
const amountSubtables = new Map<string, { kind: 'supplier' | 'trade' | 'payment'; label: string }>([
  ['inv_sum', {kind: 'supplier', label: '供应商发票'}],
  ['trade_inv_sum', {kind: 'trade', label: '贸易公司发票'}],
  ['pay_sum', {kind: 'payment', label: '付款'}],
]);
const approvalOptions = ['', ...contractApprovalStatuses, '无状态'].map(value => ({ value, label: value || '全部' }));
const initialFilters=()=>({onlyMissing:false,projects:[] as number[],tag:'纳入台账',arch:'',approval:''});
const inlineKeys = ['remark','arch_no','ret_date','payment_term','payment_method'] as const;
type InlineKey = typeof inlineKeys[number];
type TextKey = Exclude<InlineKey, 'payment_method'>;
type InlineDraft = { value: string; error: string };
type InlineDrafts = Record<string, InlineDraft>;
type InlineControl = {
  disabled: boolean;
  uncertain: boolean;
  error: string;
  methods: string[];
  drafts: InlineDrafts;
  saving: (cellKey: string) => boolean;
  change: (cellKey: string, draft: InlineDraft) => void;
  update: (change: (drafts: InlineDrafts) => InlineDrafts) => void;
  save: (row: ContractRow, key: InlineKey | 'arch', value: string) => Promise<boolean>;
  next: (row: ContractRow) => string;
};
const VALID_DATE=/^\d{4}-\d{2}-\d{2}$/;
const inlineLabels: Record<TextKey, string> = { remark: '备注', arch_no: '存档号', ret_date: '寄回日期', payment_term: '账期' };
function ContractEditableHeader({ displayName }: IHeaderParams<ContractRow>) {
  return <>{displayName}<svg className="contract-edit-pencil" data-grid-header-adornment aria-hidden="true" viewBox="0 0 16 16">
    <path d="m3 10 7.5-7.5 3 3L6 13H3zM9 4l3 3" />
  </svg></>;
}
const methodTones: Record<string, string> = { 现汇: 'cyan', 银行承兑: 'ochre', 商业承兑: 'ochre', 供应链: 'blue', 其他: 'cyan' };
const contractLabel = (row: ContractRow) => row.contract_no || row.material;

function contractCell(
  sync: (gui: HTMLDivElement, params: ICellRendererParams<ContractRow>) => void,
) {
  return createDomCellRenderer<ContractRow>({render: sync, update: sync});
}

function cellElement<K extends keyof HTMLElementTagNameMap>(parent: HTMLElement, tag: K, index = 0): HTMLElementTagNameMap[K] {
  const existing = parent.children[index];
  if (existing?.localName === tag) return existing as HTMLElementTagNameMap[K];
  return parent.appendChild(parent.ownerDocument.createElement(tag));
}

type ContractInlineCell = ICellRendererParams<ContractRow> & {control: () => InlineControl};

function ContractTextCell({data: row, node, control, field}: ContractInlineCell & {field: TextKey}) {
  const [, renderDraft] = useReducer(revision => revision + 1, 0);
  if (!row || node.rowPinned) return null;
  const editor = control(), cellKey = `${row.id}:${field}`, label = `${contractLabel(row)} ${inlineLabels[field]}`;
  const committed = field === 'remark' ? contractRemarkText(row.remark) : row[field];
  const history = field === 'remark' ? contractHistoryDate(row.remark) : '';
  const placeholder = field === 'arch_no' ? archiveNoHint(editor.next(row)) : undefined;
  return <ReadModeCell cellKey={cellKey} label={label} value={committed}
    compactRead allowEditWhileSaving allowCancelWhileUnknown disabled={editor.disabled} openDatePickerOnClick={field === 'ret_date'}
    saves={{
      drafts: editor.drafts, busy: editor.saving(cellKey), uncertain: editor.uncertain, error: editor.error,
      save: () => {
        const draft = control().drafts[cellKey];
        if (draft) void control().save(row, field, draft.value);
      },
      update: change => { control().update(drafts => change(drafts, control().saving(cellKey))); renderDraft(); },
    }}
    onChange={value => { control().change(cellKey, {value, error: ''}); renderDraft(); }}
    renderEditor={({value, label, invalid, change, commit}) => <input
      type={field === 'ret_date' ? 'date' : 'text'} size={1} data-read-mode-focus
      aria-label={label} aria-invalid={invalid || undefined} placeholder={placeholder} value={value}
      title={field === 'ret_date' ? undefined : value}
      maxLength={field === 'remark' ? 255 - (history ? historyContractRemark(history, '').length : 0) : 32}
      onChange={event => {
        const value = event.currentTarget.value;
        if (field === 'ret_date' && VALID_DATE.test(value)) commit(value);
        else change(value);
      }}
      onKeyDown={event => {
        if (field !== 'arch_no' || value.trim() || readModeEditorKey(event.key, {
          active: false, isComposing: event.nativeEvent.isComposing, keyCode: event.keyCode,
        }) !== 'commit') return;
        event.preventDefault();
        change(control().next(row));
      }} />}
  />;
}

function ContractPaymentMethod({data: row, node, control}: ContractInlineCell) {
  const [intent, setIntent] = useState<'focus' | 'open' | null>(null);
  const failureId = useId();
  if (!row || node.rowPinned) return null;
  const editor = control(), label = `${contractLabel(row)} 合同付款方式`;
  const cellKey = `${row.id}:payment_method`, draft = editor.drafts[cellKey], text = draft?.value ?? row.payment_method;
  const locked = editor.disabled || editor.uncertain;
  const failure = draft?.error;
  if (intent && !locked) return <Select autoFocus defaultOpen={intent === 'open'} className="contract-inline-select" aria-label={label}
    aria-describedby={failure ? failureId : undefined} status={failure ? 'error' : ''}
    value={text} onBlur={() => setIntent(null)}
    {...(failure ? {
      popupMatchSelectWidth: false,
      popupRender: menu => <>{menu}<div className="contract-method-error" id={failureId} role="alert">{failure}</div></>,
      onOpenChange: open => { if (!open) setIntent(null); },
    } : {})}
    options={['',...editor.methods].map(value => ({value,label:value ? <EnumTag kind="payMethod" value={value}/> : '未约定'}))}
    onChange={value => {
      setIntent(null);
      control().change(cellKey, {value, error: ''});
      void control().save(row, 'payment_method', value);
    }} />;
  const tone = methodTones[text];
  const trigger = <button className="contract-scroll-method" type="button" role="combobox" aria-expanded={false} aria-haspopup="listbox"
    aria-label={label} disabled={locked}
    onFocus={event => { if (!failure && event.currentTarget.matches(':focus-visible')) setIntent('focus'); }}
    onPointerDown={event => { if (event.pointerType === 'mouse' && event.button === 0) {event.preventDefault();setIntent('open');} }}
    onClick={() => setIntent('open')} onKeyDown={event => {
      if (event.key === 'ArrowDown') {event.preventDefault();setIntent('open');}
    }}>
    {text ? <span className={`ant-tag enum-tag${tone ? ` category-${tone}` : ''}`}>{text}</span> : '未约定'}
  </button>;
  if (!draft || !draft.error && !editor.uncertain) return trigger;
  return <span className="read-mode-cell">
    <span className="read-mode-cell-slot">{trigger}
      <span className="read-mode-cell-feedback" role={editor.uncertain ? 'status' : 'alert'}
        title={editor.uncertain ? editor.error : draft.error}>{editor.uncertain ? editor.error : draft.error}</span>
    </span>
    <span className="read-mode-cell-recovery">
      {!editor.uncertain && <button type="button" disabled={editor.disabled || editor.saving(cellKey)}
        onClick={() => {setIntent(null);void control().save(row, 'payment_method', draft.value);}}>重试</button>}
      <button type="button" disabled={editor.disabled || editor.saving(cellKey)} onClick={() => {
        setIntent(null);
        control().update(({[cellKey]: _draft, ...rest}) => rest);
      }}>取消</button>
    </span>
  </span>;
}
function ContractRemarkEditor({ row, initial, busy, disabled, paused, error, save, close }: { row:ContractRow;initial:string;busy:boolean;disabled:boolean;paused:boolean;error:string;save:(value:string)=>Promise<boolean>;close:()=>void }) {
  const [text,setText]=useState(initial);
  const closing=useDialogClose({busy,dirty:text!==initial,close});
  const date=contractHistoryDate(row.remark),maxLength=255-(date?historyContractRemark(date,'').length:0);
  return <BusinessModal open={!paused} className="contract-work-dialog contract-remark-editor" titleId="contract-remark-title" requestClose={closing.requestClose}><DialogContents title="编辑合同备注" titleId="contract-remark-title" closing={closing}>
    <p className="muted">{row.contract_no||row.material}{date?`，历史核对截至 ${date}`:''}</p>
    <Input.TextArea autoFocus aria-label="合同备注全文" value={text} maxLength={maxLength} showCount disabled={busy||disabled} onChange={event=>setText(event.target.value)}/>
    {error&&<p className="notice" role="alert">{error}</p>}
    <div className="dialog-actions"><Button htmlType="button" disabled={busy} onClick={closing.requestClose}>取消</Button><Button htmlType="button" type="primary" disabled={busy||disabled} onClick={()=>void save(text).then(ok=>{if(ok)close();})}>{busy?'正在保存…':'保存'}</Button></div>
  </DialogContents></BusinessModal>;
}
export function ContractsPage({ me,blocked,active }: { me:Identity|null;blocked:boolean;active:boolean }) {
  const { message }=App.useApp();
  const announce=(text:string)=>{void message.success({key:'contract-success',content:text,duration:3});};
  const client=useQueryClient(),grid=useRef<GridApi<ContractRow>|null>(null),root=useRef<HTMLDivElement>(null),lock=useRef(false),pendingFocus=useRef(0);
  const { applied: search, pending: searchBusy, input: searchInput, reset: setSearch } = useGridSearch(active && !blocked);
  const [filters,setFilters]=useState(initialFilters),[picked,setPicked]=useState<Set<number>>(()=>new Set()),[trade,setTrade]=useState(false);
  const editorSequence=useRef(0);
  const [editors,setEditors]=useState<Record<string,{row:ContractRow|null;materialOnly:boolean;presenceId:number}>>({}),[editorId,setEditorId]=useState<string|null>(null),[tool,setTool]=useState<'fetch'|'party'|null>(null);
  function openEditor(row:ContractRow|null,materialOnly=Boolean(row)){const key=row?`${row.id}:${materialOnly?'material':'full'}`:'new',presenceId=++editorSequence.current;setEditors(old=>old[key]?old:{...old,[key]:{row,materialOnly,presenceId}});setEditorId(key);}
  function closeEditor(key:string){setEditors(old=>{const next={...old};delete next[key];return next;});setEditorId(current=>current===key?null:current);}
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[uncertain,setUncertain]=useState(false);
  const [params]=useSearchParams();
  const [inlineDirty,setInlineDirty]=useState(false),[subtable,setSubtable]=useState<{row:ContractRow;kind:'supplier'|'trade'|'payment'}|null>(null);
  const [remarkEditor,setRemarkEditor]=useState<{row:ContractRow;initial:string}|null>(null);
  function openRemark(row:ContractRow,value:string){setRemarkEditor({row,initial:value});}
  const inlineDraftRef=useRef<InlineDrafts>({});
  const submissions=useRef(new Map<string, {value: string; result: Promise<boolean>}>());
  const subtables=useContractSubtables(me?.id,!blocked&&active&&Boolean(me)),[sort,setSort]=useState('');
  const query=useQuery({queryKey:['contracts'],enabled:!blocked&&active,refetchOnMount:'always',queryFn:async({signal})=>readContracts(await requestJson('/api/m11/list',{signal}))});
  const projects=useQuery({queryKey:['projects','all'],enabled:!blocked&&active,queryFn:async({signal})=>readProjects(await requestJson('/api/m01/projects?status=all&keyword=',{signal}))});
  const rows=useMemo(()=>query.data?.rows??[],[query.data?.rows]);
  const compareAmounts = useAmountComparator(rows);
  const archiveNumbers=useMemo(()=>nextArchiveNumbers(rows),[rows]);
  const nextArchiveNo=(row:ContractRow)=>archiveNumbers.get(row.project_key)??'1';
  const projectRows=useMemo(()=>projects.data??[],[projects.data]);
  const projectNames = useMemo(() => {
    const names = new Map<string | null, string>();
    for (const project of projectRows) {
      if (!names.has(project.warehouse_name)) names.set(project.warehouse_name, project.disp);
    }
    return names;
  }, [projectRows]);
  const missingCount = useMemo(() => rows.filter(row => row.tag === '纳入台账' && row.missing_in_i8).length, [rows]);
  const onlyMissing = missingCount > 0 && filters.onlyMissing;
  const scope = useMemo(() => {
    const warehouses = new Set(projectRows.filter(project => filters.projects.includes(project.id)).map(project => project.warehouse_name));
    return rows.filter(row =>
      (!onlyMissing || row.missing_in_i8) &&
      (!filters.tag || row.tag === filters.tag) &&
      (!filters.arch || (row.arch || '未存档') === filters.arch) &&
      (!filters.approval || (row.approve_status ?? '无状态') === filters.approval) &&
      (!filters.projects.length || warehouses.has(row.project_key)));
  }, [rows, projectRows, filters, onlyMissing]);
  const searchable = useMemo(() => (query.data?.columns ?? []).filter(column => column.key !== 'ops'), [query.data?.columns]);
  const needle = searchKey(search);
  const find = useMemo(() => searchWithinRows(scope, (row, needle) =>
    searchKey(projectNames.get(row.project_key) ?? '').includes(needle) ||
      searchable.some(column => {
        const value = row[column.key as keyof ContractRow];
        const text = value === null && (contractMoneyKeys as readonly string[]).includes(column.key) ? '未确定' : String(value ?? '');
        const normalized = searchKey(text);
        return normalized.includes(needle) || (column.type === 'date' && normalized.replaceAll('-', '/').includes(needle));
      })), [scope, projectNames, searchable]);
  const shown = useMemo(() => find(needle), [find, needle]);
  const totalRow=useMemo(()=>shown.length?[{id:-1,material:'合计',...Object.fromEntries(contractMoneyKeys.map(key=>[key,decimal(shown.reduce((sum,row)=>sum+cents(row[key]??'0'),0n))]))} as ContractRow]:[],[shown]);
  const rowIds = useMemo(() => new Set(rows.map(row => row.id)), [rows]);
  const visibleIds = useMemo(() => new Set(shown.map(row => row.id)), [shown]);
  let selectedCount = 0, hidden = 0;
  for (const id of picked) {
    if (!rowIds.has(id)) continue;
    selectedCount++;
    if (!visibleIds.has(id)) hidden++;
  }
  const unavailable=blocked||!active||!me||busy||uncertain||query.isPending||query.isError||query.isFetching||!projects.data||projects.isError;

  useEffect(()=>{setPicked(old=>{const next=new Set([...old].filter(id=>rowIds.has(id)));return next.size===old.size?old:next;});},[rowIds]);
  useEffect(()=>{if(!active)return;const id=Number(params.get('contract'));if(id>0&&query.data){const row=query.data.rows.find(row=>row.id===id);pendingFocus.current=id;if(row){setEditorId(null);setFilters({...initialFilters(),tag:''});setSearch('');grid.current?.ensureNodeVisible(node=>node.data?.id===id,'middle');}else {setEditorId(null);setError('合同已不在列表中，请重读核对。');}}},[params.get('contract'),active,Boolean(query.data)]);
  async function refresh(){
    await client.invalidateQueries({refetchType:'none'});
    await client.cancelQueries({queryKey:['contracts'],exact:true});
    await client.fetchQuery({queryKey:['contracts'],staleTime:0,queryFn:async({signal})=>readContracts(await requestJson('/api/m11/list',{signal}))});
  }
  async function reread(){try{await refresh();setUncertain(false);setError('');announce('已重读合同。');}catch(failure){setError(failure instanceof Error?failure.message:'重读失败，请重试。');}}
  async function tag(ids:number[],value:string){
    if(unavailable||lock.current||!ids.length)return;
    lock.current=true;setBusy(true);setError('');let written=false;
    try{const result=await contractWrite('/api/m11/tag',{ids,tag:value});written=true;setPicked(old=>new Set([...old].filter(id=>!ids.includes(id))));await refresh();announce(receipt(result));}
    catch(failure){setUncertain(true);setError(`${written?'标记已保存，列表重读失败。':'标记结果待核实。'}${failure instanceof Error?failure.message:'请重读核对。'}勿重复操作。`);}
    finally{lock.current=false;setBusy(false);}
  }
  function updateInline(change: (drafts: InlineDrafts) => InlineDrafts) {
    const before = inlineDraftRef.current, after = change(before);
    if (before === after) return;
    inlineDraftRef.current = after;
    setInlineDirty(Object.keys(after).length > 0);
    for (const name of Object.keys(before)) {
      if (!Object.hasOwn(after, name)) {
        const [id, key] = name.split(':');
        if (id && key) refreshInlineCell(id, key);
      }
    }
  }
  function refreshInlineCell(id: string, key: string) {
    const api = grid.current, node = api?.getRowNode(id);
    if (api && node && !api.isDestroyed()) api.refreshCells({force:true,rowNodes:[node],columns:[key]});
  }
  function changeInline(cellKey: string, draft: InlineDraft) {
    inlineDraftRef.current[cellKey] = draft;
    setInlineDirty(true);
  }
  const [fieldQueue]=useState(()=>createInlineFieldQueue(
    ()=>{lock.current=true;setBusy(true);setError('');},
    ()=>{lock.current=false;setBusy(false);},
  ));
  const fieldScope=useRef({blocked,active,owner:me?`${me.id}:${me.account}`:'',uncertain});fieldScope.current={blocked,active,owner:me?`${me.id}:${me.account}`:'',uncertain};
  useEffect(()=>{fieldScope.current.blocked=blocked;return()=>{fieldScope.current.blocked=true;fieldQueue.interruptPending();};},[]);
  function saveField(row:ContractRow,key:InlineKey|'arch',value:string):Promise<boolean> {
    if(blocked||!active||!me||fieldScope.current.uncertain||query.isError||!query.data)return Promise.resolve(false);
    const name=`${row.id}:${key}`,owner=fieldScope.current.owner;
    const submitted = submissions.current.get(name);
    if (submitted?.value === value) return submitted.result;
    const draft = inlineDraftRef.current[name];
    const markDraft = (reason: string) => {
      if (draft && inlineDraftRef.current[name] === draft) changeInline(name, {value, error: reason});
    };
    const interrupt = () => markDraft('尚未保存，请核对后重试或取消。');
    const result = fieldQueue.push(name,async()=>{
      const scope=fieldScope.current;
      if(scope.blocked||!scope.active||scope.uncertain||scope.owner!==owner){interrupt();return 'pause';}
      let written=false;
      try{
        const latest=client.getQueryData<{rows:ContractRow[]}>(['contracts'])?.rows.find(r=>r.id===row.id)??row;
        const history=key==='remark'?contractHistoryDate(latest.remark):'',next=history?historyContractRemark(history,value):value.trim();
        if(next!==latest[key]){
          await contractWrite('/api/m11/fields',{id:latest.id,fields:{[key]:next}});
          written=true;await refresh();
          if(key==='arch')announce(`存档状态已更新为「${next}」。`);
        }
        if(inlineDraftRef.current[name]===draft){
          delete inlineDraftRef.current[name];
          if (!Object.keys(inlineDraftRef.current).length) setInlineDirty(false);
        }
        return 'saved';
      }catch(failure){
        if (!written && !uncertainWrite(failure)) {
          const reason = failure instanceof Error ? failure.message : '保存失败，请重试。';
          if (draft) markDraft(reason);
          else setError(reason);
          return 'rejected';
        }
        fieldScope.current.uncertain = true;
        setUncertain(true);
        setError(`${written?'登记已保存，列表重读失败。':'登记结果待核实。'}${failure instanceof Error?failure.message:'请重读核对。'}勿重复操作。`);
        markDraft('保存结果曾待核实，请对照重读结果后重试或取消。');
        return 'pause';
      }
    },interrupt);
    const submission = {value, result};
    submissions.current.set(name, submission);
    void result.then(() => {
      if (submissions.current.get(name) !== submission) return;
      submissions.current.delete(name);
      refreshInlineCell(String(row.id), key);
    });
    return result;
  }
  const readUnavailable=(active&&blocked)||!me||query.isPending||query.isError||!projects.data||projects.isError;
  const inlineDisabled=readUnavailable||busy&&!fieldQueue.running;
  const actionDisabled=readUnavailable||uncertain;
  const paymentMethodsKey=JSON.stringify(query.data?.payment_methods??[]);
  const nextArch=(arch:string)=>!arch||arch==='未存档'?'资产处':arch==='资产处'?'已存档':'未存档';
  const advancing=useRef(false);
  async function advance(row:ContractRow) {
    if(blocked||!active||actionDisabled||advancing.current)return;
    advancing.current=true;
    try{
      const draft=inlineDraftRef.current[`${row.id}:arch_no`];
      if(draft&&!await saveField(row,'arch_no',draft.value))return;
      const latest=client.getQueryData<{rows:ContractRow[]}>(['contracts'])?.rows.find(r=>r.id===row.id)??row;
      await saveField(latest,'arch',nextArch(latest.arch));
    }finally{advancing.current=false;}
  }
  const inlineControl=useRef<InlineControl>(null!);
  inlineControl.current={disabled:inlineDisabled,uncertain,error,methods:query.data?.payment_methods??[],get drafts(){return inlineDraftRef.current;},
    saving: key => submissions.current.has(key), change:changeInline,update:updateInline,save:saveField,next:nextArchiveNo};
  const painted = useRef({inlineDisabled, uncertain, actionDisabled, paymentMethodsKey, rows, picked});
  useEffect(() => {
    const api = grid.current;
    if (!active || !api || api.isDestroyed()) return;
    const before = painted.current;
    painted.current = {inlineDisabled, uncertain, actionDisabled, paymentMethodsKey, rows, picked};
    const columns = new Set<string>();
    if (inlineDisabled !== before.inlineDisabled || uncertain !== before.uncertain) for (const key of inlineKeys) columns.add(key);
    if (paymentMethodsKey !== before.paymentMethodsKey) columns.add('payment_method');
    if (rows !== before.rows) columns.add('arch_no');
    if (actionDisabled !== before.actionDisabled) columns.add('actions');
    if (columns.size) api.refreshCells({force:true, columns:[...columns]});
    if (picked !== before.picked) {
      const rowNodes = api.getRenderedNodes().filter(({data: row}) => row && picked.has(row.id) !== before.picked.has(row.id));
      if (rowNodes.length) api.refreshCells({force:true, columns:['select'], rowNodes});
    }
  }, [active, inlineDisabled, uncertain, actionDisabled, paymentMethodsKey, rows, picked]);
  const state=useRef({unavailable,actionDisabled,picked,shown,tag,advance});state.current={unavailable,actionDisabled,picked,shown,tag,advance};
  const visibleCount = shown.length;
  const selectedVisible = selectedCount - hidden;
  const selection=useMemo<ContractSelection>(()=>({visibleCount,selectedVisible,pending:searchBusy,chooseAll:checked=>setPicked(old=>{const next=new Set(old);for(const row of state.current.shown){if(checked)next.add(row.id);else next.delete(row.id);}return next;})}),[visibleCount,selectedVisible,searchBusy]);
  const scale=Number(me?.ui_scale_css??1);
  const widthTotals = useMemo(() => contractTotalSamples(rows), [rows]);
  const widths = useGridWidths('contracts', root, scale, active && !blocked,
    { content: { rows, totals: widthTotals, readableTextWidth: 205, retainBy: contractRowId, retainWidthScope: trade ? 'with-trade' : 'without-trade' } });
  const selectionColumn=useMemo<ColDef<ContractRow>>(()=>({
    colId:'select',headerName:'选择',...fixedWidth(28,scale),sortable:false,pinned:'left',lockPosition:'left',lockVisible:true,headerComponent:ContractSelectionHeader,
    cellRenderer:contractCell((gui, {data: row, node}) => {
      if (!row || node.rowPinned) return;
      const target = cellElement(gui, 'label');
      target.className = 'contract-row-select';
      syncNativeCheckbox(cellElement(target, 'input'), {
        ariaLabel: `选择合同${contractLabel(row)}`,
        checked: state.current.picked.has(row.id),
        onChange: checked => setPicked(old => {
          const next = new Set(old);
          if (checked) next.add(row.id);
          else next.delete(row.id);
          return next;
        }),
      });
    }),
  }),[scale]);
  const contractColumns=useMemo<ColDef<ContractRow>[]>(()=>[
    selectionColumn,
    ...(query.data?.columns??[]).filter(c=>c.key!=='ops').map(c=>{
      const numeric=isContractAmount(c.key);
      const subtable = amountSubtables.get(c.key);
      const editKey = inlineKeys.find(key => key === c.key);
      const header=c.key==='tag'?'纳入状态':c.label.replace('（自动）','');
      const projectName = (row: ContractRow) => projectNames.get(row.project_key) || (projects.isPending ? '项目读取中…' : '项目未匹配');
      const sizing = contractColumnWidth(c.key, { subtable: Boolean(subtable), projectName,
        archiveHint: row => archiveNoHint(inlineControl.current.next(row)), methods: query.data?.payment_methods ?? [] });
      const column: ColDef<ContractRow> = {
        field:c.key as keyof ContractRow,hide:!trade&&['trade_co','trade_contract_amt','trade_inv_sum'].includes(c.key),
        headerName:header,...sizing,cellClass:numeric?'money':sizing.context.columnContent.kind==='bounded'?'contract-identifier':'',
        ...(['project_seq','date','material'].includes(c.key)?{pinned:'left' as const}:{}),
        ...(numeric ? {comparator:(a:string|null,b:string|null)=>compareAmounts(a??'0',b??'0')} : {}),
      };
      if (editKey === 'payment_method') return {...column, cellRenderer: ContractPaymentMethod, cellRendererParams: {control: () => inlineControl.current}};
      if (editKey) return {...column, cellRenderer: ContractTextCell,
        headerComponentParams: {innerHeaderComponent: ContractEditableHeader},
        cellRendererParams: {field:editKey, control: () => inlineControl.current},
        ...(editKey === 'remark' && {onCellDoubleClicked: ({data: row, node}: CellDoubleClickedEvent<ContractRow>) => {
          const editor = inlineControl.current;
          if (row && !node.rowPinned && !editor.disabled && !editor.uncertain) {
            openRemark(row, editor.drafts[`${row.id}:remark`]?.value ?? contractRemarkText(row.remark));
          }
        }}),
      };
      if (subtable) return {...column, cellRenderer: contractCell((gui, {data: row, node, value}) => {
        if (!row) return;
        const wrapper = cellElement(gui, 'div');
        wrapper.className = 'contract-amount-action';
        cellElement(wrapper, 'span').textContent = money(String(value ?? '0'));
        if (node.rowPinned || (subtable.kind === 'trade' && !row.trade_co)) {
          wrapper.children[1]?.remove();
          return;
        }
        syncNativeButton(cellElement(wrapper, 'button', 1), {
          text:'子表', small:true, ariaLabel:`${contractLabel(row)} ${subtable.label}子表`,
          onClick: () => setSubtable({row, kind: subtable.kind}),
        });
      })};
      if (c.key === 'material') return {...column, cellRenderer: contractCell((gui, {data: row, node}) => {
        if (!row || node.rowPinned) {gui.textContent = node.rowPinned ? '合计' : '';return;}
        const object = cellElement(gui, 'div');
        object.className = 'contract-object';
        const material = row.material || '材料名未填';
        const button = syncNativeButton(cellElement(object, 'button'), {
          text:material, small:true, ariaLabel:`编辑材料名：${material}`, onClick: () => openEditor(row, true),
        });
        if (button.firstElementChild instanceof HTMLSpanElement) syncEllipsisSpan(button.firstElementChild, {text: material});
        syncEllipsisSpan(cellElement(cellElement(object, 'small', 1), 'span'), {text:projectName(row)});
      })};
      if (c.key === 'tag' || c.key === 'arch' || c.key === 'approve_status') return {...column, cellRenderer: contractCell((gui, {data: row, node, value}) => {
        if (!row || node.rowPinned) return;
        const label = cellElement(gui, 'span');
        if (c.key === 'approve_status' && row.approve_status === null) {
          label.className = 'muted';
          label.textContent = '—';
          return;
        }
        const tone = c.key === 'tag' ? (row.tag === '纳入台账' ? 'positive' : 'neutral')
          : c.key === 'arch' ? (row.arch === '已存档' ? 'positive' : row.arch === '资产处' ? 'pending' : 'neutral')
          : row.approve_status === '已审批' ? 'positive' : 'pending';
        syncStatusTag(label, {text:String(value || '未存档'), className:`status-${tone}`});
      })};
      if (c.key === 'contract_no') return {...column, cellRenderer: contractCell((gui, {data: row, node, value}) => {
        if (node.rowPinned) { gui.textContent = ''; return; }
        syncEllipsisSpan(cellElement(gui, 'span'), {text: String(value ?? '')});
        if (row?.missing_in_i8) {
          const badge = cellElement(gui, 'span', 1);
          badge.className = 'status-tag status-pending contract-missing-tag';
          badge.textContent = 'i8已消失';
          badge.title = '该合同在最近一次 i8 抓取中已消失，数据已保留，请核对';
        } else {
          gui.children[1]?.remove();
        }
      })};
      if (c.key === 'supplier' || c.key === 'trade_co') return {...column, cellRenderer: contractCell((gui, {node, value}) => {
        if (!node.rowPinned) syncEllipsisSpan(cellElement(gui, 'span'), {text:String(value ?? '')});
      })};
      return {...column, valueFormatter: ({node, value}: ValueFormatterParams<ContractRow>) => numeric
        ? (node?.rowPinned ? money(String(value ?? '0')) : value === null ? '未确定' : money(String(value)))
        : (node?.rowPinned ? '' : String(value ?? ''))};
    }),
    {colId:'actions',headerName:'操作',...contentColumn('bounded', undefined, measure => measure.buttons(['不纳入','推进存档'], { gap: 0 }) + 4),sortable:false,
      cellRenderer:contractCell((gui, {data: row, node}) => {
        if (!row || node.rowPinned) return;
        const actions = cellElement(gui, 'div');
        actions.className = 'contract-row-actions';
        const included = row.tag === '纳入台账', disabled = state.current.actionDisabled;
        syncNativeButton(cellElement(actions, 'button'), {
          text:included ? '不纳入' : '纳入', small:true, disabled,
          onClick: () => {void state.current.tag([row.id], included ? '不纳入' : '纳入台账');},
        });
        syncNativeButton(cellElement(actions, 'button', 1), {
          text:'推进存档', small:true, disabled, title:`存档状态将更新为「${nextArch(row.arch)}」`,
          onClick: () => {void state.current.advance(row);},
        });
      })}
  ],[query.data?.columns,query.data?.payment_methods,trade,projectNames,projects.isPending,selectionColumn,compareAmounts]);
  const columnSettings=useGridColumnSettings<ContractRow>('contracts',contractColumns,{savedWidths:widths.savedWidths});
  const retainedColumns=useRetainedGridColumns(contractColumns,root,widths.layoutKey);
  const activeWidths=useMemo(()=>widths.columns(retainedColumns),[retainedColumns,widths.columns]);
  const widthColumns=useMemo(()=>columnSettings.applyColumns(activeWidths,scale,widths.savedWidths),[columnSettings.applyColumns,activeWidths,scale,widths.savedWidths]);
  const {busy:subBusy,uncertain:subUncertain,dirty:subDirty}=subtables.summary;
  const exportUnavailable=blocked||!active?'当前页面暂不可操作。':!me?'请先登录。':busy||subBusy?'合同正在保存，请稍候。':uncertain||subUncertain?'合同操作结果待核实，请先重读。':subDirty?'合同子表有未保存输入，请先处理。':query.isPending||query.isFetching||projects.isPending||projects.isFetching?'正在读取合同及项目，请稍候。':query.isError||projects.isError?'合同或项目读取失败，请先重读。':inlineDirty?'请先保存收发登记输入。':Object.keys(editors).length||tool||subtable||remarkEditor?'请先处理并关闭合同窗口。':'';
  function exportIds(){if(!grid.current)throw new Error('合同列表尚未准备好，请稍候。');const ids:number[]=[];grid.current.forEachNodeAfterFilterAndSort(node=>{if(node.data&&!node.rowPinned)ids.push(node.data.id);});return ids;}
  const readState=readPhase(query);
  const placeheld=readState==='idle'||readState==='reading'||readState==='error';
  const pageState=useRef({blocked,active,editorId});pageState.current={blocked,active,editorId};
  function created(id:number){if(pageState.current.blocked||!pageState.current.active||pageState.current.editorId!=='new')return;setFilters({...initialFilters(),tag:''});setSearch('');pendingFocus.current=id;const row=client.getQueryData<{rows:ContractRow[]}>(['contracts'])?.rows.find(r=>r.id===id);closeEditor('new');if(row){grid.current?.ensureNodeVisible(node=>node.data?.id===id,'middle');if(contractHistoryDate(row.remark))setSubtable({row,kind:'supplier'});}}
  return <section className="wb-surface contracts-page page-shell page-shell--fill" data-page-layout="fill" aria-labelledby="page-title" data-page-chrome>
    <div className="wb-toolbar contract-toolbar">
      <h2>集采台账，合同主表</h2>
      <div className="contract-chrome-actions wb-toolbar-actions">
        <Button htmlType="button" onClick={()=>{if(trade)grid.current?.applyColumnState({state:['trade_co','trade_contract_amt','trade_inv_sum'].map(colId=>({colId,sort:null}))});setTrade(old=>!old);}}>{trade?'隐藏':'显示'}贸易公司列</Button>
        <Button htmlType="button" disabled={unavailable} onClick={()=>setTool('fetch')}>抓取采购合同信息</Button>
        <ContractExports owner={me?`${me.id}:${me.account}`:'anonymous'} projects={projectRows} project={filters.projects.length===1?filters.projects[0]!:0} getIds={exportIds} scope={JSON.stringify([filters,searchInput.value,sort,query.dataUpdatedAt,projects.dataUpdatedAt])} searchBusy={searchBusy} unavailable={exportUnavailable} paused={blocked||!active}/>
        <Button htmlType="button" type="primary" disabled={unavailable} onClick={()=>openEditor(null)}>手工新增合同</Button>
      </div>
    </div>
    <div className="wb-toolbar wb-toolbar--compact jc-bulk-selection"><span className="contract-selection-count">已勾选 {selectedCount} 行{hidden>0?`（列表外 ${hidden} 行）`:''}</span>{picked.size>0&&<Button htmlType="button" size="small" onClick={()=>setPicked(new Set())}>清空勾选</Button>}<div>{(query.data?.tags??[]).map(value=><Button htmlType="button" key={value} disabled={unavailable||searchBusy||!picked.size||hidden>0} title={hidden?'请先清空搜索或调整筛选核对勾选范围':''} onClick={()=>void tag([...picked],value)}>批量{value}</Button>)}</div></div>
    <div className="wb-toolbar contract-filters">
      <label className="contract-project-field">项目<ProjectPicker projects={projectRows} selected={filters.projects} multiple label="合同筛选项目" emptyLabel="全部项目" disabled={blocked||projects.isPending} pick={ids=>setFilters(old=>({...old,projects:ids}))}/></label>
      <label>纳入状态<Select aria-label="纳入状态" value={filters.tag} options={['',...(query.data?.tags??[])].map(value=>({value,label:value||'全部'}))} onChange={tag=>setFilters(old=>({...old,tag}))}/></label>
      <label>审批状态<Select aria-label="审批状态" value={filters.approval} options={approvalOptions} onChange={approval=>setFilters(old=>({...old,approval}))}/></label>
      <label>存档情况<Select aria-label="合同存档筛选" value={filters.arch} options={['','未存档','资产处','已存档'].map(value=>({value,label:value||'全部'}))} onChange={arch=>setFilters(old=>({...old,arch}))}/></label>
      <label className="contract-search-field">搜索<Input aria-label="搜索" placeholder="搜索各列内容" allowClear {...searchInput}/></label>
      <Button htmlType="button" disabled={blocked||!active} onClick={()=>setTool('party')}>甲方单位分类</Button>
      <Button htmlType="button" onClick={()=>{setFilters(initialFilters());setSearch('');}}>重置</Button>
      <span className="contract-filter-count">已勾选 <b>{selectedCount}</b> 行 · {placeheld ? (readState==='reading'?'正在读取…':'尚未读取') : searchBusy ? '正在筛选…' : <>显示 <b>{shown.length}</b> 条</>}</span>
    </div>
    {missingCount > 0 && <p className="contract-missing-alert" role="alert">
      <span>当前有 {missingCount} 份集采合同在最近一次 i8 抓取中已消失（可能已在 i8 删除或改期），数据已保留未删除，请尽快核对。</span>
      <Button htmlType="button" size="small" onClick={() => {
        setFilters({ ...initialFilters(), tag: '', onlyMissing: !onlyMissing });
        setSearch('');
      }}>{onlyMissing ? '显示全部合同' : '只看 i8 已消失'}</Button>
    </p>}
    {error&&<p className="notice" role="alert">{error}<Button htmlType="button" onClick={()=>void reread()}>重读核对</Button></p>}
    <ReadStatusLane phase={readState} announce="正在读取集采合同…" className="contract-read-status">
      {(readState==='error'||readState==='stale')&&<ReadFailure read={query} retained="合同更新失败，保留上次结果。"/>}
      {projects.isError&&<ReadFailure read={projects} label="项目清单"/>}
    </ReadStatusLane>
    {editors.new&&<ContractEditor key="new" inline subtables={subtables} contracts={rows} created={created} row={null} me={me} projects={projectRows} methods={query.data?.payment_methods??[]} blocked={blocked||!active||editorId!=='new'} close={()=>closeEditor('new')} refresh={refresh} announce={announce}/>}
    {placeheld?<div className="contracts-grid page-fill-stage contract-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={8} quiet={readState==='error'}/></div>:<ContractSelectionContext.Provider value={selection}><div className="contracts-grid page-fill-stage grid-single-line grid-has-col-settings" aria-busy={searchBusy} ref={root}><AgGridReact<ContractRow> theme={gridTheme} rowBuffer={10} rowData={shown} columnDefs={widthColumns} defaultColDef={defaultColumn} autoSizeStrategy={widths.strategy} getRowId={p=>String(p.data.id)} rowClassRules={{'contract-row-missing':p=>Boolean(p.data?.missing_in_i8)}} pinnedBottomRowData={totalRow} rowHeight={pageGridGeometry(scale).rowHeight} headerHeight={pageGridGeometry(scale).headerHeight} suppressCellFocus={false} suppressScrollOnNewData suppressColumnVirtualisation onSortChanged={e=>setSort(JSON.stringify(e.api.getColumnState().filter(c=>c.sort).map(c=>[c.colId,c.sort,c.sortIndex])))} onGridReady={e=>{grid.current=e.api;widths.attach(e.api);columnSettings.attach(e.api);}} onRowDataUpdated={e=>{if(pendingFocus.current){const id=pendingFocus.current;pendingFocus.current=0;e.api.ensureNodeVisible(node=>node.data?.id===id,'middle');const target=e.api.getRowNode(String(id));if(target?.rowIndex!=null)e.api.setFocusedCell(target.rowIndex,'material');}}} overlayNoRowsTemplate="没有符合条件的合同，可调整筛选。"/><GridColumnSettingsTrigger rootRef={root} settings={columnSettings} widths={widths} /></div></ContractSelectionContext.Provider>}
    <AnimatePresence initial={false}>{Object.entries(editors).filter(([key])=>key!=='new').map(([key,editor])=><ContractEditor key={`${key}:${editor.presenceId}`} materialOnly={editor.materialOnly} nextArchiveNo={editor.row ? nextArchiveNo(editor.row) : '1'} subtables={subtables} contracts={rows} created={created} row={editor.row} me={me} projects={projectRows} methods={query.data?.payment_methods??[]} blocked={blocked||!active||editorId!==key} close={()=>closeEditor(key)} refresh={refresh} announce={announce}/>)}</AnimatePresence>
    <DialogPresence>{subtable&&<ContractSubtableDialog row={subtable.row} kind={subtable.kind} contracts={rows} workspace={subtables} paused={blocked||!active} writable={!unavailable} close={()=>setSubtable(null)}/>}</DialogPresence>
    <DialogPresence>{remarkEditor&&<ContractRemarkEditor key={remarkEditor.row.id} row={remarkEditor.row} initial={remarkEditor.initial} busy={busy} disabled={blocked||!me||uncertain||query.isPending||query.isError} paused={blocked||!active} error={inlineDraftRef.current[`${remarkEditor.row.id}:remark`]?.error || error} save={value=>{changeInline(`${remarkEditor.row.id}:remark`,{value,error:''});return saveField(remarkEditor.row,'remark',value);}} close={()=>setRemarkEditor(null)}/>}</DialogPresence>
    <DialogPresence>{tool==='fetch'&&<ContractFetch initialSince={query.data?.fetch_default_since ?? ''} me={me} blocked={blocked||!active} close={()=>setTool(null)} refresh={refresh}/>}</DialogPresence>
    <DialogPresence>{tool==='party'&&<ContractSettings me={me} blocked={blocked||!active} close={()=>setTool(null)} refresh={refresh}/>}</DialogPresence>
  </section>;
}
