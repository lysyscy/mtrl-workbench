import { layoutCallback } from '@/shared/grid/grid-layout-callback';
import Input from 'antd/es/input';
import type { Project } from '@/shared/api/api';
import { BusinessDate } from '@/shared/ui/time-picker';
import Button from 'antd/es/button';
import { Link } from 'react-router';
import { BusinessModal } from '@/shared/ui/business-modal';
import { BoundedGrid } from '@/shared/grid/bounded-grid';
import type { BoundedGridMetrics } from '@/shared/grid/bounded-grid';
import { allocateBoundedHeights, boundedGridMinHeight, estimateBoundedGridHeight } from '@/shared/grid/bounded-grid-layout';
import { PaymentGrid } from './notice-payment-grid';
import { numberColumnWidth,fullTextWidth } from '@/shared/grid/grid';
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { ApiError, assertAmountText, confirmWrite, uncertainWrite, record, requestJson, projectLabel } from '@/shared/api/api';
import { body, cents, decimal, money, readNotices, receipt } from './notices-api';
import { readPaymentContext, settlementWarnings } from './payment-context';
import type { PaymentContext } from './payment-context';
import { PaymentTerms } from './payment-terms';
import type { NoticeRow } from './notices-api';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { randomUUID } from '@/shared/api/random-id';

