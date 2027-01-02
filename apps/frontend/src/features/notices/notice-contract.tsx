import * as v from 'valibot';
import { Link } from 'react-router';
import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
import Input from 'antd/es/input';
import Segmented from 'antd/es/segmented';
import {
  allocationSummary, allocationsChanged, currentAllocations, fillRemainingAllocation,
  isIncluded, linkPayload, matchesCandidateFilter, moveAllocation, pinCurrentCandidates,
  remainingForRow, sameSupplier, selectSingleContract, toggleContract,
} from './notice-contract-allocations';
import { Virtuoso } from 'react-virtuoso';
import type { Components } from 'react-virtuoso';
import { BusinessModal } from '@/shared/ui/business-modal';
import { DialogHeading, DiscardConfirmation } from '@/shared/ui/dialog-close';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ApiError, record, requestJson, uncertainWrite } from '@/shared/api/api';
import { body, cents, decimal, money, receipt } from './notices-api';
import type { NoticeRow } from './notices-api';
import { SupplierStep } from './notice-supplier-step';
import type { Allocation, Candidate } from './notice-contract-types';

const textSchema = v.string();
const nullableText = v.nullable(textSchema);
const candidateResponse = v.looseObject({
  current_links: v.exactOptional(v.array(v.object({
    contract_id: v.number(), alloc_order: v.number(), alloc_amount: v.nullable(v.pipe(v.string(), v.regex(/^\d+(?:\.\d{1,2})?$/))),
  }))),
  current_contract_id: v.nullable(v.number()), notice_amount: textSchema, supplier: textSchema, read_only: v.boolean(),
  rows: v.array(v.looseObject({
    id: v.number(),
    tag: v.exactOptional(textSchema),
    ...v.entriesFromList(['contract_no', 'date', 'supplier', 'material', 'contract_amt', 'inv_sum',
      'trade_inv_sum', 'pay_sum', 'debt', 'supplier_uninvoiced'], textSchema),
    ...v.entriesFromList(['trade_co', 'trade_contract_amt', 'trade_uninvoiced'], nullableText),
    invoices: v.array(v.looseObject({ id: v.number(), kind: textSchema, date: textSchema, amount: textSchema })),
    recommendation: v.looseObject({
      reasons: v.array(v.looseObject({
        kind: textSchema, text: textSchema, amounts: v.exactOptional(v.array(textSchema)), prior_amount: v.exactOptional(textSchema),
        invoice_total: v.exactOptional(textSchema), notice_codes: v.exactOptional(v.array(textSchema)),
      })),
      invoice_side: textSchema, combination_limited: v.boolean(),
    }),
  })),
});

interface Props { row: NoticeRow; blocked: boolean; close: () => void; refresh: () => Promise<NoticeRow[]>; announce: (message: string) => void }
const contractName = (candidate: Candidate) => candidate.material.trim() || '材料名称未填';
const hasTradeSide = (candidate: Candidate) => Boolean(candidate.trade_co || candidate.invoices.some(invoice => invoice.kind === 'trade'));
const candidateList: Components<Candidate, string> = {
  List: ({ context, ...props }) => <div {...props} role="list" aria-label={context} />,
  Item: ({ context: _context, item: _item, ...props }) => <div {...props} role="listitem" />,
};

const COMPACT_INVOICE_PREVIEW = 5;

function InvoiceRows({ invoices, label }: { invoices: Candidate['invoices']; label: string }) {
  if (!invoices.length) return <p className="contract-invoice-empty">未录入发票</p>;
  const head = invoices.slice(0, COMPACT_INVOICE_PREVIEW);
  const tail = invoices.slice(COMPACT_INVOICE_PREVIEW);
  const renderRows = (rows: Candidate['invoices']) => rows.map(invoice => (
    <tr key={invoice.id}>
      <td>{invoice.date || '日期未填'}</td>
      <td className="money">{money(invoice.amount)}</td>
    </tr>
  ));
  return <div className="contract-invoices">
    <table className="contract-invoice-table" aria-label={label}>
      <thead><tr><th>发票日期</th><th className="money">金额（元）</th></tr></thead>
      <tbody>{renderRows(head)}</tbody>
    </table>
    {tail.length > 0 && <details className="contract-invoice-more">
      <summary>展开其余 {tail.length} 笔发票</summary>
      <table className="contract-invoice-table" aria-label={`${label}（更多）`}>
        <tbody>{renderRows(tail)}</tbody>
      </table>
    </details>}
  </div>;
}

