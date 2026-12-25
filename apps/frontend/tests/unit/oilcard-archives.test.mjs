import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readOilArchives } from '../../src/features/oilcard/oilcard-api.ts';
import { archiveDirectory, archivedSearchCount, archiveTree, archiveTreePaths, lifecycleGuard } from '../../src/features/oilcard/oilcard-archive-model.ts';
import { initialTaskDraft, planArchiveTask, taskTitle } from '../../src/features/oilcard/oilcard-archive-tasks.ts';
import { moveOilArchive } from '../../src/features/oilcard/oilcard-order.tsx';

const version = 'a7a648bc-966b-4847-ba26-e045e97e78a0';
const requestId = id => `a7a648bc-966b-4847-ba26-${String(id).padStart(12, '0')}`;
const card = (id, kind, parent_card_id, details) => ({
  id, kind, parent_card_id, request_id: requestId(id), version, card_no: String(100000 + id),
  status: 'active', holder: '', remark: '', deletable: false, delete_block_reason: '请归档。', ...details,
});
const account = (id, card_id, details) => ({
  id, card_id, request_id: requestId(id), version, name: `账户 ${id}`, project_id: 1, status: 'active',
  remark: '', deletable: false, ...details,
});
const dir = (cards, accounts) => archiveDirectory(readOilArchives({ cards, accounts }), [
  { id: 1, disp: '在建项目', name_full: '在建项目全称', status: 'active', project_type: 'normal' },
  { id: 2, disp: '存档标段', name_full: '存档项目全称', status: 'archived', project_type: 'normal' },
  { id: 3, disp: '项目壳', name_full: '项目壳', status: 'active', project_type: 'shell' },
]);

test('the archive tree keeps multiple accounts together and surfaces independent exceptions', () => {
  const directory = dir([
    card(1, 'primary', null),
    card(12, 'secondary', 1, { card_no: '73003239' }),
    card(21, 'secondary', 1),
    card(2, 'secondary', null, { card_no: null }),
  ], [
    account(13, 12, { project_id: 2 }), account(14, 12), account(15, 12, { status: 'archived' }),
    account(18, 21), account(19, 21, { project_id: 2 }), account(20, null),
  ]);
  const tree = archiveTree(directory, '', false);
  assert.deepEqual(tree.primary[0].children.map(branch => branch.accounts.map(row => row.id)), [[13, 14], [18, 19]]);
  assert.equal(directory.archivedCount, 1);
  assert.deepEqual(archiveTree(directory, '3239', true).primary[0].children[0].accounts.map(row => row.id), [13, 14, 15]);
  assert.deepEqual(archiveTree(directory, '存档项目全称', false).primary[0].children.map(branch => branch.accounts[0].id), [13, 19]);
  assert.deepEqual(tree.unbound.map(row => row.id), [20]);
  assert.deepEqual(tree.orphaned.map(branch => branch.card.id), [2]);
  assert.deepEqual(tree.missingNo.map(row => row.id), [2]);
  assert.deepEqual(tree.idle.map(row => row.id), [2]);
  assert.deepEqual(tree.archivedProject.map(row => row.id), [13, 19]);
});

test('holder search includes the primary branch and related exceptions', () => {
  const directory = dir([
    card(1, 'primary', null, { holder: '张三' }), card(2, 'primary', null, { remark: '张三' }),
    card(3, 'secondary', 1, { card_no: null }), card(4, 'secondary', 1),
  ], [account(5, 4, { project_id: 2 })]);
  const tree = archiveTree(directory, '张三', false);
  assert.deepEqual(tree.primary.map(branch => branch.card.id), [1]);
  assert.deepEqual(tree.primary[0].children.flatMap(branch => branch.accounts.map(row => row.id)), [5]);
  assert.deepEqual(tree.missingNo.map(row => row.id), [3]);
  assert.deepEqual(tree.idle.map(row => row.id), [3]);
  assert.deepEqual(tree.archivedProject.map(row => row.id), [5]);
});

test('only primary cards maintain holders independently of remarks', () => {
  const row = card(1, 'primary', null, { holder: '史', remark: '保留' }), secondary = card(2, 'secondary', 1);
  const directory = dir([row, secondary], []);
  const plan = (task, fields) => planArchiveTask(task, { ...initialTaskDraft(task), ...fields }, directory);
  const create = { kind: 'create-card', cardKind: 'primary', parentId: null, requestId: requestId(3) };
  const fields = { text: '12345', holder: ' 张三 ' };
  assert.equal(plan(create, fields).mutation.fields.holder, '张三');
  assert.equal(plan({ ...create, cardKind: 'secondary' }, fields).mutation.fields.holder, '');
  const edit = { kind: 'card-holder', row };
  assert.equal(initialTaskDraft(edit).holder, '史');
  assert.equal(plan(edit, { holder: ' 史 ' }).kind, 'unchanged');
  assert.equal(plan(edit, fields).mutation.fields.holder, '张三');
  assert.equal(plan(edit, fields).mutation.fields.remark, '保留');
  assert.equal(plan(edit, { holder: ' ' }).mutation.fields.holder, '');
  assert.equal(plan({ kind: 'card-remark', row }, { remark: '新备注' }).mutation.fields.holder, '史');
  assert.equal(plan({ ...edit, row: secondary }, fields).kind, 'blocked');
});