export interface PayOverride { value: string; basis: string }
const basis = (row: NoticeRow) => `${row.amount_approved}:${row.amount_paid}`;
export function paymentValue(row: NoticeRow, overrides: Record<number, PayOverride>): string {
  const draft = overrides[row.notice_id];
  return draft?.basis === basis(row) ? draft.value : row.pay_amount;
}
export function amount(raw: string): string | null {
  const value = raw.replace(/[,，\s¥￥]/g, '');
  return /^-?\d+(?:\.\d{1,2})?$/.test(value) ? decimal(cents(value)) : null;
}
export function validatePaymentAmount(raw: string, due: string): { amount: string; error?: never } | { amount: null; error: string } {
  const normalized = amount(raw);
  if (normalized === null) return { amount: null, error: '请输入有效金额，最多两位小数。' };
  if (cents(normalized) <= 0n) return { amount: null, error: '付款金额须大于 0 元。' };
  if (cents(normalized) > cents(due)) return { amount: null, error: `付款金额不能超过 ${money(due)} 元。` };
  return { amount: normalized };
}
export function PayAmountCell({ row, override, draft, disabled, change, edit }: { row: NoticeRow; override: PayOverride | undefined; draft: PayOverride | undefined; disabled: boolean; change: (row: NoticeRow, value: string) => void; edit: (row: NoticeRow, value: string | null) => void }) {
  const shown = override?.basis === basis(row) ? override.value : row.pay_amount;
  const draftValue = draft?.basis === basis(row) ? draft.value : shown;
  const errorId = useId();
  const [value,setValue] = useState(draftValue), [error,setError] = useState('');
  useEffect(() => { setValue(draftValue);setError(''); }, [shown,row.amount_approved,row.amount_paid]);
  function commit() {
    const parsed = value.trim() ? amount(value) : decimal(cents(row.amount_approved)-cents(row.amount_paid));
    if (parsed === null) { setError('金额不合法，请修改'); return; }
    setError('');setValue(parsed);edit(row,null);
    if (parsed !== shown) change(row,parsed);
  }
  return <span><input data-pay-notice={row.notice_id} aria-label={`${row.bill_no}付款金额`} aria-invalid={Boolean(error)} aria-describedby={error ? errorId : undefined} inputMode="decimal" title="仅本次会话有效；清空恢复审批金额减已付金额" disabled={disabled} value={value} onChange={e => { setValue(e.target.value);setError('');edit(row,e.target.value); }} onBlur={commit} onKeyDown={e => { if (e.nativeEvent.isComposing) return; if (e.key === 'Enter') { e.preventDefault();commit(); } if (e.key === 'Escape') { setValue(shown);setError('');edit(row,null); } }} />{error && <small id={errorId} role="alert">{error}</small>}</span>;
}
const emptyMethods: string[] = [];
interface PaymentDraft { amount: string; pay_method: string }
interface FlowReceipt { notice_id: number; flow_no: string; amount: string; pay_date: string; pay_method: string; remark: string }
type SendingPhase = 'sending' | 'sending-confirmed';
export function NoticePayment({ ids, overrides, projects, blocked, remove, close, paid, refresh, announce }: { ids: number[]; overrides: Record<number,PayOverride>; projects: Project[]; blocked: boolean; remove: (id: number) => void; close: () => void; paid: (ids: number[]) => void; refresh: () => Promise<void>; announce: (message: string, needsAttention?: boolean) => void }) {
  const lock = useRef(false), requestId = useRef(''), removing = useRef<number | null>(null);
  const active = useRef(true), currentBlocked = useRef(blocked), preflight = useRef<AbortController | null>(null);
  currentBlocked.current = blocked;
  useEffect(() => { active.current=true;return () => { active.current=false;preflight.current?.abort(); }; }, []);
  useEffect(() => { if (blocked) preflight.current?.abort(); }, [blocked]);
  const originalIds = useRef(ids), drafts = useRef<Record<number,Partial<PaymentDraft>>>({});
  const [revision,setRevision] = useState(0), [phase,setPhase] = useState<'edit'|'checking'|'confirm'|SendingPhase|'saved'|'uncertain'>('edit');
  const dateId = useId();
  const [checkedAmounts, setCheckedAmounts] = useState(new Set<number>());
  const [lastAmountBlur, setLastAmountBlur] = useState<number | null>(null);
  const [amountStatus, setAmountStatus] = useState('');
  const [focusAmountIds, setFocusAmountIds] = useState<ReadonlySet<number> | null>(null);
  const [date,setDate] = useState(() => new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date()));
  const [remark,setRemark] = useState(''), [error,setError] = useState(''), [message,setMessage] = useState(''), [flows,setFlows] = useState<FlowReceipt[]>([]), [refreshFailed,setRefreshFailed] = useState(false);
  const query = useQuery({ queryKey: ['notice-payment',originalIds.current], enabled: !blocked && phase === 'edit', retry: false, refetchOnWindowFocus: false, queryFn: async ({signal}) => {
    const value = await requestJson(`/api/m03/payment-preview?${new URLSearchParams(originalIds.current.map(id => ['ids',String(id)]))}`,{signal});
    if (!record(value) || !Array.isArray(value.payment_methods) || !value.payment_methods.every(v => typeof v === 'string') || !value.payment_methods.length) throw new ApiError('付款方式读取不完整，请重试。');
    return { rows: readNotices(value), methods: value.payment_methods as string[] };
  } });
  const defaults = useRef<Record<number,string>>({});
  const confirmed = useRef<{ ids: number[]; drafts: Record<string,PaymentDraft>; pay_date: string; remark: string } | null>(null);
  const [checked,setChecked] = useState<PaymentContext | null>(null);
  const initialDate = useRef(date), initialDrafts = useRef<Record<number,PaymentDraft>>({});
  const { rows, excluded, targets, missing, targetIds } = useMemo(() => {
    const byId = new Map<number, NoticeRow>();
    for (const row of query.data?.rows ?? []) {
      if (!byId.has(row.notice_id)) byId.set(row.notice_id, row);
    }
    const rows: NoticeRow[] = [], missing: number[] = [];
    for (const id of ids) {
      const row = byId.get(id);
      if (!row) { missing.push(id); continue; }
      const project = projects.find(item => item.id === row.ownership_id);
      rows.push(project ? { ...row, project_display: projectLabel(project) } : row);
    }
    const targets = rows.filter(row => !row.is_excluded && !row.is_revoked);
    return { rows, targets, missing, targetIds: targets.map(row => row.notice_id),
      excluded: rows.filter(row => row.is_excluded || row.is_revoked) };
  }, [query.data?.rows, ids, projects]);
  const context = useQuery({ queryKey: ['notice-payment-context',targetIds,date], enabled: !blocked && phase === 'edit' && Boolean(query.data) && !missing.length && Boolean(targets.length) && Boolean(date), placeholderData: keepPreviousData, retry: false, refetchOnWindowFocus: false,
    queryFn: ({signal}) => readPaymentContext(targetIds,date,query.data!.methods,signal) });
  const confirmedDefaults = !blocked && context.isFetchedAfterMount && context.isSuccess && !context.isFetching ? context.data : undefined;
  if (confirmedDefaults) {
    for (const item of confirmedDefaults.rows) defaults.current[item.notice_id] ??= item.default_pay_method;
  }
  const due = useCallback((row: NoticeRow) => paymentValue(row, overrides), [overrides]);
  const draft = useCallback((row: NoticeRow): PaymentDraft => { const fallback = { amount: paymentValue(row,overrides), pay_method: defaults.current[row.notice_id] || row.planned_pay_method || '现汇' }; initialDrafts.current[row.notice_id] = fallback; return {...fallback,...drafts.current[row.notice_id]}; }, [overrides, revision, confirmedDefaults]);
  const update = useCallback((row: NoticeRow, field: keyof PaymentDraft, value: string) => {
    drafts.current[row.notice_id] = {...drafts.current[row.notice_id], [field]:value};
    setRevision(previous => previous + 1);
  }, []);
  function reason(row: NoticeRow): string { return row.pay_block_reason || (cents(paymentValue(row,overrides)) <= 0n ? '本次应付不大于0，请调整付款金额' : ''); }
  const invalid = targets.some(row => reason(row));
  const busy = phase === 'checking' || phase === 'sending' || phase === 'sending-confirmed';
  const editable = phase === 'edit';
  const confirming = phase === 'confirm' || phase === 'sending-confirmed';
  const amountErrors = new Map<number, string>();
  for (const row of targets) {
    if (!checkedAmounts.has(row.notice_id) || reason(row)) continue;
    const result = validatePaymentAmount(draft(row).amount, due(row));
    if (result.error) amountErrors.set(row.notice_id, result.error);
  }
  const blurredRow = targets.find(row => row.notice_id === lastAmountBlur);
  const blurError = blurredRow && amountErrors.get(blurredRow.notice_id);
  const amountAnnouncement = blurError ? `${blurredRow.bill_no}，${blurError}` : '';
  useEffect(() => {
    setAmountStatus('');
    if (!editable || !amountAnnouncement) return;
    const timer = window.setTimeout(() => setAmountStatus(amountAnnouncement), 350);
    return () => window.clearTimeout(timer);
  }, [amountAnnouncement, editable]);
  function validateAmountOnBlur(row: NoticeRow) {
    if (!editable || blocked) return;
    setCheckedAmounts(previous => previous.has(row.notice_id) ? previous : new Set([...previous, row.notice_id]));
    setLastAmountBlur(row.notice_id);
  }
  const dirty = phase !== 'saved' && (date !== initialDate.current || Boolean(remark) || Object.entries(drafts.current).some(([id,value]) => { const initial = initialDrafts.current[Number(id)]; return !initial || value.amount !== undefined && value.amount !== initial.amount || value.pay_method !== undefined && value.pay_method !== initial.pay_method; }));
  const closing = useDialogClose({ busy, dirty, close: () => { const id = removing.current; removing.current = null; if (id !== null) remove(id); close(); } });
  const paymentClosing = { ...closing, resume: () => { removing.current = null; closing.resume(); } };
  const requestClose = useRef(closing.requestClose);
  requestClose.current = closing.requestClose;
  const removeRow = useCallback((id: number) => {
    if (ids.length === 1) { removing.current = id; requestClose.current(); }
    else remove(id);
  }, [ids.length, remove]);
  async function reread() {
    setRefreshFailed(false);
    try { await refresh(); return true; } catch { setRefreshFailed(true); return false; }
  }
  async function submit() {
    if (blocked || lock.current || !editable || invalid || missing.length || !targets.length || query.isFetching || query.isError || context.isPending || context.isFetching || context.isError) return;
    const next: Record<string,PaymentDraft> = {}, errors: string[] = [];
    const invalidAmounts = new Set<number>();
    for (const row of targets) {
      const d = draft(row), result = validatePaymentAmount(d.amount, due(row));
      if (result.amount === null) invalidAmounts.add(row.notice_id);
      else next[String(row.notice_id)] = {...d,amount:result.amount};
      if (d.pay_method === '其他' && !remark.trim()) errors.push(`${row.bill_no}：选择其他须填本批付款备注`);
    }
    if (!date) errors.push('请填写付款日期');
    if (invalidAmounts.size) {
      setCheckedAmounts(previous => new Set([...previous, ...invalidAmounts]));
      setLastAmountBlur(null);
      setFocusAmountIds(invalidAmounts);
    }
    if (invalidAmounts.size || errors.length) { setError(errors.join('；'));return; }
    lock.current=true;setPhase('checking');setError('');
    try {
      const controller = new AbortController();preflight.current=controller;
      const latest = await readPaymentContext(targetIds,date,query.data!.methods,controller.signal);
      if (!active.current) return;
      if (currentBlocked.current) { setPhase('edit');return; }
      setChecked(latest);
      confirmed.current = {ids:targetIds,drafts:next,pay_date:date,remark:remark.trim()};
      if (!latest.available || latest.rows.some(row => row.term_warning)) { setPhase('confirm'); return; }
      await sendPayment('sending');
    } catch (failure) {
      if (!active.current) return;
      setError(`合同账期核对失败，输入已保留。${failure instanceof Error ? failure.message : '请重试。'}`);setPhase('edit');
    } finally { lock.current=false; }
  }
  async function sendPayment(sending: SendingPhase) {
    const payload = confirmed.current;
    if (!payload || !active.current || currentBlocked.current) return;
    setPhase(sending);
    requestId.current ||= randomUUID();
    let saved = false;
    try {
      const value = await requestJson('/api/m03/actions/batch-pay',{method:'POST',...body({...payload,request_id:requestId.current})});
      if (!active.current) return;
      confirmWrite(record(value) && value.ok === true, '付款结果待核实，请到付款流水核对，勿重复提交。');
      saved=true;setPhase('saved');paid(targets.map(row => row.notice_id));
      const text = receipt(value);setMessage(text);
      if (!record(value) || !Array.isArray(value.flows) || !Array.isArray(value.created) || value.flows.length !== value.created.length || !value.flows.every(f => record(f) && Number.isSafeInteger(f.notice_id) && ['flow_no','amount','pay_date','pay_method','remark'].every(k => typeof f[k] === 'string'))) throw new ApiError('付款已登记，流水回执不完整，请到付款流水核对，勿重复付款。');
      for (const flow of value.flows) assertAmountText(flow.amount);
      setFlows(value.flows as FlowReceipt[]);
      const skipped = targets.filter(row => !(value.created as number[]).includes(row.notice_id));
      if (skipped.length) { const attention = `${text}；本次未登记：${skipped.map(row => row.bill_no).join('、')}，请重读核对状态。`; setMessage(attention); announce(attention, true); }
      const refreshed = await reread();
      if (refreshed && !skipped.length) announce(text);
    } catch (failure) {
      if (!active.current) return;
      if (!saved) {
        const rejected = !uncertainWrite(failure);
        setPhase(rejected ? 'edit' : 'uncertain');
        if (rejected) void query.refetch();
      }
      setError(`${saved ? '付款已登记，勿重复提交。' : !uncertainWrite(failure) ? '整批未登记，输入已保留。' : '提交结果尚未核实，请重读列表并到付款流水核对，勿重复付款。'}${failure instanceof Error ? failure.message : '请重读核对。'}`);
    } finally { lock.current=false; }
  }
  async function continuePayment() {
    if (blocked || lock.current || phase !== 'confirm') return;
    lock.current=true;
    try { await sendPayment('sending-confirmed'); } finally { lock.current=false; }
  }
  const draftAmount = useCallback((row: NoticeRow) => amount(draft(row).amount), [draft]);
  const scale = Number(getComputedStyle(document.documentElement).getPropertyValue('--fscale')) || 1;
  const receiptTotal = decimal(flows.reduce((sum, flow) => sum + cents(flow.amount), 0n));
  const shownContext = phase === 'edit' || phase === 'checking' ? (context.isError ? undefined : context.data) : checked;
  const settlementAlerts = shownContext?.available && phase !== 'saved' ? settlementWarnings(shownContext.rows,
    new Map(targets.map(row => [row.notice_id, draftAmount(row) ?? '0.00']))) : [];
  const settlementUnavailable = shownContext?.rows.some(row => row.contract_id !== undefined && !row.contract_amounts);
  const warningIds = useMemo(() => shownContext?.rows.filter(item => item.term_warning).map(item => item.notice_id) ?? [], [shownContext]);
  const termsInvoiceCount = useMemo(() => (shownContext?.available ? shownContext.rows.reduce((sum, item) => sum + (item.term_warning?.invoices.length ?? 0), 0) : 0), [shownContext]);
  const hasTerms = phase !== 'saved' && termsInvoiceCount > 0;
  const stageRef = useRef<HTMLDivElement>(null);
  const [availableHeight, setAvailableHeight] = useState<number>(() => Math.max(240, Math.floor(window.innerHeight * 0.88 - 260 * scale)));
  const [payMetrics, setPayMetrics] = useState<BoundedGridMetrics>(() => ({
    naturalHeight: estimateBoundedGridHeight({ rowCount: targets.length, pinnedBottomCount: 1, scale }),
    minHeight: boundedGridMinHeight({ minRows: 4, rowCount: targets.length, pinnedBottomCount: 1, scale }),
    hasHorizontalScroll: false,
  }));
  const [termsMetrics, setTermsMetrics] = useState<BoundedGridMetrics>(() => ({
    naturalHeight: estimateBoundedGridHeight({ rowCount: termsInvoiceCount, pinnedBottomCount: 0, scale }),
    minHeight: boundedGridMinHeight({ minRows: 3, rowCount: termsInvoiceCount, pinnedBottomCount: 0, scale }),
    hasHorizontalScroll: false,
  }));
  const measureBudget = useCallback(() => {
    const stage = stageRef.current;
    const dialog = stage?.closest<HTMLElement>('.notice-pay-dialog');
    const frame = dialog?.querySelector<HTMLElement>('.dialog-frame:not([hidden])');
    if (!dialog || !frame) return;
    const dialogStyle = getComputedStyle(dialog);
    const padY = (parseFloat(dialogStyle.paddingTop) || 0) + (parseFloat(dialogStyle.paddingBottom) || 0);
    let totalChildren = 0;
    for (const child of Array.from(frame.children) as HTMLElement[]) {
      const cs = getComputedStyle(child);
      totalChildren += child.offsetHeight + (parseFloat(cs.marginTop) || 0) + (parseFloat(cs.marginBottom) || 0);
    }
    let gridsHeight = 0;
    for (const grid of Array.from(frame.querySelectorAll<HTMLElement>('.bounded-grid'))) {
      gridsHeight += grid.offsetHeight;
    }
    const chromeHeight = Math.max(0, totalChildren - gridsHeight);
    const viewportBudget = Math.floor(window.innerHeight * 0.88);
    const next = Math.max(0, Math.floor(viewportBudget - padY - chromeHeight - 4));
    setAvailableHeight(previous => (Math.abs(previous - next) < 1 ? previous : next));
  }, []);
  useLayoutEffect(() => {
    if (blocked || closing.confirming || phase === 'saved') return;
    measureBudget();
    const frame = stageRef.current?.closest<HTMLElement>('.dialog-frame:not([hidden])');
    const observer = new ResizeObserver(() => measureBudget());
    if (frame) {
      for (const child of Array.from(frame.children) as HTMLElement[]) {
        if (!child.classList.contains('bounded-grid')) observer.observe(child);
      }
      const terms = frame.querySelector<HTMLElement>('.payment-terms');
      if (terms) observer.observe(terms);
    }
    window.addEventListener('resize', measureBudget);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measureBudget);
    };
  }, [blocked, closing.confirming, phase, hasTerms, settlementAlerts.length, settlementUnavailable, excluded.length, missing.length, Boolean(error), Boolean(message), refreshFailed, context.isError, shownContext?.available, query.isPending, query.isError, measureBudget]);
  const allocated = useMemo(() => allocateBoundedHeights(
    availableHeight,
    hasTerms
      ? [
          { id: 'payment', naturalHeight: payMetrics.naturalHeight, minHeight: payMetrics.minHeight, weight: 65 },
          { id: 'terms', naturalHeight: termsMetrics.naturalHeight, minHeight: termsMetrics.minHeight, weight: 35 },
        ]
      : [{ id: 'payment', naturalHeight: payMetrics.naturalHeight, minHeight: payMetrics.minHeight, weight: 100 }],
  ), [availableHeight, hasTerms, payMetrics, termsMetrics]);
  return <BusinessModal open={!blocked} layout="pane" className={`project-dialog notice-dialog notice-pay-dialog${phase === 'saved' ? ' notice-pay-result' : warningIds.length ? ' notice-pay-with-terms' : ''}`} titleId="notice-pay-title" requestClose={closing.requestClose}><DialogContents title={phase === 'saved' ? '付款结果' : '批量付款'} titleId="notice-pay-title" closing={paymentClosing}>
    <div ref={stageRef} className="notice-pay-stage">
      {query.isPending && editable ? <p role="status">正在核对付款记录…</p> : query.isError && editable ? <p className="notice" role="alert">{query.error.message}<Button htmlType="button" onClick={() => void query.refetch()}>重读</Button></p> : <>
        {message && <p role="status" className="notice-feedback">{message}</p>}
        {excluded.length > 0 && <p className="notice" role="alert">已排除 {excluded.length} 条：{excluded.map(row => `${row.bill_no}（${row.pay_block_reason}）`).join('、')}</p>}
        {missing.length > 0 && <p className="notice" role="alert">{missing.length} 条记录已不在列表，请关闭并重新勾选核对。</p>}
        {phase === 'saved' ? flows.length > 0 && <BoundedGrid fill minRows={4} table="notice-payment-receipt" className="notice-pay-table" label="付款流水回执" rows={flows}
          totals={[{ notice_id: -1, flow_no: '', amount: receiptTotal, pay_date: '', pay_method: '', remark: '' }]} rowId={flow=>flow.flow_no} columns={[
          {colId:'bill',headerName:'单据编码',...fullTextWidth(['实付合计', ...rows.map(row=>row.bill_no)], scale),wrapText:false,valueGetter:layoutCallback(p=>p.node?.rowPinned?'实付合计':rows.find(row=>row.notice_id===p.data?.notice_id)?.bill_no??'')},
          {field:'flow_no',headerName:'付款流水号'}, {field:'pay_date',headerName:'付款日期'}, {field:'pay_method',headerName:'方式'},
          {field:'amount',headerName:'实付金额（元）',...numberColumnWidth([...flows.map(flow=>money(flow.amount)), money(receiptTotal)],scale),cellClass:'money',valueFormatter:p=>money(p.value)},
          {field:'remark',headerName:'备注',valueFormatter:p=>p.node?.rowPinned?'':p.value||'—'},
        ]}/> : <PaymentGrid scale={scale} rows={targets} due={due} draft={draft} update={update} remove={removeRow} disabled={!editable||blocked} waiting={!context.data&&context.isPending} methods={query.data?.methods??emptyMethods} normalize={amount} warningIds={warningIds} height={allocated.payment} onMetrics={setPayMetrics}
          amountErrors={amountErrors} validateOnBlur={validateAmountOnBlur} focusAmountIds={focusAmountIds} />}
        {phase !== 'saved' && <div className="notice-pay-fields">
          <div className="notice-payment-date"><label htmlFor={dateId}>付款日期</label><BusinessDate id={dateId} label="付款日期" value={date} disabled={!editable||blocked} onChange={setDate} /></div>
          <label className="notice-payment-remark">本批付款备注<Input aria-label="本批付款备注" value={remark} disabled={!editable||blocked} onChange={e => setRemark(e.target.value)} /></label>
        </div>}
        {settlementAlerts.length > 0 && <div className="notice-settlement-alerts payment-confirmation" role="status">
          {settlementAlerts.map(item => <p key={item.id}>
            <strong>合同 {item.number} {item.excess === null ? '未填结算额' : `拟超结算 ${money(item.excess)} 元`}</strong>
            <span>{item.settlement !== null && `结算额 ${money(item.settlement)} 元，`}累计已付 {money(item.paid)} 元，本次拟付 {money(item.proposed)} 元</span>
          </p>)}
        </div>}
        {editable && context.isError && <p className="notice" role="alert">合同账期核对失败，输入已保留。{context.error.message}<Button onClick={() => void context.refetch()}>重试账期核对</Button></p>}
        {phase !== 'saved' && shownContext?.available === false && <p className="payment-confirmation" role="alert">账期和结算额提醒暂未启用，请按合同人工核对。原有付款校验继续执行。</p>}
        {phase !== 'saved' && settlementUnavailable && <p className="payment-confirmation" role="status">部分合同暂无法核对结算额，请人工核对。</p>}
        {phase !== 'saved' && shownContext?.available && <PaymentTerms rows={shownContext.rows} notices={rows} amount={draftAmount} scale={scale} height={allocated.terms} onMetrics={setTermsMetrics} />}
        {confirming && <p className="payment-confirmation" role="alert">{checked?.available ? '该合同存在未满账期的发票，请核对本次付款。仍要继续付款吗？' : '本次未完成账期判断，请按合同人工核对后决定是否继续付款。'}</p>}
      </>}
      {error && <p className="notice" role="alert">{error}</p>}
      {refreshFailed && <p className="notice" role="alert">{phase === 'saved' ? '付款已登记，列表尚待重读核对。' : '列表重读失败，提交结果尚未核实，请到付款流水核对，勿重复付款。'}<Button htmlType="button" onClick={() => void reread()}>重读核对</Button></p>}
    </div>
    <div className="notice-pay-validation-status" role="status">{amountStatus}</div>
    <div className="dialog-actions">
      {phase === 'saved' && <Link className="notice-pay-ledger" to="/ledger" onClick={closing.requestClose}>查看付款流水</Link>}
      {!confirming && <Button htmlType="button" disabled={busy} onClick={closing.requestClose}>{phase === 'saved' ? '关闭' : '取消'}</Button>}
      {phase === 'uncertain' && <Button htmlType="button" onClick={() => void reread()}>重读列表核对</Button>}
      {(editable || phase === 'checking' || phase === 'sending') && <Button htmlType="button" type="primary" loading={busy}
        disabled={blocked||query.isPending||query.isFetching||query.isError||context.isPending||context.isFetching||context.isError||!date||invalid||Boolean(missing.length)||!targets.length}
        onClick={() => void submit()}>确认付款</Button>}
      {confirming && <>
        <Button htmlType="button" disabled={busy} onClick={() => { confirmed.current=null;setPhase('edit'); }}>返回修改</Button>
        <Button htmlType="button" type="primary" loading={busy} disabled={blocked} onClick={() => void continuePayment()}>继续付款</Button>
      </>}
      {busy && <span role="status">{phase === 'checking' ? '正在核对合同账期…' : '正在提交…'}</span>}
    </div>
  </DialogContents></BusinessModal>;
}
