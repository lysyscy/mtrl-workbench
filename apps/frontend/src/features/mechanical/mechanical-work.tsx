import { useEffect, useRef, useState } from 'react';
import { App, Button, Checkbox, Input, Segmented } from 'antd';
import { body, requestJson } from '@/shared/api/api';
import type { Identity } from '@/shared/api/api';
import { BoundedGrid } from '@/shared/grid/bounded-grid';
import { numberColumnWidth } from '@/shared/grid/grid';
import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import { I8FetchActions, I8FetchStatus, useI8FetchAction } from '@/shared/i8/i8-fetch';
import { historyInitialization, internalAmount, mechanicalMoney as money, readI8Preview, readWorkResult, reconciliationModes } from './mechanical-api';
import type { HistoryBase, HistoryBaseDraft, I8Preview, ReconciliationMode, ReconciliationState, WorkWrite } from './mechanical-api';
import { MechanicalDialog } from './mechanical-details';
import { I8Review } from './mechanical-i8-review';
import { MonthPicker, ReconField, RequiredMark, useReconValidation, validMonth } from './mechanical-fields';
import { ProjectDesk, ProjectQueue } from './mechanical-project-desk';
import type { ConfirmDraftChange } from './mechanical-project-desk';
import { countPendingByMode, projectRelation, projectRelationTier, reconciliationLabels } from './mechanical-work-model';
import { randomUUID } from '@/shared/api/random-id';
import { DialogPresence } from '@/shared/ui/workspace-motion';

type Dialog = 'fetch' | 'history' | 'initialize' | 'queue';
const dialogLayouts = { fetch:'scroll-body', history:'pane', initialize:'scroll-body', queue:'scroll-body' } as const;
const dialogClasses: Record<Dialog, string> = {
  fetch:'mechanical-i8-dialog', history:'mechanical-i6-dialog', initialize:'mechanical-history-base-dialog',
  queue:'mechanical-queue-dialog',
};
const initialHistory: HistoryBaseDraft = { base_month:'', zero:'', monthly:'', internal:'', i6:'', note:'' };
const historyAmounts = [['zero','零租累计（元）'],['monthly','包月累计（元）'],['internal','租赁公司内租累计（元）'],['i6','固定i6（元）']] as const;
const nonnegativeError = '请输入非负金额，最多两位小数（明确为零请填 0）';

