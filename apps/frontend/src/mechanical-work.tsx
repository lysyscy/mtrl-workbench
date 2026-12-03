import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { App, Button, Checkbox, Input, Segmented } from 'antd';
import { requestJson } from './api';
import type { Identity } from './api';
import { BoundedGrid } from './bounded-grid';
import { numberColumnWidth } from './grid';
import { layoutCallback } from './grid-layout-callback';
import { useHistoryGuard } from './history';
import { I8FetchActions, I8FetchStatus, useI8FetchAction } from './i8-fetch';
import { detailSum, historyInitialization, internalAmount, mechanicalMoney as money, readI8Preview, readWorkResult } from './mechanical-api';
import type { Discovery, HistoryBase, HistoryBaseDraft, I8Preview, ReconciliationMode, ReconciliationState } from './mechanical-api';
import { MechanicalDialog } from './mechanical-details';
import { DiscoveryEvidence, DiscoveryList } from './mechanical-discoveries';
import type { DiscoveryFilter } from './mechanical-discoveries';
import { MonthPicker, ReconField, RequiredMark, useReconValidation, validMonth } from './mechanical-fields';
import type { WorkWrite } from './mechanical-months';
import { ProjectDesk, ProjectQueue } from './mechanical-project-desk';
import type { ConfirmDraftChange, QueueScope } from './mechanical-project-desk';
import { countPendingByMode, projectRelationTier, sourceTotals } from './mechanical-work-model';
import { body } from './notices-api';
import { randomUUID } from './random-id';
import { DialogPresence } from './workspace-motion';

type Dialog = 'fetch' | 'history' | 'initialize' | 'sources' | 'queue' | 'discovery';
const dialogLayouts = { fetch:'pane', history:'pane', initialize:'scroll-body', sources:'pane', queue:'scroll-body', discovery:'scroll-body' } as const;
const dialogClasses: Record<Dialog, string> = {
  fetch:'mechanical-i8-dialog', history:'mechanical-i6-dialog', initialize:'mechanical-history-base-dialog',
  sources:'mechanical-sources-dialog', queue:'mechanical-queue-dialog', discovery:'mechanical-note-dialog',
};
const initialHistory: HistoryBaseDraft = { base_month:'', zero:'', monthly:'', internal:'', i6:'', note:'' };
const historyAmounts = [['zero','零租累计（元）'],['monthly','包月累计（元）'],['internal','租赁公司内租累计（元）'],['i6','固定i6（元）']] as const;
const nonnegativeError = '请输入非负金额，最多两位小数（明确为零请填 0）';

const AdoptionSelection = createContext<{ selected: string[]; disabled: boolean; label: (warehouse: string) => string; toggle: (warehouse: string, checked: boolean) => void }>(null!);
function AdoptionCheckbox({data: project}: {data: I8Preview['projects'][number]}) {
  const controls = useContext(AdoptionSelection);
  return <Checkbox aria-label={'采用'+controls.label(project.warehouse)} checked={controls.selected.includes(project.warehouse)}
    disabled={!project.complete || controls.disabled} onChange={e => controls.toggle(project.warehouse, e.target.checked)}/>;
}

function change(before: string | null | undefined, after: string | null | undefined, complete: boolean) {
  if (!complete || after == null) return '待核实';
  if (before == null) return '首次取得';
  const difference = detailSum([after, before.startsWith('-') ? before.slice(1) : '-'+before]);
  return difference === '0.00' ? '未变化' : `${difference?.startsWith('-') ? '' : '+'}${money(difference)}`;
}

