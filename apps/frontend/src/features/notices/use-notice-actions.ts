import { useEffect, useRef, useState } from 'react';
import type { Dispatch, RefObject, SetStateAction } from 'react';
import App from 'antd/es/app';
import { useQueryClient } from '@tanstack/react-query';
import type { UseQueryResult } from '@tanstack/react-query';
import type { GridApi } from 'ag-grid-community';
import { ApiError, confirmWrite, decodeBase64, record, requestJson, saveBlob, uncertainWrite } from '@/shared/api/api';
import type { Identity, Project } from '@/shared/api/api';
import { resetNoticeTodos } from '@/shared/api/notice-todos';
import { readHistory } from '@/shared/history/history';
import { timeRange } from '@/shared/ui/time-picker';
import { body, cents, decimal, noticePrintRows, receipt, submitNoticeAction } from './notices-api';
import type { NoticeRow } from './notices-api';
import { noticeListQuery } from './notice-list';
import { manualDraft } from './notice-maintenance';
import type { Draft } from './notice-maintenance';
import { amount } from './notice-payment';
import type { PayOverride } from './notice-payment';
import { recoverNoticePrint } from './notice-print';
import type { BatchView } from './notice-print';
import type { NoticeDialogState, NoticeFilters, PickedNotices, PrintState, SinglePrintSelection } from './notice-types';

