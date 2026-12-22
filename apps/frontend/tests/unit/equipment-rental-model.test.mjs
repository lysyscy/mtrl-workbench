import assert from 'node:assert/strict';
import test from 'node:test';
import {
  activeRentalProject, canEditRentalQuantity, cellErrorMessage, findEquipmentRentalLine,
  previewDiscountedSubtotal, projectAdjustmentSummary, reconcileCellStates, rentalEquipmentIds,
  reconcileEditingRow, rentalCellKey, rentalGroupKey, rentalProject, rentalQueue, reorderRentalProjects,
  validateDiscountRate, validateRentalDraft, visibleRentalLines,
  parsePendingMeta, suggestedPendingChoice, groupPendingRentalLines, suggestedPendingBatch,
} from '../../src/features/equipment/equipment-rental-model.ts';

const line = (id, pending_action_type = 'none') => ({ id, pending_action_type });
const group = (project_id, project_name, subtotal, lines = []) => ({ project_id, project_name, subtotal, lines });
const cell = (lineId, status, projectKey = 'id:1', error) => (
  status === 'error'
    ? { projectKey, lineId, field: 'distribution_note', draft: '二区', status, error: error ?? '保存失败' }
    : { projectKey, lineId, field: 'distribution_note', draft: '二区', status }
);
const draftKey = id => rentalCellKey(id, 'distribution_note');
test('pending metadata is safely parsed and grouped with queue state', () => {
  const base = { id: 1, name: '吊车', spec: '25t', pending_action_type: 'transfer_attribution', pending_meta_json: JSON.stringify({ from_project: '甲', to_project: '乙', transfer_date: '2026-12-11', suggested_side: 'to_project', queue: [1] }) };
  assert.equal(parsePendingMeta(base).queue.length, 1);
  assert.equal(suggestedPendingChoice(base), 'to_project');
  assert.equal(suggestedPendingChoice({ ...base, pending_action_type: 'new_purchase_start' }), null);
  const groups = groupPendingRentalLines([base, { ...base, id: 2 }]);
  assert.equal(groups.length, 1); assert.equal(groups[0].lines.length, 2); assert.equal(groups[0].hasQueue, true); assert.deepEqual(suggestedPendingBatch(groups[0].lines), [{ line_id: 1, choice: 'to_project' }, { line_id: 2, choice: 'to_project' }]);
  assert.equal(parsePendingMeta({ pending_meta_json: '{bad' }).queue.length, 0);
});

test('every physical unit finds its shared rental row and only linked equipment has a fixed quantity', () => {
  const equipment = { id: 1, equipment_id: null, equipment_ids: [10, 11, 12], category_label: '大型工机具' };
  const turnover = { id: 2, equipment_id: 20, equipment_ids: [20], category_label: '周转材料' };
  const unlinked = { id: 3, equipment_id: null, equipment_ids: [], category_label: '大型工机具' };
  const legacy = { id: 4, equipment_id: 30, equipment_ids: [], category_label: '大型工机具' };
  const projects = [group(7, '甲', null, [equipment, unlinked]), group(8, '乙', null, [turnover, legacy])];
  for (const id of equipment.equipment_ids) {
    assert.deepEqual(findEquipmentRentalLine(projects, id), { group: projects[0], line: equipment });
  }
  assert.equal(findEquipmentRentalLine(projects, 30)?.line, legacy);
  assert.equal(findEquipmentRentalLine(projects, 99), null);
  assert.deepEqual(rentalEquipmentIds(equipment), [10, 11, 12]);
  assert.equal(canEditRentalQuantity(equipment), false);
  assert.equal(canEditRentalQuantity(turnover), true);
  assert.equal(canEditRentalQuantity(unlinked), true);
});

test('project keys distinguish a linked project from an identically named location', () => {
  assert.equal(rentalGroupKey(group(7, '仓库', null)), 'id:7');
  assert.equal(rentalGroupKey(group(null, '仓库', null)), 'name:仓库');
  assert.notEqual(draftKey(1), draftKey(2));
});

test('triage puts business decisions and all outstanding edits ahead of billed and empty projects', () => {
  const lines = [line(1, 'transfer_attribution'), line(2), line(4), line(5)];
  const states = {
    [draftKey(2)]: cell(2, 'editing'),
    [draftKey(4)]: cell(4, 'saving'),
    [draftKey(5)]: cell(5, 'error', 'id:1', '网络超时'),
  };
  const project = rentalProject(group(1, '城区', '0.00', lines), states);
  assert.deepEqual([...project.pendingIds], [1]);
  assert.deepEqual(
    [project.pendingCount, project.draftCount, project.saveErrorCount, project.savingCount],
    [1, 1, 1, 1],
  );
  assert.equal(cellErrorMessage(states[draftKey(2)]), undefined);
  assert.equal(cellErrorMessage(states[draftKey(5)]), '网络超时');
  assert.equal(project.bucket, '待处理');
  assert.equal(project.zeroOrUnbilled, true);
  for (const id of [2, 4, 5]) {
    assert.equal(rentalProject(group(1, '城区', null, [line(id)]), states).bucket, '待处理');
  }
  assert.equal(rentalProject(group(null, '仓库', '100', [line(8)]), {}).bucket, '本月计租');
  assert.equal(rentalProject(group(null, '仓库', null, [line(8)]), {}).unlinked, true);
  assert.equal(rentalProject(group(2, '停车场', '0.00', [line(8)]), {}).bucket, '零额与未计租');
  assert.equal(rentalProject(group(2, '停车场', '100.00'), {}).bucket, '零额与未计租');
});

