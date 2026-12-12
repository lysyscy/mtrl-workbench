import { useMemo, useRef } from 'react';
import { ApiError, uncertainWrite } from '@/shared/api/api';
import { saveNoticeAmount, money, noticeAmountLabels, noticeAmountMatches } from './notices-api';
import type { NoticeRow } from './notices-api';
import type { NoticeAmountField } from './notices-api';
import { useCellSaveQueue } from '@/shared/api/use-cell-save';

type Field = NoticeAmountField;
interface Draft { id: number; field: Field; value: string; revision: number; error: string }
export const noticeAmountKey = (id: number, field: Field) => `${id}:${field}`;

export function useNoticeCellSaves({ rows, enabled, canWrite, read }: {
  rows: NoticeRow[] | undefined; enabled: boolean; canWrite: boolean; read: () => Promise<NoticeRow[]>;
}) {
  const latest = useRef(rows), published = useRef(rows), revision = useRef(0), attempt = useRef<Draft | null>(null);
  if (published.current !== rows) { published.current = rows; latest.current = rows; }
  const saves = useCellSaveQueue<Draft, NoticeRow[]>({
    enabled, canWrite,
    read: async () => { const data = await read(); latest.current = data; return data; },
    write: async (draft, signal) => {
      attempt.current = draft;
      const row = latest.current?.find(item => item.notice_id === draft.id);
      if (!row || row.is_excluded || row.is_revoked || draft.field === 'amount_approved' && !row.is_manual) throw new ApiError('本条通知书已不可编辑，请核对后取消修改。', 409);
      try {
        await saveNoticeAmount(draft.id, draft.field, draft.value, signal);
      } catch (failure) { if (!uncertainWrite(failure)) attempt.current = null; throw failure; }
    },
    acknowledge: (current, submitted) => { attempt.current = null; return current.revision === submitted.revision ? undefined : current; },
    saved: () => '',
  }, { key: 'notice-cells', label: '通知书金额' });
  const { save, update, drafts, uncertain, busy, error } = saves;
  const cells = useMemo(() => ({
    drafts, disabled: !enabled || !canWrite, busy, uncertain, error, save, update,
    change: (row: NoticeRow, field: Field, value: string) => update((drafts, writing) => {
      const key = noticeAmountKey(row.notice_id, field), next = { ...drafts };
      if (!writing && value === row[field]) delete next[key];
      else next[key] = { id: row.notice_id, field, value, revision: ++revision.current, error: '' };
      return next;
    }),
    cancel: (key: string) => update((drafts, writing) => {
      const next = { ...drafts }, submitted = attempt.current;
      if (writing && submitted && key === noticeAmountKey(submitted.id, submitted.field)) next[key] = submitted;
      else delete next[key];
      return next;
    }),
  }), [drafts, enabled, canWrite, busy, uncertain, error, save, update]);
  function confirm() {
    if (!saves.verified || saves.busy || !enabled) return;
    saves.confirm('');
    saves.update(drafts => Object.fromEntries(Object.entries(drafts).filter(([, draft]) => {
      const actual = latest.current?.find(row => row.notice_id === draft.id);
      return !actual || !noticeAmountMatches(draft.value, actual[draft.field]);
    })));
    attempt.current = null;
  }
  const checking = { ...saves.drafts };
  if (attempt.current) { const key = noticeAmountKey(attempt.current.id, attempt.current.field); checking[key] ??= attempt.current; }
  const readback = saves.verified ? Object.entries(checking).map(([key, draft]) => {
    const row = latest.current?.find(item => item.notice_id === draft.id);
    return { key, bill: row?.bill_no ?? '通知书已不在列表', field: noticeAmountLabels[draft.field], input: draft.value,
      submitted: attempt.current?.id === draft.id && attempt.current.field === draft.field ? attempt.current.value : null,
      actual: row ? money(row[draft.field]) : '未读到' };
  }) : [];
  return { ...saves, cells, confirm, readback };
}
