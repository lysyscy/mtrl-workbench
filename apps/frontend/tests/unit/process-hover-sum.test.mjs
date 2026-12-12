import assert from 'node:assert/strict';
import test from 'node:test';
import { dataKeys, hoverGroupSummary } from '../../src/features/process/process-api.ts';

function makeRow(values = {}, ym = '2026-11') {
  return {
    ...Object.fromEntries(dataKeys.map(key => [key, null])),
    ...values,
    ym,
    materialEditable: 'no',
    mech_0_source: 'equipment',
  };
}

test('hoverGroupSummary covers the four reconciliation regions and ignores other columns', () => {
  const row = makeRow({
    in_主辅材: '74155.23',
    in_工具: '5233.90',
    in_劳保: '6578.50',
    in_周转材料: '0.00',
    in_临时设施: '0.00',
    out_主辅材: '74155.22',
    out_工具: '5233.90',
    out_劳保: '6578.50',
    out_周转材料: '0.00',
    out_临时设施: '0.00',
    mech_0: '1000.00',
    mech_1: '2000.00',
    mech_2: '19450.00',
    mech_3: '550.00',
    mech_4: '18349.05',
    mech_5: '518.87',
  });

  assert.deepEqual(hoverGroupSummary(row, 'in_主辅材'), {
    key: 'in',
    label: '入库合计',
    ym: '2026-11',
    total: '85,967.63',
  });
  assert.deepEqual(hoverGroupSummary(row, 'in_临时设施'), {
    key: 'in',
    label: '入库合计',
    ym: '2026-11',
    total: '85,967.63',
  });
  assert.deepEqual(hoverGroupSummary(row, 'out_工具'), {
    key: 'out',
    label: '出库合计',
    ym: '2026-11',
    total: '85,967.62',
  });
  assert.deepEqual(hoverGroupSummary(row, 'mech_2'), {
    key: 'mech_tax',
    label: '零租+包月（含税）',
    ym: '2026-11',
    total: '20,000.00',
  });
  assert.deepEqual(hoverGroupSummary(row, 'mech_3'), {
    key: 'mech_tax',
    label: '零租+包月（含税）',
    ym: '2026-11',
    total: '20,000.00',
  });
  assert.deepEqual(hoverGroupSummary(row, 'mech_4'), {
    key: 'mech_net',
    label: '零租+包月（不含税）',
    ym: '2026-11',
    total: '18,867.92',
  });
  assert.deepEqual(hoverGroupSummary(row, 'mech_5'), {
    key: 'mech_net',
    label: '零租+包月（不含税）',
    ym: '2026-11',
    total: '18,867.92',
  });

  assert.equal(hoverGroupSummary(row, 'ym'), null);
  assert.equal(hoverGroupSummary(row, 'mech_0'), null);
  assert.equal(hoverGroupSummary(row, 'mech_1'), null);
});

test('hoverGroupSummary preserves null vs explicit zero and supports negative values', () => {
  const emptyRow = makeRow();
  assert.deepEqual(hoverGroupSummary(emptyRow, 'in_主辅材'), {
    key: 'in',
    label: '入库合计',
    ym: '2026-11',
    total: null,
  });

  const zeroRow = makeRow({ mech_2: '0.00', mech_3: null });
  assert.deepEqual(hoverGroupSummary(zeroRow, 'mech_3'), {
    key: 'mech_tax',
    label: '零租+包月（含税）',
    ym: '2026-11',
    total: '0.00',
  });

  const negativeRow = makeRow({ out_主辅材: '-100.05', out_工具: '40.05' });
  assert.deepEqual(hoverGroupSummary(negativeRow, 'out_主辅材'), {
    key: 'out',
    label: '出库合计',
    ym: '2026-11',
    total: '-60.00',
  });
});