export function MechanicalWork({me, data, warehouses, label, writable, busy, paused, operate, refresh, needsRead, added, onDraftDirty, confirmDraftChange, draftVersion}: {
  me: Identity | null; data: ReconciliationState; warehouses: string[]; label: (warehouse: string) => string; writable: boolean; busy: boolean; paused: boolean;
  operate: (action: () => Promise<void>) => Promise<void>; refresh: () => Promise<boolean>; needsRead: boolean; added: (warehouse: string) => void;
  onDraftDirty: (dirty: boolean) => void; confirmDraftChange: ConfirmDraftChange; draftVersion: number;
}) {
  const { message: toast } = App.useApp();
  const [mode, setMode] = useState<ReconciliationMode>('report');
  const [scope, setScope] = useState<QueueScope>('shown');
  const [query, setQuery] = useState(''), [current, setCurrent] = useState('');
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [warehouse, setWarehouse] = useState('');
  const [preview, setPreview] = useState<I8Preview | null>(null);
  const [changedOnly, setChangedOnly] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [allowReduction, setAllowReduction] = useState(false), [reason, setReason] = useState('');
  const [discovery, setDiscovery] = useState<Discovery | null>(null), [note, setNote] = useState('');
  const [discoveryFilter, setDiscoveryFilter] = useState<DiscoveryFilter>({ query:'', view:'project', expanded:[] });
  const [historyBase, setHistoryBase] = useState<HistoryBase | null>(null);
  const [historyDraft, setHistoryDraft] = useState(initialHistory);
  const historyDirty = dialog === 'initialize' && Object.values(historyDraft).some(Boolean);
  const [feedback, setFeedback] = useState('');
  const [working, setWorking] = useState(false);
  const lock = useRef(false), mounted = useRef(true);
  const scopeKey = JSON.stringify(warehouses), currentScope = useRef(scopeKey);
  currentScope.current = scopeKey;
  const fetchRefreshed = useRef(false);
  const fetchAction = useI8FetchAction({ me, paused, source:'mechanical', scopeKey, refresh: async () => {
    fetchRefreshed.current = await refresh();
    if (!fetchRefreshed.current) throw new Error('未能重读机械费核对数据。');
  }});
  const blocked = busy || working || fetchAction.busy;
  const fetchBlocked = !writable || blocked || fetchAction.unavailable;
  function closeFetch() { fetchAction.cancelWaiting(); fetchAction.cancelKick(); setDialog(null); }
  useHistoryGuard('mechanical-history-base', () => working ? '机械费正在保存，请稍候。' : historyDirty ? '请先处理累计起点未保存的修改。' : '');
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    setDialog(previous => previous === 'fetch' ? null : previous);
    setPreview(null); setSelected([]);
  }, [scopeKey]);

  const findings = data.discoveries.filter(d => d.status === 'pending');
  const ordered = scope === 'all' ? data.projects : warehouses.flatMap(wh => data.projects.filter(p => p.warehouse === wh));
  const ranked = ordered.map(project => ({ project, tier: projectRelationTier(data, project, mode) })).sort((a, b) => a.tier - b.tier).map(row => row.project);
  const visible = ranked.filter(p => (p.name+' '+p.warehouse).toLowerCase().includes(query.trim().toLowerCase()));
  const project = ranked.find(p => p.warehouse === current) ?? ranked[0];
  const activeWarehouse = project?.warehouse;
  useEffect(() => { if (activeWarehouse) setCurrent(activeWarehouse); }, [activeWarehouse]);
  function choose(wh: string, closeQueue = false) {
    const changeProject = () => { setCurrent(wh); setFeedback(''); if (closeQueue) setDialog(null); };
    if (wh === activeWarehouse) changeProject();
    else confirmDraftChange(changeProject);
  }
  function open(next: Dialog, wh = '') {
    if (blocked) return;
    setFeedback(''); setWarehouse(wh); setDialog(next);
  }
  const historyValidation = useReconValidation({
    base_month: !validMonth(historyDraft.base_month) ? '请选择累计截止月' : undefined,
    zero: internalAmount(historyDraft.zero) === null ? nonnegativeError : undefined,
    monthly: internalAmount(historyDraft.monthly) === null ? nonnegativeError : undefined,
    internal: internalAmount(historyDraft.internal) === null ? nonnegativeError : undefined,
    i6: internalAmount(historyDraft.i6) === null ? nonnegativeError : undefined,
    note: !historyDraft.note.trim() ? '请填写来源说明' : undefined,
  });
  function initialize(wh: string) {
    const base = data.history_bases.find(item => item.warehouse === wh && item.can_initialize);
    if (!base || !writable || blocked) return;
    setHistoryBase(base); setHistoryDraft(initialHistory); historyValidation.reset(); open('initialize', wh);
  }
  const discoveryValidation = useReconValidation({ note: !note.trim() ? '请填写核实说明' : undefined });
  function review(d: Discovery) {
    setDiscovery(d); setNote(d.note || ''); discoveryValidation.reset(); open('discovery', d.warehouse);
  }

  async function post(action: string, payload: Record<string, unknown>) {
    readWorkResult(await requestJson('/api/m06/workbench/'+action, { method:'POST', ...body(payload) }), action, payload);
  }
  async function commit(action: () => Promise<unknown>, message: string, after?: () => void) {
    if (!writable || blocked || lock.current) return;
    lock.current = true; setWorking(true);
    const scope = scopeKey;
    try {
      await operate(async () => {
        setFeedback('');
        try {
          await action();
          if (!mounted.current || currentScope.current !== scope) { await refresh(); return; }
          after?.();
          void toast.success(message);
          if (!await refresh() && mounted.current) setFeedback(message+' 重新读取失败，请先重新读取。');
        } catch (error) {
          await refresh();
          if (mounted.current && currentScope.current === scope) setFeedback(error instanceof Error ? error.message : '操作未完成，请重新核对后再试。');
        }
      });
    } finally {
      lock.current = false;
      if (mounted.current) setWorking(false);
    }
  }
  const write: WorkWrite = (action, payload, message, after) => { void commit(() => post(action, payload), message, after); };
  const reductionValidation = useReconValidation({
    checked: !allowReduction ? '请先勾选已核实查询范围及单据减少' : undefined,
    reason: !reason.trim() ? '请填写减少采用依据' : undefined,
  });
  async function fetchPreview(wh = '') {
    if (!writable || blocked || fetchAction.kickMessage || lock.current) return;
    const scope = scopeKey;
    open('fetch', wh);
    setPreview(null); setChangedOnly(false); setSelected([]); setAllowReduction(false); setReason(''); reductionValidation.reset();
    if (fetchAction.unavailable) return;
    if (fetchAction.pending) fetchAction.acknowledge();
    fetchRefreshed.current = false;
    await fetchAction.run({
      path:'/api/m06/workbench/i8-fetch', payload:{ request_id:randomUUID() }, parse:readI8Preview, operate,
      onSuccess: result => {
        if (!fetchRefreshed.current || !mounted.current || currentScope.current !== scope) return;
        setPreview(result); setSelected(result.projects.filter(p => p.complete && (!wh || p.warehouse === wh)).map(p => p.warehouse));
      },
    });
  }

  const reduction = preview?.projects.some(p => selected.includes(p.warehouse) && p.reduction) ?? false;
  const allProjects = preview?.projects ?? [];
  const changedProjects = allProjects.filter(p => p.changed);
  const reviewProjects = changedOnly ? changedProjects : allProjects;
  const scale = Number(me?.ui_scale_css) || 1;
  const historyRows = data.relations.filter(r => r.relation === 'report');
  const fetchStatus = <><I8FetchStatus action={fetchAction} me={me} alwaysShowMode={dialog === 'fetch'}/>
    {fetchAction.pending && !fetchAction.busy && <p className="notice" role="alert">本次预览结果未确认，尚未自动采用。可点击抓取重新获取预览，再选择需要采用的项目。</p>}</>;
  const feedbackView = feedback || needsRead ? <div className="notice recon-feedback" role="alert">
    <span>{feedback || '保存后需要重新读取。'}</span>
    {needsRead && <Button size="small" disabled={blocked} onClick={() => void refresh().then(ok => { if (ok) setFeedback(''); })}>重新读取</Button>}
    {feedback && <Button size="small" onClick={() => setFeedback('')}>关闭提示</Button>}
  </div> : null;
  const queueProps = {
    data, projects:visible, current:activeWarehouse ?? '', mode, disabled:blocked, scope, query, onQuery:setQuery,
    onScope: (next: QueueScope) => confirmDraftChange(() => { setScope(next); setFeedback(''); }),
  };
  const modeOptions = ([['report','报表核对'], ['internal','i8 内部核对']] as const).map(([value, name]) => {
    const { actionable } = countPendingByMode(data, ordered, value);
    return { value, label:<span className="recon-mode-option">{name}<span className="status-tag status-neutral" aria-label={`待处理 ${actionable} 个项目`}>{actionable}</span></span> };
  });
  const titles: Record<Dialog, string> = {
    fetch:warehouse ? '更新本项目i8累计' : '抓取 i8，累计变化核对',
    history:'i6历史数据', initialize:'补齐累计起点，'+label(warehouse), queue:'切换项目', sources:'来源发现',
    discovery:'取数变化，'+(discovery?.warehouse ? label(discovery.warehouse) : discovery?.projectName || discovery?.projectId || '归属待确认'),
  };
  const cutoffField = historyValidation.field('base_month'), historyNote = historyValidation.field('note');
  const reviewNote = discoveryValidation.field('note');
  const reductionCheck = reductionValidation.field('checked'), reductionReason = reductionValidation.field('reason');
  const historyForm = cutoffField.input.id+'-form', discoveryForm = reviewNote.input.id+'-form';

  return <div className="mechanical-work">
    <div className="recon-toolbar">
      <Segmented<ReconciliationMode> aria-label="核对关系" value={mode} disabled={blocked}
        onChange={next => confirmDraftChange(() => { setMode(next); setFeedback(''); })} options={modeOptions}/>
      <div className="recon-toolbar-end">
        <Button disabled={blocked} onClick={() => open('sources')}>来源发现（{findings.length}）</Button>
        <Button disabled={blocked} onClick={() => open('history')}>i6历史数据</Button>
        <Button disabled={!writable || blocked} onClick={() => void fetchPreview()}>抓取 i8</Button>
      </div>
    </div>
    {dialog !== 'fetch' && (fetchAction.pending || fetchAction.refreshError || fetchAction.storageError || fetchAction.revocationNotice) && fetchStatus}
    <div className="recon-shell">
      <aside aria-label="项目队列"><ProjectQueue {...queueProps} choose={choose}/></aside>
      <div className="recon-main">
        <Button className="recon-choose" disabled={blocked} onClick={() => open('queue')}>切换项目（{visible.length}）</Button>
        {project ? <ProjectDesk key={JSON.stringify([project.warehouse, scope, mode, draftVersion])} data={data} project={project} mode={mode}
          disabled={!writable || blocked} write={write} initialize={() => initialize(project.warehouse)}
          fetch={() => void fetchPreview(project.warehouse)} fetchBlocked={!writable || blocked} feedback={!dialog && feedbackView}
          onDraftDirty={onDraftDirty} confirmDraftChange={confirmDraftChange}/>
          : <>{!dialog && feedbackView}<p className="recon-empty">请选择项目或调整搜索范围。</p></>}
      </div>
    </div>
    <DialogPresence>{dialog && <MechanicalDialog key={dialog} layout={dialogLayouts[dialog]} className={dialogClasses[dialog]} title={titles[dialog]}
      busy={blocked} dirty={historyDirty} paused={paused} close={dialog === 'fetch' ? closeFetch : () => setDialog(null)}
      footer={dialog === 'history' || dialog === 'sources' ? requestClose => <Button disabled={blocked} onClick={requestClose}>关闭</Button> : undefined}>
      {requestClose => <>
        {dialog === 'fetch' && (!preview ? <>
          {fetchStatus}
          {feedbackView}
          {fetchAction.kickMessage
            ? <I8FetchActions action={fetchAction} close={closeFetch} canRun={!fetchBlocked} onRun={() => void fetchPreview(warehouse)}/>
            : <>{!blocked && !fetchAction.waiting && <p>本次未取得可采用的预览。</p>}
              <div className="dialog-actions"><Button disabled={blocked} onClick={closeFetch}>关闭</Button>{fetchAction.waiting
                ? <Button onClick={fetchAction.cancelWaiting}>取消等待</Button>
                : !blocked && <Button disabled={fetchBlocked} onClick={() => void fetchPreview(warehouse)}>重新获取预览</Button>}</div></>}
        </> : <>
          <p>已读取班组使用 {preview.counts.usage} 条、项目结算 {preview.counts.project} 条、班组审批 {preview.counts.team} 条。确认只更新勾选项目。</p>
          <div className="recon-adoption-filters">
            <Segmented<'all' | 'changed'> aria-label="筛选采用预览" value={changedOnly ? 'changed' : 'all'} disabled={blocked}
              onChange={value => setChangedOnly(value === 'changed')} options={[
                {label:`全部（${allProjects.length}）`,value:'all'}, {label:`仅看有变化（${changedProjects.length}）`,value:'changed'},
              ]}/>
            <Button disabled={!writable || blocked || !reviewProjects.some(p => p.complete)} onClick={() => setSelected(reviewProjects.filter(p => p.complete).map(p => p.warehouse))}>全选可采用</Button>
            <Button disabled={!writable || blocked || !selected.length} onClick={() => setSelected([])}>清空选择</Button>
          </div>
          <AdoptionSelection.Provider value={{ selected, disabled:!writable || blocked, label,
            toggle:(wh, checked) => setSelected(previous => checked ? [...new Set([...previous, wh])] : previous.filter(item => item !== wh)) }}>
            <BoundedGrid fill maxHeight="48dvh" minRows={4} table="mechanical-i8-review" className="mechanical-modal-table mechanical-i8-review" label="i8累计采用预览" rows={reviewProjects} rowId={p=>p.warehouse}
              grid={{defaultColDef:{sortable:false,resizable:true,suppressMovable:true,wrapText:true,autoHeight:true,wrapHeaderText:false,autoHeaderHeight:false}}} columns={[
              {colId:'pick',headerName:'采用',minWidth:60,maxWidth:80,cellRenderer:AdoptionCheckbox},
              {colId:'project',headerName:'项目',valueGetter:layoutCallback(p=>label(p.data!.warehouse))},
              ...sourceTotals.map(([kind, name]) => ({headerName:name+'累计',children:(['old','new','delta'] as const).map((field,index)=>({colId:kind+'-'+field,headerName:['原值','本次取得','变化额'][index]!,...numberColumnWidth(reviewProjects.map(p=>field==='old'?money(p.before?.totals?.[kind]):field==='new'?money(p.totals[kind]):change(p.before?.totals?.[kind],p.totals[kind],p.complete))),cellClass:'money',valueGetter:layoutCallback((p:{data:I8Preview['projects'][number]|undefined})=>field==='old'?money(p.data!.before?.totals?.[kind]):field==='new'?money(p.data!.totals[kind]):change(p.data!.before?.totals?.[kind],p.data!.totals[kind],p.data!.complete))}))})),
              {colId:'status',headerName:'状态',minWidth:200,valueGetter:layoutCallback(p=>{const row=p.data!;return (row.source_status==='no-records'?'本次来源无记录，未按0采用':!row.complete?'来源未齐，保留旧值':row.reduction?'含减少，需核实':!row.before||!Object.keys(row.before).length?'首次发现':row.changed?'单据或金额有变化':'未变化')+(row.missing.length?'，单据减少 '+row.missing.length+' 条':'');})},
            ]}/>
          </AdoptionSelection.Provider>
          {preview.unmapped_projects.length > 0 && <p>发现 {preview.unmapped_projects.length} 个未对应档案的项目，可在“来源发现”核实。</p>}
          {reduction && <div className="mechanical-reduction-fields">
            <p className="recon-warning" role="status">所选项目含金额或单据减少。请核实查询范围及单据减少，填写减少采用依据后确认。</p>
            <div className="recon-field">
              <Checkbox id={reductionCheck.input.id} required aria-invalid={reductionCheck.input['aria-invalid']}
                aria-describedby={reductionCheck.input['aria-describedby']} onBlur={reductionCheck.input.onBlur}
                checked={allowReduction} disabled={blocked} onChange={e => setAllowReduction(e.target.checked)}>已核实查询范围及单据减少<RequiredMark/></Checkbox>
              {reductionCheck.error && <span className="recon-field-error" id={reductionCheck.input['aria-describedby']}>{reductionCheck.error}</span>}
            </div>
            <ReconField label="减少采用依据" field={reductionReason} required>
              <Input.TextArea {...reductionReason.input} required autoSize={{minRows:2,maxRows:4}} value={reason} disabled={blocked} onChange={e => setReason(e.target.value)}/>
            </ReconField>
          </div>}
          {feedbackView}
          <div className="dialog-actions">
            <span className="recon-adoption-count">已选 {selected.length} 个项目</span>
            <Button disabled={blocked} onClick={requestClose}>暂不采用</Button>
            <Button type="primary" disabled={!writable || blocked || !selected.length} onClick={() => {
              if (reduction && !reductionValidation.validate()) return;
              write('i8-confirm', { preview_id:preview.preview_id, warehouses:selected, allow_reduction:reduction && allowReduction, reduction_reason:reduction ? reason.trim() : '' },
                '已更新所选项目的i8累计。', () => { setPreview(null); setDialog(null); });
            }}>确认所选项目</Button>
          </div>
        </>)}
        {dialog === 'history' && <>
          <p>i6仅计入报表核对。退出显示名单后，历史依据仍会保留。</p>
          <BoundedGrid fill minRows={4} scale={scale} table="mechanical-i6" className="mechanical-modal-table" label="i6历史数据" rows={historyRows} rowId={row => row.warehouse} columns={[
            {colId:'project',headerName:'项目',flex:1,minWidth:Math.round(200 * scale),suppressAutoSize:true,valueGetter:layoutCallback(p => label(p.data!.warehouse))},
            {field:'i6',headerName:'固定i6（元）',...numberColumnWidth(historyRows.map(r => money(r.i6)), scale),cellClass:'money',valueFormatter:p => money(p.value)},
          ]}/>
          {feedbackView}
        </>}
        {dialog === 'initialize' && <>
          <form id={historyForm} noValidate className="dialog-body" onSubmit={e => {
            e.preventDefault();
            if (!writable || blocked || !historyValidation.validate()) return;
            const initialization = historyInitialization(historyBase ?? undefined, historyDraft);
            if (!initialization) { setFeedback('累计起点的读取依据已变化，请重新打开核对。'); return; }
            write('history-initialize', initialization, '已补齐累计起点。', () => { setHistoryDraft(initialHistory); setDialog(null); });
          }}>
            <p>填写截至该月的累计，须已包含现有月值。之后按月增量接续。未知金额请先核实，明确为零时填写 0。</p>
            <div className="mechanical-history-base-fields">
              <ReconField label="累计截止月" field={cutoffField} required>
                <MonthPicker {...cutoffField.input} label="累计截止月" aria-required value={historyDraft.base_month} disabled={blocked}
                  onChange={base_month => setHistoryDraft(previous => ({...previous, base_month}))}/>
              </ReconField>
              {historyAmounts.map(([name, label]) => {
                const field = historyValidation.field(name);
                return <ReconField key={name} label={label} field={field} required>
                  <Input {...field.input} aria-label={label} required inputMode="decimal" value={historyDraft[name]} disabled={blocked}
                    onChange={e => setHistoryDraft({...historyDraft, [name]:e.target.value})}/>
                </ReconField>;
              })}
            </div>
            <ReconField label="来源说明" field={historyNote} className="mechanical-history-base-note" required>
              <Input.TextArea {...historyNote.input} aria-label="累计起点来源说明" required autoSize={{minRows:3,maxRows:6}} value={historyDraft.note} disabled={blocked}
                onChange={e => setHistoryDraft({...historyDraft, note:e.target.value})}/>
            </ReconField>
          </form>
          {feedbackView}
          <div className="dialog-actions">
            <Button disabled={blocked} onClick={requestClose}>取消</Button>
            <Button type="primary" htmlType="submit" form={historyForm} disabled={!writable || blocked}>保存累计起点</Button>
          </div>
        </>}
        {dialog === 'queue' && <div className="dialog-body"><ProjectQueue {...queueProps} embedded choose={wh => choose(wh, true)}/></div>}
        {dialog === 'sources' && <>
          <DiscoveryList findings={findings} label={label} filter={discoveryFilter} onFilter={setDiscoveryFilter}
            shown={data.shown} scale={scale} writable={writable} blocked={blocked} review={review} add={wh => write('settings',
              {revision:data.settings.revision, shown_projects:[...data.shown, wh]}, '已加入显示名单。', () => added(wh))}/>
          {feedbackView}
        </>}
        {dialog === 'discovery' && discovery && <>
          <form id={discoveryForm} noValidate className="dialog-body" onSubmit={e => {
            e.preventDefault();
            if (!writable || blocked || !discoveryValidation.validate()) return;
            write('discovery-resolve', {id:discovery.id, revision:discovery.revision, note:note.trim()},
              '本轮取数变化已核实，以后有新变化仍会提示。', () => setDialog('sources'));
          }}>
            <DiscoveryEvidence discovery={discovery}/>
            <ReconField label="本轮无需补报的核实说明" field={reviewNote} required>
              <Input.TextArea {...reviewNote.input} required autoSize={{minRows:3,maxRows:6}} value={note} disabled={blocked} onChange={e => setNote(e.target.value)}/>
            </ReconField>
          </form>
          {feedbackView}
          <div className="dialog-actions">
            <Button disabled={blocked} onClick={() => { setFeedback(''); setDialog('sources'); }}>返回</Button>
            <Button type="primary" htmlType="submit" form={discoveryForm} disabled={!writable || blocked}>已核实，本轮无需补报</Button>
          </div>
        </>}
      </>}
    </MechanicalDialog>}</DialogPresence>
  </div>;
}
