import type { ReactNode } from 'react';
import { timeMatches } from '@/shared/ui/time-picker';
import type { OwnershipDocument } from '@/shared/ui/ownership';
import { live } from './notices-api';
import type { NoticeRow } from './notices-api';
import type { Draft } from './notice-maintenance';
import type { PayOverride } from './notice-payment';
import type { BatchView } from './notice-print';
import type { useNoticeCellSaves } from './notice-cell-save';

export interface NoticeFilters {
  onlyMissing?: boolean;
  period: string;
  projects: number[];
  category: string;
  approval: string;
  paid: string;
  link: string;
  pending: '' | 'ownership' | 'void';
}

export type NoticeDialogState =
  | { kind: 'delete' | 'link'; row: NoticeRow }
  | { kind: 'ownership'; document: OwnershipDocument };

export type PickedNotices = Map<number, symbol>;
export type SinglePrintSelection = { noticeId: number; originalPick: symbol };

export interface PrintState {
  mode: 'pdf' | 'print';
  rows: NoticeRow[];
  resumed?: BatchView;
  hiddenIds?: ReadonlySet<number>;
  single?: SinglePrintSelection;
}

export interface NoticeRenderState {
  viewFlows: (row: NoticeRow) => void;
  unavailable: boolean;
  searchBusy: boolean;
  shown: NoticeRow[];
  picked: PickedNotices;
  action: (path: string, payload: unknown, clear?: boolean) => Promise<boolean>;
  pick: (id: number, checked: boolean) => void;
  chooseAll: (checked: boolean) => void;
  draft: Draft | null;
  begin: (row?: NoticeRow) => void;
  saveDraft: () => Promise<void>;
  cancelDraft: () => void;
  open: (kind: NoticeDialogState['kind'], row: NoticeRow) => void;
  payOverrides: Record<number, PayOverride>;
  payDrafts: Record<number, PayOverride>;
  editPay: (row: NoticeRow, value: string | null) => void;
  setPay: (row: NoticeRow, value: string) => void;
  draftCell: (row: NoticeRow, field: keyof Draft, label: string) => ReactNode;
  openLedger: (path: string) => void;
}

export type StatCells = ReturnType<typeof useNoticeCellSaves>['cells'];
export type CategoryEditor = { host: HTMLDivElement; signal: AbortSignal; id: number; open: boolean };
export type StatisticsEditor = { id: number; trigger: HTMLButtonElement };

export const defaultNoticeFilters = (): NoticeFilters => ({
  period: '全部',
  projects: [],
  category: '',
  approval: '',
  paid: '未付清',
  link: '',
  pending: '',
});

export const isDraftRow = (row: NoticeRow | undefined, draft: Draft | null) =>
  Boolean(draft && row && (row.notice_id === -2 || String(row.notice_id) === draft.row_id));

export function scopeHit(r: NoticeRow, f: NoticeFilters): boolean {
  const arch = f.category === 'exclude';
  return timeMatches(f.period, r.doc_date) && (!f.projects.length || f.projects.includes(r.ownership_id ?? 0)) &&
    (!f.pending || (f.pending === 'ownership' ? !r.ownership_id : r.is_revoked)) &&
    (arch ? r.is_excluded || r.is_revoked : live(r) && (!f.category || f.category === r.category) && (!f.approval || f.approval === r.approve_status) && (!f.paid || f.paid === r.pay_status) && (!f.link || r.category === 'jc' && (f.link === 'yes' ? r.has_link : !r.has_link)));
}