function InvoiceSide({ candidate, kind, showLedger }: { candidate: Candidate; kind: 'supplier' | 'trade'; showLedger: boolean }) {
  const invoices = candidate.invoices.filter(invoice => invoice.kind === kind);
  const trade = kind === 'trade', name = trade ? '贸易公司' : '供应商';
  const uninvoiced = trade ? candidate.trade_uninvoiced : candidate.supplier_uninvoiced;
  const contractAmt = trade ? candidate.trade_contract_amt : candidate.contract_amt;
  const invoiceSum = trade ? candidate.trade_inv_sum : candidate.inv_sum;
  return <div className="contract-invoice-side">
    {hasTradeSide(candidate) && <p className="contract-trade-name">{name}：{trade ? candidate.trade_co || '名称未填' : candidate.supplier}</p>}
    <dl className="contract-amounts">
      <div><dt>{name}合同额</dt><dd>{contractAmt === null ? '未确定' : `${money(contractAmt)} 元`}</dd></div>
      <div><dt>发票合计</dt><dd>{money(invoiceSum)} 元</dd></div>
      <div>
        <dt>{uninvoiced === null ? '未开票' : cents(uninvoiced) < 0n ? '超开票' : '未开票'}</dt>
        <dd>{uninvoiced === null ? '未确定' : `${money(uninvoiced.replace(/^-/, ''))} 元`}</dd>
      </div>
      {showLedger && <>
        <div><dt>已付</dt><dd>{money(candidate.pay_sum)} 元</dd></div>
        <div><dt>当前欠款</dt><dd>{money(candidate.debt)} 元</dd></div>
      </>}
    </dl>
    <InvoiceRows invoices={invoices} label={`${contractName(candidate)}${name}发票明细`} />
  </div>;
}

function Recommendation({ candidate, amount }: { candidate: Candidate; amount: string }) {
  const { reasons, combination_limited } = candidate.recommendation;
  return <div className="contract-reasons">{reasons.map((reason,index) => <div key={index}><span>{reason.text}</span>{reason.kind === 'invoice' && reason.amounts && <strong>{reason.amounts.map(money).join(' + ')} = {money(amount)} 元</strong>}{reason.kind === 'combined_notices' && reason.prior_amount && reason.invoice_total && <><strong>{money(reason.prior_amount)} + {money(amount)} = {money(reason.invoice_total)} 元</strong><small>{reason.notice_codes?.join('、')}</small></>}</div>)}{combination_limited && <small>超过12笔，仅比较单笔和全部发票合计。</small>}</div>;
}

