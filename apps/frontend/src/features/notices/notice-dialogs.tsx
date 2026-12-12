import type { RefObject } from 'react';
import type { UseQueryResult } from '@tanstack/react-query';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import { OwnershipDialog } from '@/shared/ui/ownership';
import type { Identity, Project } from '@/shared/api/api';
import type { NoticeRow } from './notices-api';
import { NoticeFetch } from './notice-fetch';
import { NoticePaste } from './notice-paste';
import { AutoLinkDialog } from './notice-auto-link';
import { NoticeDeleteDialog } from './notice-maintenance';
import { ContractDialog } from './notice-contract';
import { NoticePayment } from './notice-payment';
import type { PayOverride } from './notice-payment';
import { NoticePrint, PrinterSettings } from './notice-print';
import type { BatchView } from './notice-print';
import { NoticeFlows } from './notice-flows';
import type { NoticeDialogState, PrintState, SinglePrintSelection } from './notice-types';

export function NoticePasteModal({
  open,
  blocked,
  close,
  read,
  apply,
  process,
}: {
  open: boolean;
  blocked: boolean;
  close: () => void;
  read: () => Promise<NoticeRow[]>;
  apply: (ids: number[]) => void;
  process: (ids: number[]) => void;
}) {
  return <DialogPresence>{open && <NoticePaste blocked={blocked} close={close} read={read} apply={apply} process={process} />}</DialogPresence>;
}

export function NoticeMaintenanceDialogs({
  autoIds,
  setAutoIds,
  maintenance,
  setMaintenance,
  blocked,
  gridRoot,
  refresh,
  announce,
  openManualLink,
}: {
  autoIds: number[] | null;
  setAutoIds: (ids: number[] | null) => void;
  maintenance: NoticeDialogState | null;
  setMaintenance: (state: NoticeDialogState | null) => void;
  blocked: boolean;
  gridRoot: RefObject<HTMLDivElement | null>;
  refresh: (scope?: 'notice' | 'ownership') => Promise<NoticeRow[]>;
  announce: (text: string, needsAttention?: boolean) => void;
  openManualLink: (noticeId: number) => boolean;
}) {
  return <>
    <DialogPresence>{autoIds && <AutoLinkDialog ids={autoIds} blocked={blocked} close={() => setAutoIds(null)}
      refresh={async () => { await refresh(); }} announce={announce} openManualLink={openManualLink} />}</DialogPresence>
    <DialogPresence>{maintenance?.kind === 'link' ? <ContractDialog row={maintenance.row} blocked={blocked} close={() => { const id = maintenance.row.notice_id; setMaintenance(null); requestAnimationFrame(() => gridRoot.current?.querySelector<HTMLButtonElement>(`[data-contract-notice="${id}"]`)?.focus({ preventScroll: true })); }} refresh={() => refresh()} announce={announce} />
      : maintenance?.kind === 'ownership' ? <OwnershipDialog document={maintenance.document} blocked={blocked} close={() => setMaintenance(null)} refresh={() => refresh('ownership')} announce={announce} />
        : maintenance && <NoticeDeleteDialog row={maintenance.row} blocked={blocked} close={() => setMaintenance(null)} refresh={() => refresh()} announce={announce} />}</DialogPresence>
  </>;
}

export function NoticeWorkspaceDialogs({
  me,
  blocked,
  scale,
  print,
  printOwner,
  query,
  pendingPrintSelections,
  mounted,
  observePrintBatch,
  closePrint,
  flowNotice,
  closeFlowNotice,
  printerOpen,
  closePrinter,
  payIds,
  projects,
  payOverrides,
  removePayId,
  closePay,
  paid,
  refresh,
  announce,
  fetchOpen,
  closeFetch,
}: {
  me: Identity | null;
  blocked: boolean;
  scale: number;
  print: PrintState | null;
  printOwner: string;
  query: UseQueryResult<NoticeRow[]>;
  pendingPrintSelections: RefObject<Map<string, SinglePrintSelection>>;
  mounted: RefObject<boolean>;
  observePrintBatch: (batch: BatchView) => void;
  closePrint: () => void;
  flowNotice: NoticeRow | null;
  closeFlowNotice: () => void;
  printerOpen: boolean;
  closePrinter: () => void;
  payIds: number[] | null;
  projects: UseQueryResult<Project[]>;
  payOverrides: Record<number, PayOverride>;
  removePayId: (id: number) => void;
  closePay: () => void;
  paid: (ids: number[]) => void;
  refresh: (scope?: 'notice' | 'ownership') => Promise<NoticeRow[]>;
  announce: (text: string, needsAttention?: boolean) => void;
  fetchOpen: boolean;
  closeFetch: () => void;
}) {
  return <>
    <DialogPresence>{print && <NoticePrint key={printOwner} rows={print.resumed ? (query.data ?? print.rows) : print.rows} hiddenIds={print.hiddenIds} scale={scale} mode={print.mode} owner={printOwner} resumed={print.resumed} blocked={blocked}
      printSelection={{
        start: batchId => { if (print.single) pendingPrintSelections.current.set(batchId, print.single); },
        observe: observePrintBatch,
        pending: batchId => mounted.current && pendingPrintSelections.current.has(batchId),
      }} close={closePrint} />}</DialogPresence>
    <DialogPresence>{flowNotice && <NoticeFlows notice={flowNotice} scale={scale} blocked={blocked} close={closeFlowNotice} />}</DialogPresence>
    <DialogPresence>{printerOpen && <PrinterSettings blocked={blocked} close={closePrinter} />}</DialogPresence>
    <DialogPresence>{payIds && <NoticePayment projects={projects.data ?? []} ids={payIds} overrides={payOverrides} blocked={blocked} remove={removePayId} close={closePay} paid={paid} refresh={async () => { await refresh(); }} announce={announce} />}</DialogPresence>
    <DialogPresence>{fetchOpen && <NoticeFetch me={me} blocked={blocked} close={closeFetch} />}</DialogPresence>
  </>;
}