test('queue search and pending filter leave eligible selection and active editing in place', () => {
  const empty = rentalProject(group(1, 'ABC 空置', null), {});
  const billed = rentalProject(group(2, 'Abc 计租', '500.00', [line(1)]), {});
  const pending = rentalProject(group(3, 'XYZ 待定', null, [line(2, 'scrap_stop')]), {});
  const projects = [empty, billed, pending];
  assert.deepEqual(rentalQueue(projects, ' abc ', false), [empty, billed]);
  assert.deepEqual(rentalQueue(projects, '', true), [pending]);
  assert.deepEqual(rentalQueue(projects, 'abc', true), []);
  assert.equal(activeRentalProject(projects, null, false), pending);
  assert.equal(activeRentalProject([empty, billed], null, false), billed);
  assert.equal(activeRentalProject([empty], null, false), empty);
  assert.equal(activeRentalProject(projects, billed.key, false), billed);
  assert.equal(activeRentalProject(projects, billed.key, true, billed.key), billed);
  assert.equal(activeRentalProject(projects, billed.key, true), pending);
  assert.equal(activeRentalProject([empty, billed], null, true), undefined);
});

test('pending rows include the active row and outstanding edits while preserving input order', () => {
  const lines = [line(4), line(3), line(2), line(1, 'new_purchase_start'), line(5)];
  const states = { [draftKey(3)]: cell(3, 'error'), [draftKey(5)]: cell(5, 'saving') };
  assert.deepEqual(visibleRentalLines(lines, false, undefined, states), lines);
  assert.deepEqual(visibleRentalLines(lines, true, 4, states).map(row => row.id), [4, 3, 1, 5]);
});

test('project reorder inserts before or after, including unlinked and unbilled projects', () => {
  const a = group(1, '甲', '80');
  const b = group(null, '乙', null);
  const c = group(3, '丙', '0');
  const groups = [a, b, c];
  assert.deepEqual(reorderRentalProjects(groups, 'id:1', 'id:3', true), [b, c, a]);
  assert.deepEqual(reorderRentalProjects(groups, 'id:3', 'name:乙', false), [a, c, b]);
  assert.equal(reorderRentalProjects(groups, 'id:1', 'name:乙', false), null);
  assert.equal(reorderRentalProjects(groups, 'name:乙', 'name:乙', true), null);
  assert.equal(reorderRentalProjects(groups, 'id:4', 'name:乙', true), null);
  assert.equal(reorderRentalProjects(groups, 'id:1', 'name:丙', true), null);
  assert.deepEqual(groups, [a, b, c]);
});

test('rental validation enforces the existing decimal rules and allows clearing custom price and note', () => {
  for (const value of ['1', '0.0001', '10.9999']) assert.equal(validateRentalDraft('quantity', value), null);
  for (const value of ['', '0', '-1', '.1', '1.', '1.00001', 'NaN', '1e2', '1,000']) {
    assert.equal(validateRentalDraft('quantity', value), '请输入有效数量（最多四位小数）');
  }
  for (const value of ['', '0', '0.01', '12.50']) assert.equal(validateRentalDraft('custom_unit_price', value), null);
  for (const value of ['1.001', '-1', '1e2', '1,000']) {
    assert.equal(validateRentalDraft('custom_unit_price', value), '请输入有效单价（最多两位小数）');
  }
  for (const value of ['', '临时仓库　东区']) assert.equal(validateRentalDraft('distribution_note', value), null);
});

test('discount accepts ratios with up to four decimal places and an empty reset', () => {
  for (const value of ['', '1', '1.0000', '.8', '0.8000', '0.0001']) assert.equal(validateDiscountRate(value), null);
  for (const value of ['0', '0.0000', '80%', '1.01', '0.99999', 'NaN', '0.', '-0.5', '1e-1']) {
    assert.equal(validateDiscountRate(value), '请输入 0 到 1 之间的比例（如 0.8 表示 8 折）');
  }
});