function AllocationPanel({ selected, approved, update, disabled, submitted, validationError, fieldPrefix }: {
  selected: Allocation[]; approved: string; update: (next: Allocation[]) => void;
  disabled: boolean; submitted: boolean; validationError: string; fieldPrefix: string;
}) {
  const [blurred, setBlurred] = useState<Set<number>>(new Set());
  const { total, remaining, amounts } = allocationSummary(selected, approved);
  const missingCount = amounts.filter(item => item === null).length;
  const difference = money(decimal(remaining < 0n ? -remaining : remaining));
  const balanced = remaining === 0n && missingCount === 0;
  const badgeText = missingCount > 0
    ? `待填 ${missingCount} 项`
    : remaining > 0n ? `还差 ${difference} 元` : remaining < 0n ? `超出 ${difference} 元` : '已平衡';
  return <section className="contract-allocations" aria-label="多合同分配与冲抵顺序">
    <div className="allocation-head">
      <strong>多合同分配与冲抵顺序</strong>
      <span className={`allocation-badge${balanced ? ' is-balanced' : ' is-unbalanced'}`}>{badgeText}</span>
    </div>
    {validationError && <p className="allocation-error" role="alert">{validationError}</p>}
    <dl className="allocation-totals">
      <div><dt>{missingCount > 0 ? '已填合计' : '已分配合计'}</dt><dd>{money(decimal(total))} 元</dd></div>
      <div><dt>审批金额</dt><dd>{money(approved)} 元</dd></div>
    </dl>
    <ol>{selected.map(({ candidate, amount }, i) => {
      const invalid = amounts[i] === null && (submitted || blurred.has(candidate.id));
      const rowFill = remainingForRow(selected, i, approved);
      const canFill = !disabled && rowFill > 0n && amounts[i] !== rowFill;
      const id = fieldPrefix + i;
      return <li key={candidate.id}>
        <div className="allocation-item-head">
          <div className="allocation-item-title">
            <span className="allocation-order">{i + 1}</span>
            <label htmlFor={id}>
              <strong>{contractName(candidate)}</strong>
              <span>{candidate.contract_no || '合同号未填'}</span>
            </label>
          </div>
          <div className="allocation-actions">
            <Button htmlType="button" size="small" disabled={disabled || !i} onClick={() => update(moveAllocation(selected,i,-1))}>上移</Button>
            <Button htmlType="button" size="small" disabled={disabled || i === selected.length - 1} onClick={() => update(moveAllocation(selected,i,1))}>下移</Button>
            <Button htmlType="button" size="small" disabled={disabled} onClick={() => update(toggleContract(selected,candidate,approved))}>移除</Button>
          </div>
        </div>
        <div className="allocation-item-input">
          <div className="allocation-input-row">
            <Input id={id} name={`allocation-${candidate.id}`} required inputMode="decimal" disabled={disabled}
              value={amount} aria-invalid={invalid} aria-describedby={invalid ? id + '-error' : undefined}
              status={invalid ? 'error' : ''} placeholder="输入分配金额"
              onBlur={() => setBlurred(previous => new Set(previous).add(candidate.id))}
              onChange={event => update(selected.map((item, index) => index === i
                ? { ...item, amount: event.target.value, edited: true } : item))} />
            {canFill && <Button htmlType="button" size="small" className="allocation-fill-btn" onClick={() => update(fillRemainingAllocation(selected, i, approved))}>填入余款</Button>}
          </div>
          {invalid && <small id={id + '-error'}>金额须大于 0，最多两位小数。</small>}
        </div>
      </li>;
    })}</ol>
    <p className="allocation-foot">部分付款按以上顺序依次冲抵；事后可重新打开调整。</p>
  </section>;
}