export function useNoticeActions({
  me,
  active,
  blocked,
  query,
  projects,
  api,
  pageRoot,
  mounted,
  lock,
  filters,
  setFilters,
  setSearch,
  picked,
  pasteOrder,
  setSelection,
  clearSelection,
  sourceRows,
  scope,
  shown,
  shownIds,
  needle,
  selected,
  selectedPay,
  searchBusy,
  payDrafts,
  setPayOverrides,
  setPayError,
  setPayIds,
  draftRef,
  setDraft,
  draftUncertain,
  setDraftUncertain,
  setDraftChecked,
  pendingFocus,
  setFocusId,
  setMaintenance,
  busy,
  setBusy,
  setWarning,
  setError,
}: {
  me: Identity | null;
  active: boolean;
  blocked: boolean;
  query: UseQueryResult<NoticeRow[]>;
  projects: UseQueryResult<Project[]>;
  api: RefObject<GridApi<NoticeRow> | null>;
  pageRoot: RefObject<HTMLDivElement | null>;
  mounted: RefObject<boolean>;
  lock: RefObject<boolean>;
  filters: NoticeFilters;
  setFilters: Dispatch<SetStateAction<NoticeFilters>>;
  setSearch: (value: string) => void;
  picked: PickedNotices;
  pasteOrder: Set<number>;
  setSelection: Dispatch<SetStateAction<{ picked: PickedNotices; pasteOrder: Set<number> }>>;
  clearSelection: () => void;
  sourceRows: NoticeRow[];
  scope: NoticeRow[];
  shown: NoticeRow[];
  shownIds: Set<number>;
  needle: string;
  selected: NoticeRow[];
  selectedPay: NoticeRow[];
  searchBusy: boolean;
  payDrafts: RefObject<Record<number, PayOverride>>;
  setPayOverrides: Dispatch<SetStateAction<Record<number, PayOverride>>>;
  setPayError: Dispatch<SetStateAction<string>>;
  setPayIds: Dispatch<SetStateAction<number[] | null>>;
  draftRef: RefObject<Draft | null>;
  setDraft: Dispatch<SetStateAction<Draft | null>>;
  draftUncertain: boolean;
  setDraftUncertain: Dispatch<SetStateAction<boolean>>;
  setDraftChecked: Dispatch<SetStateAction<boolean>>;
  pendingFocus: RefObject<number>;
  setFocusId: Dispatch<SetStateAction<number>>;
  setMaintenance: Dispatch<SetStateAction<NoticeDialogState | null>>;
  busy: boolean;
  setBusy: Dispatch<SetStateAction<boolean>>;
  setWarning: Dispatch<SetStateAction<string>>;
  setError: Dispatch<SetStateAction<string>>;
}) {
  const { message, modal } = App.useApp();

  async function confirmCleanup(content: string) {
    if (!mounted.current) return false;
    const confirmed = await modal.confirm({
      title: '撤销机械费核对记录？', content, okText: '确认撤销并继续', cancelText: '取消',
      okButtonProps: { danger: true }, autoFocusButton: 'cancel',
    });
    return confirmed && mounted.current;
  }
  const client = useQueryClient();
  const exportLock = useRef(false);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState('');
  const printLock = useRef(false);
  const [print, setPrint] = useState<PrintState | null>(null);
  const pendingPrintSelections = useRef(new Map<string, SinglePrintSelection>());
  const printOwner = me?.account ?? '';
  const recoveredPrintOwner = useRef('');

  function announce(text: string, needsAttention = false) {
    if (needsAttention) { message.destroy('notice-success'); setWarning(text); }
    else { void message.success({ key: 'notice-success', content: text, duration: 3 }); }
  }

  function observePrintBatch(batch: BatchView) {
    const selection = pendingPrintSelections.current.get(batch.batch_id);
    if (!selection || batch.mode !== 'print') return;
    const accepted = (batch.stage === 'dispatching' || batch.stage === 'done') && batch.total === 1
      && batch.items.some(item => item.notice_id === selection.noticeId && item.delivery_status === 'accepted');
    if (!accepted && batch.status === 'running') return;
    pendingPrintSelections.current.delete(batch.batch_id);
    if (!mounted.current || !accepted) return;
    setSelection(old => {
      if (old.picked.get(selection.noticeId) !== selection.originalPick) return old;
      const nextPicked = new Map(old.picked);
      nextPicked.delete(selection.noticeId);
      if (!old.pasteOrder.has(selection.noticeId)) return { ...old, picked: nextPicked };
      const order = new Set(old.pasteOrder);
      order.delete(selection.noticeId);
      return { picked: nextPicked, pasteOrder: order };
    });
  }

  async function recoverPrint(signal?: AbortSignal) {
    if (!printOwner || printLock.current) return;
    try {
      const resumed = await recoverNoticePrint(printOwner, signal);
      if (signal?.aborted || !mounted.current) return;
      recoveredPrintOwner.current = printOwner;
      if (!resumed) {
        if (!signal) void message.info('当前没有可查看的打印批次。');
        return;
      }
      if (printLock.current) return;
      printLock.current = true;
      setPrint({ mode: 'print', rows: query.data ?? [], resumed });
    } catch (failure) {
      if (signal?.aborted || !mounted.current || (failure instanceof DOMException && failure.name === 'AbortError')) return;
      if (!signal) void message.error(failure instanceof Error ? failure.message : '无法读取原打印批次，请重试。');
    }
  }

  useEffect(() => {
    if (!active || blocked || !printOwner || recoveredPrintOwner.current === printOwner) return;
    const attempt = new AbortController();
    void recoverPrint(attempt.signal);
    return () => attempt.abort();
  }, [active, blocked, printOwner]);

  async function refresh(targetScope: 'notice' | 'ownership' = 'notice') {
    void resetNoticeTodos(client);
    await client.invalidateQueries({ refetchType: 'none' });
    void client.refetchQueries({ queryKey: ['mechanical-reconciliation'], type: 'active' });
    await client.cancelQueries({ queryKey: ['notices'], exact: true });
    const data = await client.fetchQuery({ ...noticeListQuery, staleTime: 0 });
    if (targetScope === 'ownership') await projects.refetch({ throwOnError: true });
    if (me) {
      const queryKey = ['history', `${me.id}:${me.account}`];
      await client.cancelQueries({ queryKey, exact: true });
      await client.fetchQuery({ queryKey, staleTime: 0, queryFn: async ({ signal }) => readHistory(await requestJson('/api/history/status', { signal })) });
    }
    return data;
  }

  function openManualLink(targetId: number) {
    const row = sourceRows.find(item => item.notice_id === targetId);
    if (!row || row.is_excluded || row.is_revoked || row.category !== 'jc') return false;
    setMaintenance({ kind: 'link', row });
    return true;
  }

  function openPayment(batchUnavailable: boolean, draft: Draft | null) {
    if (batchUnavailable || !selectedPay.length || draft) return;
    const updates: Record<number, PayOverride> = {};
    for (const row of selectedPay) {
      const input = payDrafts.current[row.notice_id];
      if (!input || input.basis !== `${row.amount_approved}:${row.amount_paid}`) continue;
      const value = input.value.trim() ? amount(input.value) : decimal(cents(row.amount_approved) - cents(row.amount_paid));
      if (value === null) {
        setPayError(`${row.bill_no}：付款金额不合法，请修改后再付款。`);
        const node = api.current?.getRowNode(String(row.notice_id));
        if (node) api.current?.ensureNodeVisible(node, 'middle');
        api.current?.ensureColumnVisible('pay_amount');
        requestAnimationFrame(() => pageRoot.current?.querySelector<HTMLInputElement>(`[data-pay-notice="${row.notice_id}"]`)?.focus());
        return;
      }
      updates[row.notice_id] = { ...input, value };
    }
    for (const row of selectedPay) delete payDrafts.current[row.notice_id];
    if (Object.keys(updates).length) setPayOverrides(old => ({ ...old, ...updates }));
    setPayError('');
    setPayIds([...picked.keys()]);
  }

  function cancelDraft() {
    draftRef.current = null;
    setDraft(null);
    setDraftUncertain(false);
    setDraftChecked(false);
  }

  function begin(unavailable: boolean, row?: NoticeRow) {
    if (unavailable || draftRef.current || (row && searchBusy)) return;
    const next = manualDraft(row);
    if (!row && filters.period !== '全部') next.doc_date = timeRange(filters.period).dateFrom;
    draftRef.current = next;
    setDraft(next);
    setFilters(f => ({ ...f, period: next.doc_date.slice(0, 7), category: '', approval: '', paid: '', link: '' }));
    setSearch('');
    if (row) {
      pendingFocus.current = row.notice_id;
      setFocusId(row.notice_id);
      api.current?.ensureNodeVisible(node => node.data?.notice_id === row.notice_id, 'middle');
    }
  }

  async function saveDraft(unavailable: boolean) {
    const currentDraft = draftRef.current;
    if (!currentDraft || draftUncertain || unavailable || lock.current) return;
    lock.current = true; setBusy(true); setError(''); setWarning(''); message.destroy('notice-success'); let saved = false;
    try {
      const result = await submitNoticeAction('/api/m03/actions/manual-save', currentDraft, confirmCleanup);
      if (!result) return;
      const { value } = result;
      if (!mounted.current) return;
      confirmWrite(record(value) && value.ok === true && typeof value.row_id === 'string' && /^[1-9]\d*$/.test(value.row_id) && Number.isSafeInteger(Number(value.row_id)) && typeof value.message === 'string', '保存结果待核实，请重读列表核对，勿重复新增。');
      saved = true;
      const id = record(value) ? Number(value.row_id) : 0;
      cancelDraft();
      const text = receipt(value);
      setFilters(f => ({ ...f, period: currentDraft.doc_date.slice(0, 7), category: '', approval: '', paid: '', link: '', projects: f.projects.length && !f.projects.includes(Number(currentDraft.ownership_id)) ? [...f.projects, Number(currentDraft.ownership_id)] : f.projects }));
      setSearch('');
      pendingFocus.current = id;
      setFocusId(id);
      await refresh();
      announce(text);
    } catch (failure) {
      if (!mounted.current) return;
      const unknown = !saved && uncertainWrite(failure);
      setDraftUncertain(unknown);
      setDraftChecked(false);
      setError(`${saved ? '已保存，但列表尚待重读核对，勿重复新增。' : unknown ? '保存结果待核实，草稿已保留；勿重复新增。' : '保存失败，草稿已保留。'}${failure instanceof Error ? failure.message : '请重试。'}`);
    } finally { lock.current = false; setBusy(false); }
  }

  async function action(actionsUnavailable: boolean, path: string, payload: unknown, clear = false): Promise<boolean> {
    if (actionsUnavailable || lock.current) return false;
    lock.current = true; setBusy(true); setError(''); setWarning(''); message.destroy('notice-success'); let saved = false;
    try {
      const result = await submitNoticeAction(path, payload, confirmCleanup);
      if (!result) return false;
      const { value } = result;
      saved = true;
      if (!mounted.current) return false;
      const text = receipt(value), attention = record(value) && typeof value.warning === 'string' ? value.warning : '';
      if (clear) clearSelection();
      await refresh();
      if (attention) announce(attention, true);
      else if (path !== '/api/m03/actions/stat' && path !== '/api/m03/actions/manual-save') announce(text);
      return true;
    } catch (failure) {
      if (mounted.current) setError(`${saved ? '操作已完成，但读取失败；请重读核对，勿重复操作。' : ''}${failure instanceof Error ? failure.message : '操作未完成，请重试。'}`);
      return saved;
    } finally { lock.current = false; if (mounted.current) setBusy(false); }
  }

  function startPrint(actionsUnavailable: boolean, draft: Draft | null, mode: 'print' | 'pdf') {
    if (actionsUnavailable || printLock.current || !picked.size || draft) return;
    const grid = api.current;
    const orderedRows = noticePrintRows(selected, pasteOrder, grid?.isDestroyed() ? null : grid);
    printLock.current = true;
    const row = orderedRows[0];
    const originalPick = row && picked.get(row.notice_id);
    const single = mode === 'print' && picked.size === 1 && orderedRows.length === 1 && row && originalPick
      ? { noticeId: row.notice_id, originalPick } : undefined;
    const hiddenIds = new Set(needle ? scope.filter(item => picked.has(item.notice_id) && !shownIds.has(item.notice_id)).map(item => item.notice_id) : []);
    setPrint({ mode, rows: orderedRows, hiddenIds, ...(single ? { single } : {}) });
  }

  async function exportExcel(actionsUnavailable: boolean) {
    if (actionsUnavailable || !shown.length || exportLock.current) return;
    const ids = new Set<number>();
    const grid = api.current;
    if (grid && !grid.isDestroyed()) grid.forEachNodeAfterFilterAndSort(({ data }) => {
      if (data && shownIds.has(data.notice_id)) ids.add(data.notice_id);
    });
    for (const row of shown) ids.add(row.notice_id);
    exportLock.current = true; setExporting(true); setExportError('');
    try {
      const value = await requestJson('/api/m03/notices/export', { method: 'POST', ...body({ ids: [...ids] }) });
      if (!mounted.current) return;
      if (!record(value) || typeof value.filename !== 'string' || typeof value.content_b64 !== 'string' || !Number.isSafeInteger(value.rows)) {
        throw new ApiError('导出结果不完整，请重试。');
      }
      saveBlob(new Blob([decodeBase64(value.content_b64)], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }), value.filename);
      announce(`已导出 ${value.rows} 条通知书。`);
    } catch (failure) {
      if (mounted.current) setExportError(failure instanceof Error ? failure.message : '导出失败，请重试。');
    } finally {
      exportLock.current = false;
      if (mounted.current) setExporting(false);
    }
  }

  function closePrint() { printLock.current = false; setPrint(null); }

  return {
    announce,
    print,
    printOwner,
    pendingPrintSelections,
    observePrintBatch,
    recoverPrint,
    closePrint,
    startPrint,
    refresh,
    openManualLink,
    openPayment,
    cancelDraft,
    begin,
    saveDraft,
    action,
    exporting,
    exportError,
    exportExcel,
    busy,
  };
}