test('project adjustments count only normal and skipped lines and recognize mixed discounts', () => {
  const lines = ['normal', 'normal', 'skip_month', 'stopped', 'blank'].map(billing_status => ({
    billing_status, monthly_discount_rate: '0.8000', pending_action_type: 'none',
  }));
  lines.push({ billing_status: 'skip_month', monthly_discount_rate: '0.8000', pending_action_type: 'new_purchase_start' });
  assert.deepEqual(projectAdjustmentSummary(lines), { normalCount: 2, skippedCount: 1, activeDiscount: '0.8000' });
  const mixed = [{ ...lines[0], monthly_discount_rate: null }, ...lines.slice(1)];
  assert.deepEqual(projectAdjustmentSummary(mixed), { normalCount: 2, skippedCount: 1, activeDiscount: 'mixed' });
  assert.equal(projectAdjustmentSummary(lines.map(line => ({ ...line, monthly_discount_rate: null }))).activeDiscount, null);
  assert.deepEqual(projectAdjustmentSummary([]), { normalCount: 0, skippedCount: 0, activeDiscount: null });
});

test('discount preview uses the full baseline with backend rounding at both price and amount', () => {
  const baseline = {
    billing_status: 'normal', quantity: '2.5000', original_value: '100.13', custom_unit_price: null,
    monthly_discount_rate: null, amount: '12.53',
  };
  const custom = { ...baseline, quantity: '2.0000', custom_unit_price: '8.13', monthly_discount_rate: '0.5000', amount: '8.14' };
  const unknown = { ...baseline, original_value: null, amount: null };
  const zero = { ...baseline, custom_unit_price: '0.00', amount: '0.00' };
  const excluded = ['skip_month', 'stopped', 'blank'].map(billing_status => ({ ...baseline, billing_status, amount: null }));
  const lines = [baseline, custom, unknown, zero, ...excluded];
  assert.equal(previewDiscountedSubtotal(lines, '0.8'), '23.03');
  assert.equal(previewDiscountedSubtotal(lines, null), '28.79');
  assert.equal(previewDiscountedSubtotal(lines, '1'), '28.79');
  assert.equal(previewDiscountedSubtotal([unknown, ...excluded], '0.8'), null);
  assert.equal(previewDiscountedSubtotal([zero], '0.8'), '0.00');
});

test('discount preview preserves stored amounts on lines whose discount is unchanged', () => {
  const legacy = {
    billing_status: 'normal', quantity: '1.0000', original_value: '100.00', custom_unit_price: null,
    monthly_discount_rate: null, amount: '6.25',
  };
  const discounted = { ...legacy, monthly_discount_rate: '0.8000', amount: '4.50' };
  assert.equal(previewDiscountedSubtotal([legacy, discounted], null), '11.25');
  assert.equal(previewDiscountedSubtotal([legacy, discounted], '1.0000'), '11.25');
  assert.equal(previewDiscountedSubtotal([legacy, discounted], '0.8'), '8.50');
  assert.equal(previewDiscountedSubtotal([{ ...legacy, amount: null }], null), null);
});

test('a month refresh preserves work across projects, clears moved editingRow, and drops missing lines', () => {
  const saved = cell(1, 'error');
  const moving = cell(2, 'saving');
  const gone = cell(3, 'editing');
  const states = { [draftKey(1)]: saved, [draftKey(2)]: moving, [draftKey(3)]: gone };
  const refreshed = [group(1, '甲', '100', [line(1)]), group(2, '乙', '500', [line(2)])];
  const next = reconcileCellStates(states, refreshed);
  assert.equal(next[draftKey(1)], saved);
  assert.deepEqual(next[draftKey(2)], { ...moving, projectKey: 'id:2' });
  assert.equal(next[draftKey(3)], undefined);
  assert.equal(states[draftKey(3)], gone);
  assert.equal(reconcileCellStates(next, refreshed), next);

  const stayed = { projectKey: 'id:1', lineId: 1, field: 'distribution_note' };
  const moved = { projectKey: 'id:1', lineId: 2, field: 'billing' };
  assert.equal(reconcileEditingRow(stayed, refreshed), stayed);
  assert.equal(reconcileEditingRow(moved, refreshed), null);
  assert.equal(reconcileEditingRow(null, refreshed), null);

  const pendingOnly = [group(1, '甲', '100', []), group(2, '乙', '500', [line(2)])];
  const movedStates = reconcileCellStates({ [draftKey(2)]: cell(2, 'editing', 'id:1') }, pendingOnly);
  const movedEditing = reconcileEditingRow(moved, pendingOnly);
  const items = pendingOnly.map(g => rentalProject(g, movedStates));
  const selected = activeRentalProject(items, 'id:1', true, movedEditing?.projectKey);
  assert.equal(selected?.key, 'id:2');
  assert.deepEqual(visibleRentalLines(selected.group.lines, true, movedEditing?.lineId, movedStates).map(row => row.id), [2]);
});