export function MechanicalWork({me, data, label, writable, busy, paused, operate, refresh, needsRead, onDraftDirty, confirmDraftChange, draftVersion}: {
  me: Identity | null; data: ReconciliationState; label: (warehouse: string) => string; writable: boolean; busy: boolean; paused: boolean;
  operate: (action: () => Promise<void>) => Promise<void>; refresh: () => Promise<boolean>; needsRead: boolean;
  onDraftDirty: (dirty: boolean) => void; confirmDraftChange: ConfirmDraftChange; draftVersion: number;
}) {
  const { message: toast } = App.useApp();
  const [mode, setMode] = useState<ReconciliationMode>('report');
  const [query, setQuery] = useState(''), [current, setCurrent] = useState('');
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [warehouse, setWarehouse] = useState('');
  const [preview, setPreview] = useState<I8Preview | null>(null);
  const [changedOnly, setChangedOnly] = useState(true);
  const [drafts, setDrafts] = useState<Map<string, string>>(() => new Map());
  const [selected, setSelected] = useState<string[]>([]);
  const [allowReduction, setAllowReduction] = useState(false), [reason, setReason] = useState('');
  const [historyBase, setHistoryBase] = useState<HistoryBase | null>(null);
  const [historyDraft, setHistoryDraft] = useState(initialHistory);
  const historyDirty = dialog === 'initialize' && Object.values(historyDraft).some(Boolean);
  const [feedback, setFeedback] = useState('');
  const [working, setWorking] = useState(false);
  const lock = useRef(false), mounted = useRef(true);
  const scopeKey = JSON.stringify(data.shown), currentScope = useRef(scopeKey);
  currentScope.current = scopeKey;
  const fetchRefreshed = useRef(false);
  const fetchAction = useI8FetchAction({ me, paused, source:'mechanical', scopeKey:'all-projects', refresh: async () => {
    fetchRefreshed.current = await refresh();
    if (!fetchRefreshed.current) throw new Error('未能重读机械费核对数据。');
  }});
  const blocked = busy || working || fetchAction.busy;
  const fetchBlocked = !writable || blocked || fetchAction.unavailable;
  function closeFetch() { fetchAction.cancelWaiting(); fetchAction.cancelKick(); setDialog(null); }

  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  function updateDraft(key: string, draft?: string) {
    setDrafts(previous => {
      if (previous.get(key) === (draft || undefined)) return previous;
      const next = new Map(previous);
      if (draft) next.set(key, draft);
      else next.delete(key);
      return next;
    });
  }

  const ranked = data.projects.map(project => ({ project, tier: projectRelationTier(data, project, mode) })).sort((a, b) => a.tier - b.tier).map(row => row.project);
  const missingI8Projects = mode === 'notice' ? [] : data.projects.filter(item => projectRelation(data, item.warehouse, mode).i8_source_status === 'missing');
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
  async function post(action: string, payload: Record<string, unknown>) {
    const path = '/api/m06/workbench/';
    const undo = action === 'notice-match-undo' ? ['notice-matches', payload.group_id]
      : action === 'month-offset-undo' ? ['month-offsets', payload.offset_id] : null;
    const result = undo
      ? await requestJson(path + undo[0] + '/' + encodeURIComponent(String(undo[1])) +
        '?' + new URLSearchParams({ warehouse: String(payload.warehouse) }), { method: 'DELETE' })
      : await requestJson(path + action, { method: 'POST', ...body(payload) });
    readWorkResult(result, action, payload);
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
  function openFetch() {
    if (preview) open('fetch');
    else void fetchPreview();
  }
  async function fetchPreview() {
    if (!writable || blocked || fetchAction.kickMessage || lock.current) return;
    open('fetch');
    if (fetchAction.unavailable) return;
    if (fetchAction.pending) fetchAction.acknowledge();
    fetchRefreshed.current = false;
    await fetchAction.run({
      path:'/api/m06/workbench/i8-fetch', payload:{ request_id:randomUUID() }, parse:readI8Preview, operate,
      onSuccess: result => {
        if (!fetchRefreshed.current || !mounted.current) return;
        setPreview(result);
        setChangedOnly(true);
        setSelected(result.projects.filter(p => p.complete && p.changed).map(p => p.warehouse));
        setAllowReduction(false);
        setReason('');
        reductionValidation.reset();
      },
    });
  }

  const reduction = preview?.projects.some(p => selected.includes(p.warehouse) && p.reduction) ?? false;
  const reductionIncomplete = reduction && (!allowReduction || !reason.trim());
  const fetchInProgress = blocked || fetchAction.waiting || Boolean(fetchAction.kickMessage);
  const scale = Number(me?.ui_scale_css) || 1;
  const historyRows = data.relations.filter(r => r.relation === 'report');
  const fetchStatus = <><I8FetchStatus action={fetchAction} me={me} alwaysShowMode={dialog === 'fetch'}/>
    {fetchAction.pending && !fetchAction.busy && <p className="notice" role="alert">本次预览结果未确认，尚未自动采用。可重新抓取，再选择需要采用的项目。</p>}</>;
  const feedbackView = feedback || needsRead ? <div className="notice recon-feedback" role="alert">
    <span>{feedback || '保存后需要重新读取。'}</span>
    {needsRead && <Button size="small" disabled={blocked} onClick={() => void refresh().then(ok => { if (ok) setFeedback(''); })}>重新读取</Button>}
    {feedback && <Button size="small" onClick={() => setFeedback('')}>关闭提示</Button>}
  </div> : null;
  const queueProps = {
    data, projects:visible, current:activeWarehouse ?? '', mode, disabled:blocked, query, onQuery:setQuery,
  };
  const modeOptions = reconciliationModes.map(value => {
    const { actionable } = countPendingByMode(data, value);
    const { name } = reconciliationLabels[value];
    return { value, label:<span className="recon-mode-option">{name}<span className="status-tag status-neutral" aria-label={`待处理 ${actionable} 个项目`}>{actionable}</span></span> };
  });
  const titles: Record<Dialog, string> = {
    fetch:'抓取 i8，变更项目核对',
    history:'i6历史数据', initialize:'补齐累计起点，'+label(warehouse), queue:'切换项目',
  };
  const cutoffField = historyValidation.field('base_month'), historyNote = historyValidation.field('note');
  const reductionCheck = reductionValidation.field('checked'), reductionReason = reductionValidation.field('reason');
  const historyForm = cutoffField.input.id+'-form';

  return <div className="mechanical-work">
    <div className="recon-toolbar wb-toolbar">
      <Segmented<ReconciliationMode> aria-label="核对关系" value={mode} disabled={blocked}
        onChange={next => confirmDraftChange(() => { setMode(next); setFeedback(''); })} options={modeOptions}/>
      {mode !== 'notice' && <div className="recon-toolbar-end wb-toolbar-actions">
        <Button htmlType="button" disabled={blocked} onClick={() => open('history')}>i6历史数据</Button>
        <Button htmlType="button" disabled={!writable || blocked} onClick={openFetch}>抓取 i8</Button>
      </div>}
    </div>
    {dialog !== 'fetch' && (fetchAction.pending || fetchAction.refreshError || fetchAction.storageError || fetchAction.revocationNotice) && fetchStatus}
    {missingI8Projects.length > 0 && <div className="notice recon-feedback" role="alert">
      <span>有 {missingI8Projects.length} 个已采用项目在最近一次 i8 全量抓取中未返回，已保留原累计，请核实：</span>
      {missingI8Projects.map(item => <Button key={item.warehouse} htmlType="button" size="small" onClick={() => choose(item.warehouse)}>{item.name}</Button>)}
    </div>}
    <div className="recon-shell">
      <aside aria-label="项目队列"><ProjectQueue {...queueProps} choose={choose}/></aside>
      <div className="recon-main">
        <Button htmlType="button" className="recon-choose" disabled={blocked} onClick={() => open('queue')}>切换项目（{visible.length}）</Button>
        {project ? <ProjectDesk key={JSON.stringify([project.warehouse, mode, draftVersion])} data={data} project={project} mode={mode}
          disabled={!writable || blocked} write={write} initialize={() => initialize(project.warehouse)}
          drafts={drafts} updateDraft={updateDraft} feedback={!dialog && feedbackView}
          onDraftDirty={onDraftDirty} confirmDraftChange={confirmDraftChange}/>
          : <>{!dialog && feedbackView}<p className="recon-empty">请选择项目或调整搜索范围。</p></>}
      </div>
    </div>
    <DialogPresence>{dialog && <MechanicalDialog key={dialog} layout={dialogLayouts[dialog]} className={dialogClasses[dialog]} title={titles[dialog]}
      busy={blocked} dirty={historyDirty} paused={paused} close={dialog === 'fetch' ? closeFetch : () => setDialog(null)}
      footer={dialog === 'history' ? requestClose => <Button disabled={blocked} onClick={requestClose}>关闭</Button> : undefined}>
      {requestClose => <>
        {dialog === 'fetch' && <>
          <div className="dialog-body">
            {fetchStatus}
            {preview && <I8Review preview={preview} label={label} changedOnly={changedOnly} setChangedOnly={setChangedOnly}
              selected={selected} setSelected={setSelected} disabled={!writable || fetchInProgress}
              refetchDisabled={fetchBlocked || fetchInProgress} refetch={() => void fetchPreview()}/>}
            {!preview && !fetchInProgress && <p>本次未取得可采用的预览。</p>}
            {preview && reduction && <div className="mechanical-reduction-fields">
              <p className="recon-warning" role="status">所选项目含金额或单据减少。请核实查询范围及单据减少，填写减少采用依据后确认。</p>
              <div className="recon-field">
                <Checkbox id={reductionCheck.input.id} required aria-invalid={reductionCheck.input['aria-invalid']}
                  aria-describedby={reductionCheck.input['aria-describedby']} onBlur={reductionCheck.input.onBlur}
                  checked={allowReduction} disabled={fetchInProgress} onChange={e => setAllowReduction(e.target.checked)}>已核实查询范围及单据减少<RequiredMark/></Checkbox>
                {reductionCheck.error && <span className="recon-field-error" id={reductionCheck.input['aria-describedby']}>{reductionCheck.error}</span>}
              </div>
              <ReconField label="减少采用依据" field={reductionReason} required>
                <Input.TextArea {...reductionReason.input} required autoSize={{minRows:2,maxRows:4}} value={reason} disabled={fetchInProgress} onChange={e => setReason(e.target.value)}/>
              </ReconField>
            </div>}
            {feedbackView}
          </div>
          {fetchAction.kickMessage || fetchAction.waiting
            ? <I8FetchActions action={fetchAction} close={closeFetch} canRun={!fetchBlocked} onRun={() => void fetchPreview()}/>
            : <div className="dialog-actions">
              {preview && <span className="recon-adoption-count">已选 {selected.length} 个项目</span>}
              <Button disabled={blocked} onClick={requestClose}>{preview ? '暂不采用' : '关闭'}</Button>
              {preview ? <Button type="primary" disabled={!writable || blocked || !selected.length || reductionIncomplete} onClick={() => {
                if (reduction && !reductionValidation.validate()) return;
                write('i8-confirm', { preview_id:preview.preview_id, warehouses:selected, allow_reduction:reduction && allowReduction, reduction_reason:reduction ? reason.trim() : '' },
                  '已核对所选项目的 i8 累计。', () => { setPreview(null); setDialog(null); });
              }}>确认所选项目</Button> : !blocked && <Button disabled={fetchBlocked} onClick={() => void fetchPreview()}>重新抓取</Button>}
            </div>}
        </>}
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
      </>}
    </MechanicalDialog>}</DialogPresence>
  </div>;
}