export function ContractDialog({ row, blocked, close, refresh, announce }: Props) {
  const lock = useRef(false), decisionTitle = useRef<HTMLHeadingElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const fieldPrefix = useId();
  const [draft,setDraft] = useState<Allocation[] | null>(null);
  const [splitMode,setSplitMode] = useState(false);
  const [keyword,setKeyword] = useState('');
  const [submitted,setSubmitted] = useState(false);
  const [validationError,setValidationError] = useState('');
  const [decision,setDecision] = useState<'none'|'discard'|'unlink'>('none');
  const [step,setStep] = useState(row.has_link ? 2 : 1), [supplier,setSupplier] = useState(row.jc_supplier);
  const initialSupplier = useRef(row.jc_supplier), supplierBaseline = useRef(row.jc_supplier), supplierEdited = useRef(false), stepHeading = useRef<HTMLHeadingElement>(null);
  const [busy,setBusy] = useState(false), [saved,setSaved] = useState(false), [error,setError] = useState('');
  const query = useQuery({ queryKey: ['notice-maintenance','link',row.notice_id,row.bill_no,'all-suppliers'], enabled: !blocked, staleTime: 0, refetchOnMount: 'always', refetchOnWindowFocus: false, retry: false, queryFn: async ({signal}) => {
    const value = await requestJson(`/api/m11/link-recommendations?notice_id=${row.notice_id}&supplier=`,{signal});
    if (!v.is(candidateResponse, value)) throw new ApiError('合同候选读取不完整，请重读。');
    return { ...value, initial: currentAllocations(value) };
  } });
  const matches = useQuery({ queryKey: ['notice-maintenance','sup-match',row.notice_id,row.bill_no], enabled: !blocked && !row.is_revoked && !row.is_excluded && row.category === 'jc', refetchOnWindowFocus: false, retry: false, queryFn: async ({signal}) => {
    const value = await requestJson('/api/m03/actions/sup-match',{method:'POST',signal,...body({notice_id:row.notice_id})});
    if (!record(value) || !Array.isArray(value.pool) || !value.pool.every(x => typeof x === 'string') || !Array.isArray(value.cands) || !value.cands.every(x => typeof x === 'string') || typeof value.level_name !== 'string') throw new ApiError('供应商候选读取不完整，请重读。');
    return value as {pool:string[];cands:string[];level:number;level_name:string};
  } });
  const data = query.data, initial = data?.initial ?? [], selected = draft ?? initial;
  const current = initial[0]?.candidate, chosen = selected.length === 1 ? selected[0]!.candidate : undefined;
  const approved = data?.notice_amount ?? row.amount_approved;
  const changed = allocationsChanged(initial, selected);
  const currentIds = useMemo(() => new Set(initial.map(item => item.candidate.id)), [initial]);
  const readOnly = row.is_revoked || row.is_excluded || row.category !== 'jc' || Boolean(data?.read_only);
  const supplierRows = useMemo(
    () => pinCurrentCandidates(
      data?.rows.filter(candidate => currentIds.has(candidate.id) || !supplier.trim() || candidate.supplier.trim() === supplier.trim()) ?? [],
      currentIds,
    ),
    [data?.rows, currentIds, supplier],
  );
  const visibleRows = useMemo(
    () => supplierRows.filter(candidate => matchesCandidateFilter(candidate, keyword)),
    [supplierRows, keyword],
  );
  const multiActive = !readOnly && (splitMode || selected.length > 1 || (draft === null && initial.length > 1));
  const dirty = !saved && (supplier.trim() !== supplierBaseline.current || changed);

  useEffect(() => {
    if (!supplierEdited.current && !initialSupplier.current && matches.data?.cands.length === 1) {
      supplierBaseline.current=matches.data.cands[0]!;setSupplier(supplierBaseline.current);
    }
  }, [matches.data]);
  useEffect(() => {
    if (initial.length > 1) setSplitMode(true);
  }, [initial.length]);

  function openDecision(next: 'discard' | 'unlink') {
    const active = globalThis.document?.activeElement;
    previousFocus.current = active instanceof HTMLElement ? active : null;
    setDecision(next);
  }
  function resumeFromDecision() {
    setDecision('none');
    const target = previousFocus.current;
    previousFocus.current = null;
    if (target) {
      requestAnimationFrame(() => {
        if (target.isConnected && !target.closest('[hidden],[inert]')) target.focus({ preventScroll: true });
      });
    }
  }
  function chooseSupplier(value: string) {
    supplierEdited.current = true;setSupplier(value);
    if (value.trim() && selected.some(item => item.candidate.supplier.trim() !== value.trim())) updateSelection([]);
  }
  function goStep(value: number) { setStep(value); }

  const modifying = initial.length > 0, unavailable = blocked || busy || saved || query.isFetching || !data;
  useEffect(() => {
    if (decision === 'unlink') decisionTitle.current?.focus();
  }, [decision]);
  useEffect(() => {
    if (decision === 'none') stepHeading.current?.focus();
  }, [step]);
  function requestClose() { if (busy || saved) return; if (dirty) openDecision('discard'); else close(); }
  async function save(action: 'link'|'unlink'|'supplier' = 'link') {
    if (unavailable || lock.current || action !== 'unlink' && readOnly || action === 'supplier' && modifying || action === 'link' && (!changed || !selected.length)) return;
    const payload = action === 'link' ? linkPayload(row.notice_id, selected, approved)
      : action === 'supplier' ? {notice_id:row.notice_id, supplier:supplier.trim()} : {notice_id:row.notice_id};
    if (!payload) {
      setSubmitted(true);
      const { amounts, remaining } = allocationSummary(selected, approved);
      const index = amounts.indexOf(null);
      setValidationError(index >= 0 ? '请补全每份合同大于 0 的分配金额。' : remaining ? '分配合计须等于审批金额。' : '多合同分配须选择同一供应商。');
      const targetId = fieldPrefix + (index < 0 ? 0 : index);
      requestAnimationFrame(() => {
        const targetEl = document.getElementById(targetId);
        targetEl?.scrollIntoView({ block: 'center' });
        targetEl?.focus();
      });
      return;
    }
    lock.current=true;setBusy(true);setError('');setValidationError('');let written=false;
    try {
      const result = await requestJson(action === 'supplier' ? '/api/m03/actions/jc-supplier' : action === 'unlink' ? '/api/m11/unlink' : '/api/m11/link',{method:'POST',...body(payload)});
      written=true;setSaved(true);announce(receipt(result));await refresh();close();
    } catch (failure) {
      setDecision('none');
      const unknown=uncertainWrite(failure);
      if(unknown)setSaved(true);
      setError(`${written ? '关联已保存，列表尚待重读核对，勿重复保存。' : unknown ? '关联结果待核实，请重读核对，勿重复保存。' : ''}${failure instanceof Error ? failure.message : '关联未保存，请重试。'}`);
    }
    finally { lock.current=false;setBusy(false); }
  }
  async function readBack() {
    if (busy || lock.current) return;
    lock.current=true;setBusy(true);
    try {
      const latest=await refresh();
      const actual=latest.find(item => item.notice_id === row.notice_id && item.bill_no === row.bill_no);
      if (!actual) throw new Error('未读到本条通知书，请继续核对。');
      announce(`已重读核对：${actual.has_link ? '已关联合同' : '未关联合同'}，${actual.jc_supplier || '供应商未录入'}`);
      close();
    } catch (failure) { setError(`结果仍待核实，请重读核对。${failure instanceof Error ? failure.message : ''}`); }
    finally {lock.current=false;setBusy(false);}
  }
  const candidateLabel = modifying ? '选择拟换合同' : '选择关联合同';
  function updateSelection(next: Allocation[]) {
    setDraft(next);
    setError('');
    setValidationError('');
    if (next.length !== selected.length) setSubmitted(false);
  }
  function switchMode(mode: 'single' | 'multi') {
    const nextMulti = mode === 'multi';
    setSplitMode(nextMulti);
    setValidationError('');
    if (!nextMulti && selected.length > 1) {
      updateSelection([{ candidate: selected[0]!.candidate, amount: approved }]);
    }
  }
  function handleCandidateToggle(candidate: Candidate) {
    if (multiActive) {
      updateSelection(toggleContract(selected, candidate, approved));
      return;
    }
    updateSelection(selectSingleContract(selected, candidate, approved));
  }
  function addToSplit(candidate: Candidate) {
    setSplitMode(true);
    updateSelection(toggleContract(selected, candidate, approved));
  }
  function renderCandidate(candidate: Candidate) {
    const isCurrent = currentIds.has(candidate.id);
    const isSelected = selected.some(item => item.candidate.id === candidate.id);
    const excludedTag = !isIncluded(candidate);
    const canJoinSplit = !readOnly && !isSelected && selected.length === 1 && sameSupplier(selected[0]!.candidate, candidate) && isIncluded(candidate) && isIncluded(selected[0]!.candidate);
    const cannotCombine = multiActive && !isSelected && selected.length > 0 && (!sameSupplier(selected[0]!.candidate, candidate) || excludedTag || !isIncluded(selected[0]!.candidate));
    const recommended = candidate.recommendation.reasons.length > 0;
    const combineHint = excludedTag || (selected.length > 0 && !isIncluded(selected[0]!.candidate))
      ? '多合同分配只能选择纳入台账的合同' : '多合同分配须选择同一供应商';
    const trade = hasTradeSide(candidate);
    return <div className="contract-candidate-item"><article className={`contract-candidate${isSelected ? ' is-selected' : ''}`}>
      <div className="contract-candidate-heading">
        {readOnly ? (
          <div className="contract-choice-readonly">
            <strong>{contractName(candidate)}</strong>
            <div className="contract-meta-line">
              <span>{candidate.contract_no || '合同号未填'}</span>
              <span>{candidate.date || '合同日期未填'}</span>
              <span>{candidate.supplier}</span>
            </div>
          </div>
        ) : (
          <Checkbox className="contract-choice" aria-label={`选择${contractName(candidate)}，${candidate.contract_no}`}
            checked={isSelected} disabled={unavailable || cannotCombine} onChange={() => handleCandidateToggle(candidate)}>
            <strong>{contractName(candidate)}</strong>
            <div className="contract-meta-line">
              <span>{candidate.contract_no || '合同号未填'}</span>
              <span>{candidate.date || '合同日期未填'}</span>
              <span>{candidate.supplier}</span>
            </div>
            {cannotCombine && <small className="contract-combine-hint">{combineHint}</small>}
          </Checkbox>
        )}
        <div className="contract-states">
          {!multiActive && canJoinSplit && (
            <Button htmlType="button" size="small" disabled={unavailable} onClick={() => addToSplit(candidate)}>加入多合同拆分</Button>
          )}
          {excludedTag && <span className="contract-state">不纳入</span>}
          {isCurrent && <span className="contract-state">当前关联</span>}
          {!readOnly && recommended && <span className="contract-state recommended">推荐</span>}
          {!readOnly && isSelected && <span className="contract-state selected">{modifying && !isCurrent && selected.length === 1 ? '拟换合同' : '已选择'}</span>}
        </div>
      </div>
      <div className={`contract-invoice-grid${trade ? ' has-trade' : ''}`}>
        <InvoiceSide candidate={candidate} kind="supplier" showLedger={!trade} />
        {trade && <InvoiceSide candidate={candidate} kind="trade" showLedger />}
      </div>
      <Recommendation candidate={candidate} amount={approved} />
    </article></div>;
  }

  const sameSingleCurrent = Boolean(modifying && !changed && selected.length === 1 && current && chosen && current.id === chosen.id);
  const canEnterSplitFromSummary = Boolean(!readOnly && chosen && isIncluded(chosen) && supplierRows.some(c => c.id !== chosen.id && sameSupplier(chosen, c) && isIncluded(c)));
  const modalClass = `project-dialog notice-dialog contract-dialog notice-association-dialog${decision === 'none' && step === 2 ? ' is-step-2' : ''}`;

  return <BusinessModal open={!blocked} layout="pane" className={modalClass} titleId="contract-dialog-title" requestClose={requestClose}>
    {decision === 'discard' ? (
      <DiscardConfirmation titleId="contract-dialog-title" closing={{busy,resume:resumeFromDecision,discard:close}} />
    ) : decision === 'unlink' ? (
      <div className="contract-decision">
        <DialogHeading ref={decisionTitle} tabIndex={-1} id="contract-dialog-title">解除当前 {initial.length} 份合同关联？</DialogHeading>
        <ul className="contract-decision-list">
          {initial.map(({ candidate }) => <li key={candidate.id}><strong>{contractName(candidate)}</strong><span>{candidate.contract_no || '合同号未填'}</span></li>)}
        </ul>
        <p>解除后保留原供应商线索，抓取自动关联和批量关联不再自动覆盖本条，可随时重新选择合同。</p>
        <div className="dialog-actions">
          <Button htmlType="button" disabled={busy} onClick={resumeFromDecision}>返回</Button>
          <Button htmlType="button" type="primary" danger loading={busy} disabled={unavailable} onClick={() => void save('unlink')}>确认解除</Button>
        </div>
      </div>
    ) : <>
      <div className="contract-fixed-header">
        <div className="dialog-close-heading contract-dialog-heading">
          <DialogHeading id="contract-dialog-title">供应商与合同关联</DialogHeading>
          <Button htmlType="button" className="dialog-close-button" aria-label="关闭合同关联" disabled={busy || saved} onClick={requestClose}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg></Button>
        </div>
        {!readOnly && <div className="association-steps"><span aria-current={step === 1 ? 'step' : undefined}>1. 确认供应商</span><span aria-current={step === 2 ? 'step' : undefined}>2. 选择合同</span><small>确认前不会改变现有关联</small></div>}
      </div>
      {step === 2 && <h3 className="association-step-heading" ref={stepHeading} tabIndex={-1}>选择合同</h3>}
      {readOnly && <p className="contract-readonly-banner" role="status">本条为只读状态，仅可查看或解除现有关联，供应商由当前合同确定。</p>}
      {step === 1 && !readOnly ? <SupplierStep row={row} supplier={supplier} choose={chooseSupplier} matches={matches.data} loading={matches.isLoading} error={matches.isError ? matches.error.message : ''} retry={() => void matches.refetch()} contracts={supplierRows} contractLoading={query.isFetching} contractError={query.isError ? query.error.message : ''} retryContracts={() => void query.refetch()} current={initial.map(item => item.candidate)} disabled={unavailable || readOnly} headingRef={stepHeading} /> : (
        <div className="contract-step2-pane">
          <section className="contract-list-pane" aria-label="可选合同列表">
            {data && supplierRows.length > 0 && (!readOnly || supplierRows.length > 1) && (
              <div className="contract-list-toolbar">
                <div className="contract-list-search">
                  <Input allowClear size="small" value={keyword} aria-label="筛选候选合同"
                    placeholder="按合同号、材料或供应商筛选" onChange={event => setKeyword(event.target.value)} />
                  <span className="contract-list-count">
                    {keyword.trim() ? `匹配 ${visibleRows.length} / ${supplierRows.length} 份` : `共 ${supplierRows.length} 份`}
                  </span>
                </div>
                {!readOnly && (
                  <Segmented size="small" value={multiActive ? 'multi' : 'single'}
                    disabled={unavailable}
                    options={[{ label: '单合同', value: 'single' }, { label: '多合同拆分', value: 'multi' }]}
                    onChange={value => switchMode(value as 'single' | 'multi')} />
                )}
              </div>
            )}
            {query.isPending ? <p role="status" className="contract-loading">正在读取合同与发票…</p> : query.isError ? <p role="alert" className="notice">{query.error.message}<Button htmlType="button" onClick={() => void query.refetch()}>重读候选</Button></p> : data && <>
              {visibleRows.filter(candidate => candidate.recommendation.reasons.some(reason => reason.kind === 'invoice')).length > 1 && <p className="contract-candidate-note">多份合同的发票金额均可对应，请核对材料和合同号。</p>}
              {supplierRows.length === 0 ? <p className="contract-empty">本项目、供应商下没有可选合同，请核对项目归属和供应商。</p>
                : visibleRows.length === 0 ? <p className="contract-empty">当前筛选条件下无匹配合同，可清空关键词查看全部 {supplierRows.length} 份合同。</p>
                : visibleRows.length <= 2 ? <ul className="contract-candidates" role="list" aria-label={candidateLabel}>
                  {visibleRows.map(candidate => <li key={candidate.id}>{renderCandidate(candidate)}</li>)}
                </ul> : <Virtuoso className="contract-candidates" style={{ height: '100%' }} components={candidateList}
                  context={candidateLabel} data={visibleRows} computeItemKey={(_index, candidate) => candidate.id}
                  itemContent={(_index, candidate) => renderCandidate(candidate)} />}
            </>}
          </section>
          <aside className="contract-workbench-pane" aria-label="通知书与关联摘要">
            <div className="contract-notice">
              <strong>{row.bill_name || row.bill_no}</strong>
              <div className="contract-notice-meta">
                <span>{row.project_display}</span>
                <span className="contract-bill-no">{row.bill_no}</span>
                <span>{data?.supplier || row.jc_supplier || '供应商未录入'}</span>
              </div>
              <dl className="contract-notice-facts">
                <div><dt>审批金额</dt><dd><strong>{money(approved)}</strong><small> 元</small></dd></div>
                <div><dt>统计付款</dt><dd><b>{money(row.stat_paid)}</b><small> 元</small></dd></div>
              </dl>
              {initial.length > 1 ? <div className="contract-current">
                <strong>当前关联 {initial.length} 份合同</strong>
                <ul>{initial.map(({ candidate, amount }) => <li key={candidate.id}><Link to={`/contracts?contract=${candidate.id}`}>{candidate.contract_no || contractName(candidate)}</Link><span>{money(amount)} 元</span></li>)}</ul>
              </div> : current && !sameSingleCurrent && <div className="contract-current">
                <span className="contract-state">当前关联</span>
                <strong>{contractName(current)}</strong>
                <span>{current.contract_no}</span>
                <Link to={`/contracts?contract=${current.id}`}>查看合同详情</Link>
              </div>}
            </div>
            {selected.length > 1 ? (
              <AllocationPanel selected={selected} approved={approved} update={updateSelection}
                disabled={unavailable || readOnly} submitted={submitted} validationError={validationError} fieldPrefix={fieldPrefix} />
            ) : chosen ? (
              <div className="notice-contract-summary" role="status">
                <div className="summary-head">
                  <span>{sameSingleCurrent ? '当前关联' : modifying ? '拟换合同' : '已选合同'}</span>
                  <span className="contract-match">
                    {cents(chosen.debt) === cents(row.stat_paid) ? '金额一致' : readOnly ? '金额与统计付款有差异' : '金额不一致，仍可关联'}
                  </span>
                </div>
                <strong>{contractName(chosen)}</strong>
                <div className="summary-subline">
                  <small>{chosen.contract_no || '合同号未填'}</small>
                  {sameSingleCurrent && current && <Link to={`/contracts?contract=${current.id}`}>查看合同详情</Link>}
                </div>
                <dl>
                  <div><dt>关联前欠款</dt><dd>{money(chosen.debt)} 元</dd></div>
                  <div><dt>本条统计付款</dt><dd>{money(row.stat_paid)} 元</dd></div>
                </dl>
                {!readOnly && canEnterSplitFromSummary && (
                  <div className="summary-split-hint">
                    <p className="summary-hint">{multiActive ? '已进入多合同拆分，继续勾选左侧同供应商纳入合同即可按金额分配。' : '需要拆给多份合同时，可切换到多合同拆分模式。'}</p>
                    {!multiActive && <Button htmlType="button" size="small" disabled={unavailable} onClick={() => switchMode('multi')}>拆分为多合同</Button>}
                  </div>
                )}
              </div>
            ) : (
              <p className="contract-workbench-empty">
                {multiActive
                  ? '多合同拆分模式：在左侧勾选 2 份及以上同供应商的纳入合同，在右侧分配金额与冲抵顺序。'
                  : '在左侧勾选 1 份合同直接关联；如需拆给多份同供应商合同，可切换上方「多合同拆分」。'}
              </p>
            )}
          </aside>
        </div>
      )}
      {error && <p className="notice" role="alert">{error}{saved && <Button htmlType="button" disabled={busy} onClick={() => void readBack()}>重读核对</Button>}</p>}
      <div className="dialog-actions contract-footer">
        {modifying && <Button className="contract-unlink-action" htmlType="button" danger disabled={unavailable} onClick={() => openDecision('unlink')}>解除当前关联</Button>}
        {step === 2 && !readOnly && <Button htmlType="button" disabled={busy || saved} onClick={() => goStep(1)}>上一步</Button>}
        {(!readOnly || step === 1) && <Button htmlType="button" disabled={busy || saved} onClick={requestClose}>{saved ? '请先重读核对' : '取消'}</Button>}
        {step === 1 && !readOnly ? <>
          {!modifying && <Button htmlType="button" disabled={unavailable || readOnly || supplier.trim() === initialSupplier.current} onClick={() => void save('supplier')}>记住供应商，稍后关联</Button>}
          <Button htmlType="button" type="primary" disabled={unavailable} onClick={() => goStep(2)}>下一步：选择合同</Button>
        </> : readOnly ? <Button htmlType="button" type="primary" disabled={busy || saved} onClick={requestClose}>{saved ? '请先重读核对' : '关闭'}</Button> : <Button htmlType="button" type="primary" disabled={unavailable || !selected.length || !changed} onClick={() => void save()}>{busy ? '正在保存…' : modifying ? '确认修改关联' : '确认关联'}</Button>}
      </div>
    </>}
  </BusinessModal>;
}
