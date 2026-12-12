import assert from 'node:assert/strict';
import test from 'node:test';
import { QueryClient, QueryObserver } from '@tanstack/react-query';
import { oilArchiveKey, refreshOilArchiveAvailability } from '../../src/features/oilcard/oilcard-api.ts';
import { editOilEntry, oilDraftInScope } from '../../src/features/oilcard/oilcard-ledger-edits.ts';

const accountA = { id: 1, project_id: 10, card_id: 11 };
const accountB = { id: 2, project_id: 20, card_id: 22 };
const accountScope = account => ({ kind: 'account', id: account.id, record: row => row.account_id === account.id });
const primaryScope = (id, cardId) => ({ kind: 'primary', id, record: row => row.card_id === cardId });
const all = { kind: 'all', record: () => true };
const newDraft = { id: 0, request_id: 'new-draft', original: null, error: '', project_id: 0, account_id: 0, card_id: null };

test('switching accounts hides the recharge draft and returning restores the same draft', () => {
  const draft = { ...newDraft, project_id: accountA.project_id, account_id: accountA.id, card_id: accountA.card_id };
  assert.equal(oilDraftInScope(draft, undefined, accountScope(accountA)), true);
  assert.equal(oilDraftInScope(draft, undefined, accountScope(accountB)), false);
  assert.equal(oilDraftInScope(draft, undefined, all), true);
  assert.equal(oilDraftInScope(draft, undefined, accountScope(accountA)), true);
});

test('unassigned drafts stay in their creation group or the all-accounts view until assigned', () => {
  const primaryA = primaryScope(100, accountA.card_id), primaryB = primaryScope(200, accountB.card_id);
  const draft = { ...newDraft, draftPrimary: primaryA.id };
  assert.equal(oilDraftInScope(newDraft, undefined, all), true);
  assert.equal(oilDraftInScope(newDraft, undefined, accountScope(accountA)), false);
  assert.equal(oilDraftInScope(draft, undefined, primaryA), true);
  assert.equal(oilDraftInScope(draft, undefined, primaryB), false);
  assert.equal(oilDraftInScope(draft, undefined, accountScope(accountB)), false);
  const assigned = editOilEntry({ [draft.request_id]: draft }, [], draft.request_id, 'project_id', '20', [accountA, accountB], false)[draft.request_id];
  assert.equal(oilDraftInScope(assigned, undefined, primaryA), false);
  assert.equal(oilDraftInScope(assigned, undefined, primaryB), true);
  assert.equal(oilDraftInScope(assigned, undefined, accountScope(accountB)), true);
});

test('recharge changes refresh archive deletion eligibility for an already mounted archive query', async t => {
  const client = new QueryClient();
  let hasRecharge = false;
  const observer = new QueryObserver(client, { queryKey: oilArchiveKey, staleTime: Infinity,
    queryFn: async () => ({ accounts: [{ ...accountA, deletable: !hasRecharge }], cards: [] }) });
  const unsubscribe = observer.subscribe(() => {});
  t.after(() => { unsubscribe(); client.clear(); });
  await observer.refetch();
  assert.equal(observer.getCurrentResult().data.accounts[0].deletable, true);
  hasRecharge = true;
  await refreshOilArchiveAvailability(client);
  assert.equal(observer.getCurrentResult().data.accounts[0].deletable, false);
  hasRecharge = false;
  await refreshOilArchiveAvailability(client);
  assert.equal(observer.getCurrentResult().data.accounts[0].deletable, true);
});