test('archive ordering keeps the complete server sequence while moving the visible sibling slots', () => {
  const previous = [3, 1, 8, 4, 9, 5];
  assert.deepEqual(moveOilArchive(previous, [3, 4, 5], 5, 3, false), [5, 1, 8, 3, 9, 4]);
  assert.deepEqual(moveOilArchive(previous, [3, 4, 5], 3, 5, true), [4, 1, 8, 5, 9, 3]);
  assert.deepEqual(moveOilArchive(previous, [3, 4, 5], 3, 5, false), [4, 1, 8, 3, 9, 5]);
  assert.deepEqual(moveOilArchive(previous, [3, 4, 5], 3, 8), previous);
});

test('archiving the last account and its card uses both versions and requires the card to remain eligible', () => {
  const primary = card(1, 'primary', null), secondary = card(2, 'secondary', 1);
  const last = account(10, 2), task = { kind: 'archive-account', row: last };
  const draft = initialTaskDraft(task);
  const directory = dir([primary, secondary], [last, account(11, 2, { status: 'archived' })]);
  assert.deepEqual(lifecycleGuard(primary, directory).map(row => row.id), [2]);
  assert.deepEqual(lifecycleGuard(secondary, directory).map(row => row.id), [10]);
  assert.deepEqual(planArchiveTask(task, draft, directory).mutation, { kind: 'archive', row: last, card: null, cardAction: null });
  assert.deepEqual(planArchiveTask(task, { ...draft, archiveCardMode: 'reclaim' }, directory).mutation, { kind: 'archive', row: last, card: secondary, cardAction: 'reclaim' });
  assert.deepEqual(planArchiveTask(task, { ...draft, archiveCardMode: 'archive' }, directory).mutation, { kind: 'archive', row: last, card: secondary, cardAction: 'archive' });
  const changed = dir([primary, secondary], [last, account(11, 2)]);
  assert.match(planArchiveTask(task, { ...draft, archiveCardMode: 'archive' }, changed).message, /其他在用账户/);
  assert.match(planArchiveTask(task, { ...draft, archiveCardMode: 'reclaim' }, changed).message, /其他在用账户/);
});

test('a blocked account can be reactivated by unbinding or choosing an active card under an active parent', () => {
  const primary = card(1, 'primary', null, { status: 'archived' });
  const secondary = card(2, 'secondary', 1, { status: 'archived' });
  const available = card(3, 'secondary', null);
  const row = account(10, 2, { status: 'archived' }), task = { kind: 'enable-account', row };
  const directory = dir([primary, secondary, available], [row]);
  const draft = initialTaskDraft(task);
  assert.deepEqual(lifecycleGuard(row, directory).map(item => item.id), [1, 2]);
  assert.match(planArchiveTask(task, draft, directory).message, /解除绑定/);
  assert.equal(planArchiveTask(task, { ...draft, related: null }, directory).mutation.fields.card_id, null);
  assert.equal(planArchiveTask(task, { ...draft, related: 3 }, directory).mutation.fields.card_id, 3);
});

test('creation requires explicit incomplete-card intent and only offers formal project assignments', () => {
  const known = card(1, 'primary', null), row = account(10, null);
  const directory = dir([known], [row]);
  const create = { kind: 'create-card', cardKind: 'primary', parentId: null, requestId: requestId(90) };
  const draft = initialTaskDraft(create);
  assert.match(planArchiveTask(create, draft, directory).errors.number, /卡号待补/);
  assert.match(planArchiveTask(create, { ...draft, text: known.card_no }, directory).errors.number, /已建档/);
  assert.equal(planArchiveTask(create, { ...draft, text: known.card_no, numberPending: true }, directory).mutation.fields.card_no, null);
  assert.equal(planArchiveTask(create, { ...draft, text: '12345 \u3000 67890' }, directory).mutation.fields.card_no, '1234567890');
  const assign = { kind: 'assign', row };
  assert.match(planArchiveTask(assign, { ...initialTaskDraft(assign), project: 3 }, directory).errors.project, /正式项目/);
  assert.equal(planArchiveTask(assign, { ...initialTaskDraft(assign), project: 2 }, directory).mutation.fields.project_id, 2);
  const remove = { kind: 'delete', row: known };
  assert.match(planArchiveTask(remove, initialTaskDraft(remove), directory).message, /归档/);
  const allowed = dir([{ ...known, deletable: true }], [row]);
  assert.equal(planArchiveTask(remove, initialTaskDraft(remove), allowed).mutation.kind, 'delete');
});

