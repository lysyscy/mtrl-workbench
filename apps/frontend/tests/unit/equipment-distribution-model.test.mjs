import assert from 'node:assert/strict';
import test from 'node:test';
import {
  buildEquipmentPatch, buildProjectGroups, filterDistributionItems, isTriageItem, resolveJumpScope,
} from '../../src/features/equipment/equipment-distribution-model.ts';

const item = {
  code: 'EQ123', name: '水泵', spec: 'LX-1', current_project: 'A', current_project_id: 8,
  purchase_project: '库房', purchase_project_id: null, purchase_project_custom: '库房',
  i8_sync_status: 'synced', remark: '备用', purchase_price: '1000.00',
};
const pending = { ...item, current_project: '待核', current_project_id: null, i8_sync_status: 'pending' };
const failed = { ...item, i8_sync_status: 'failed' };
const rows = [item, pending, failed];

test('triage includes unresolved projects and sync issues only once', () => {
  assert.equal(isTriageItem(item), false);
  assert.equal(isTriageItem({ ...item, current_project: '待核' }), true);
  assert.equal(isTriageItem(failed), true);
  assert.deepEqual(filterDistributionItems(rows, { kind: 'triage' }, ''), [pending, failed]);
});

test('project groups keep linked status, issue counts and descending size with name ties', () => {
  assert.deepEqual(buildProjectGroups([pending, ...rows, item]), [
    { name: 'A', total: 3, issueCount: 1, linked: true },
    { name: '待核', total: 2, issueCount: 2, linked: false },
  ]);
  assert.deepEqual(buildProjectGroups([{ ...item, current_project: 'B' }, item]).map(g => g.name), ['A', 'B']);
});

test('small projects with sync problems precede larger healthy projects', () => {
  const conflict = { ...item, current_project: 'B', i8_sync_status: 'conflict' };
  assert.deepEqual(buildProjectGroups([item, item, conflict]).map(group => group.name), ['B', 'A']);
});

test('search intersects scope with a case-insensitive match on each display field', () => {
  for (const query of [' eq123 ', '水泵', 'lx-1', 'a', '库房', '备用']) {
    assert.deepEqual(filterDistributionItems(rows, { kind: 'project', name: 'A' }, query), [item, failed]);
  }
  assert.deepEqual(filterDistributionItems(rows, { kind: 'all' }, '待核'), [pending]);
  assert.deepEqual(filterDistributionItems(rows, { kind: 'triage' }, 'a'), [failed]);
});

test('jumps narrow to a project only when every match shares it', () => {
  assert.deepEqual(resolveJumpScope([]), { kind: 'all' });
  assert.deepEqual(resolveJumpScope(rows), { kind: 'all' });
  assert.deepEqual(resolveJumpScope([item, failed]), { kind: 'project', name: 'A' });
});

test('patches omit equivalent input and keep the purchase project pair atomic', () => {
  assert.equal(buildEquipmentPatch(item, 'name', ' 水泵 '), null);
  assert.equal(buildEquipmentPatch(item, 'purchase_price', '1,000'), null);
  assert.deepEqual(buildEquipmentPatch(item, 'remark', ''), { remark: null });
  assert.deepEqual(buildEquipmentPatch(item, 'purchase_price', '9999999999999999.99'), { purchase_price: '9999999999999999.99' });
  assert.throws(() => buildEquipmentPatch(item, 'name', '  '), /名称/);
  assert.throws(() => buildEquipmentPatch(item, 'purchase_price', '-1'), /金额/);
  assert.throws(() => buildEquipmentPatch(item, 'purchase_price', '1,2'), /金额/);
  assert.equal(buildEquipmentPatch(item, 'purchase', { id: null, custom: ' 库房 ' }), null);
  assert.deepEqual(buildEquipmentPatch(item, 'purchase', { id: 2, custom: '' }),
    { purchase_project_id: 2, purchase_project_custom: null });
});
