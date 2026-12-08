import type { OilAccount } from './oilcard-api';
import type { EntryFields, OilEntry } from './oilcard-ledger-api';
import type { OilScopeFilter } from './oilcard-reconciliation';

export type OilEntryDraft = OilEntry & { original: OilEntry | null; error: string; draftPrimary?: number | null };
export const entryFields = (row: OilEntry): EntryFields => ({ date_text: row.date_text, kind: row.kind, project_id: row.project_id, account_id: row.account_id, amount: row.amount, remark: row.remark });
export const sameEntryFields = (a: OilEntry, b: OilEntry) => JSON.stringify(entryFields(a)) === JSON.stringify(entryFields(b));

export function oilDraftInScope(draft: OilEntryDraft, saved: OilEntry | undefined, scope: OilScopeFilter) {
  if (saved) return scope.record(saved);
  if (draft.account_id) return scope.record(draft);
  return scope.kind === 'all' || scope.kind === 'primary' && scope.id === draft.draftPrimary;
}

export function editOilEntry(drafts: Record<string, OilEntryDraft>, entries: readonly OilEntry[], key: string,
  field: keyof EntryFields, value: string, accounts: readonly OilAccount[], writing: boolean): Record<string, OilEntryDraft> {
  const previous = drafts[key], row = previous ?? entries.find(entry => entry.request_id === key);
  if (!row) return drafts;
  const next: OilEntryDraft = { ...row, original: previous ? previous.original : row.id ? row : null, error: '', [field]: field === 'project_id' || field === 'account_id' ? Number(value) : value };
  if (field === 'project_id') {
    const candidates = accounts.filter(account => account.project_id === next.project_id);
    next.account_id = candidates.length === 1 ? candidates[0]!.id : candidates.some(account => account.id === next.account_id) ? next.account_id : 0;
  }
  if (!row.id && (field === 'project_id' || field === 'account_id')) {
    next.card_id = accounts.find(account => account.id === next.account_id)?.card_id ?? null;
  }
  const result = { ...drafts, [key]: next };
  if (next.original && sameEntryFields(next, next.original) && !writing) delete result[key];
  return result;
}

export function rebaseOilEntryDraft(draft: OilEntryDraft, saved: OilEntry): OilEntryDraft {
  const retained = Object.fromEntries((Object.keys(entryFields(saved)) as (keyof EntryFields)[])
    .filter(field => !draft.original || draft[field] !== draft.original[field]).map(field => [field, draft[field]]));
  return { ...saved, ...retained, error: draft.error, original: saved };
}