test('contextual binding and card number dialogs use the current archive state', () => {
  const primary = card(1, 'primary', null), secondary = card(2, 'secondary', null, { card_no: null });
  const unbound = account(10, null), bound = account(11, 2);
  const directory = dir([primary, secondary], [unbound, bound]);
  const bind = { kind: 'replace', row: unbound }, change = { kind: 'replace', row: bound };
  assert.equal(taskTitle(bind), '绑卡');
  assert.equal(taskTitle(change), '换卡');
  const draft = initialTaskDraft(bind);
  assert.deepEqual(planArchiveTask(bind, draft, directory), { kind: 'unchanged' });
  assert.equal(planArchiveTask(bind, { ...draft, related: 2 }, directory).mutation.fields.card_id, 2);
  const correct = { kind: 'correct', row: secondary };
  assert.equal(taskTitle(correct), '补全卡号');
  assert.deepEqual(planArchiveTask(correct, initialTaskDraft(correct), directory), { kind: 'unchanged' });
  const attach = { kind: 'reparent', row: secondary };
  assert.equal(taskTitle(attach), '挂接主卡');
  assert.equal(planArchiveTask(attach, { ...initialTaskDraft(attach), related: 1 }, directory).mutation.fields.parent_card_id, 1);
});

test('archived matches stay out of the default tree and retain their paths when shown', () => {
  const root = card(1, 'primary', null);
  const sub = card(2, 'secondary', 1, { status: 'archived', card_no: null });
  const hidden = account(3, 2, { status: 'archived', name: '森桥' });
  const unbound = account(4, null, { status: 'archived', name: '森桥新线' });
  const directory = dir([root, sub], [hidden, unbound]);
  assert.equal(archivedSearchCount(directory, '森桥', false), 3);
  assert.equal(archiveTreePaths(archiveTree(directory, '森桥', false)).size, 0);
  const paths = archiveTreePaths(archiveTree(directory, '森桥', true));
  assert.deepEqual(paths.get('account-3'), ['card-1', 'card-2']);
  assert.deepEqual(paths.get('account-4'), []);
  assert.equal(archivedSearchCount(directory, ' ', false), 0);
});

test('reclaimed secondary cards stay visible, selectable, out of idle anomalies, and block primary archive', () => {
  const primary = card(1, 'primary', null);
  const reclaimed = card(2, 'secondary', 1, { status: 'reclaimed' });
  const idleActive = card(3, 'secondary', 1, { status: 'active' });
  const archived = card(4, 'secondary', 1, { status: 'archived' });
  const bound = account(10, 3, { status: 'active' });
  const directory = dir([primary, reclaimed, idleActive, archived], [bound]);

  assert.equal(directory.archivedCount, 1);
  assert.deepEqual(directory.secondaryChoices.map(c => c.id), [2, 3]);
  assert.deepEqual(directory.anomalies.idle.map(c => c.id), []);
  assert.deepEqual(archiveTree(directory, '', false).primary[0].children.map(b => b.card.id), [2, 3]);
  assert.deepEqual(lifecycleGuard(primary, directory).map(c => c.id), [2, 3]);

  const reclaimActive = { kind: 'reclaim-card', row: idleActive };
  assert.equal(taskTitle(reclaimActive), '机关回收');
  assert.match(planArchiveTask(reclaimActive, initialTaskDraft(reclaimActive), directory).message, /在用档案/);

  const reclaimPrimary = { kind: 'reclaim-card', row: primary };
  assert.match(planArchiveTask(reclaimPrimary, initialTaskDraft(reclaimPrimary), directory).message, /主卡/);

  const freeSecondary = card(5, 'secondary', 1, { status: 'active' });
  const freeDir = dir([primary, freeSecondary, reclaimed], []);
  assert.deepEqual(planArchiveTask({ kind: 'reclaim-card', row: freeSecondary }, initialTaskDraft({ kind: 'reclaim-card', row: freeSecondary }), freeDir).mutation.fields.status, 'reclaimed');
  assert.equal(taskTitle({ kind: 'enable-card', row: reclaimed }), '恢复在用副卡');
  assert.deepEqual(planArchiveTask({ kind: 'enable-card', row: reclaimed }, initialTaskDraft({ kind: 'enable-card', row: reclaimed }), freeDir).mutation.fields.status, 'active');
  assert.deepEqual(planArchiveTask({ kind: 'archive-card', row: reclaimed }, initialTaskDraft({ kind: 'archive-card', row: reclaimed }), freeDir).mutation.fields.status, 'archived');
});
