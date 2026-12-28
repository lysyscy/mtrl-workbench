import test from 'node:test';
import assert from 'node:assert/strict';
import { QueryClient } from '@tanstack/react-query';
import { coarseRows, getInventory, inventoryAdjustment, inventoryQuery, readInventory, reloadInventory } from '../../src/features/inventory/inventory-api.ts';
import { ApiError, readProjects } from '../../src/shared/api/api.ts';

const values = {qty:'1.00',price_excl:'2.00',price_incl:'2.00',amount:'2.00',tax_total:'2.00',material_property:'主材'};
const row = (id, adjusted = false) => ({
  id, ym:'2026-08', direction:'入库', project_full_name:'甲项目', adjusted, edit_token:'tok',
  doc_no:'D', seq:'1', material:'水泥', material_property:'主材', spec:'', unit:'吨', qty:'1.00',
  price_excl:'2.00', price_incl:'2.00', amount:'2.00', adj_amount: null, tax_total:'2.00',
  biz_type:'采购', vendor:'甲', doc_date:'2026-08-01', warehouse:'甲库', wbs_name:'', cbs_name:'',
  original_values: values,
});
const adjustment = (id, rowId) => ({
  id, row_id: rowId, before_amount:'2.00', amount:'3.00', remark:'', operator:'甲',
  changed_at:'2026-08-02', values:{amount:'3.00'}, before_values:null,
});
const payload = rows => ({ rows, adjustments: [], projects:['甲项目'], material_properties:['主材'] });

test('cross-month adjustment verification refreshes both periods and only reports a missing original in its own period', async t => {
  const client = new QueryClient(), pending = row(1, true);
  t.after(() => client.clear());
  let august = {...payload([pending]), adjustments: [adjustment(7, 1)]};
  const september = payload([{...row(2), ym: '2026-09'}]);
  const fetch = t.mock.method(globalThis, 'fetch', async path => Response.json(
    path.endsWith('2026-08') ? august : september,
  ));
  const list = inventoryQuery('2026-09'), edit = inventoryQuery('2026-09', pending);
  assert.equal(inventoryAdjustment(client.getQueryData(edit.queryKey), pending.id).missing, false);
  const verified = await reloadInventory(client, '2026-09', pending);
  assert.deepEqual(fetch.mock.calls.map(call => call.arguments[0]).sort(),
    ['/api/m08/inventory?period=2026-08', '/api/m08/inventory?period=2026-09']);
  assert.deepEqual(client.getQueryData(list.queryKey).rows.map(r => r.id), [2]);
  assert.equal(verified, client.getQueryData(edit.queryKey));
  const found = inventoryAdjustment(verified, pending.id);
  assert.equal(found.missing, false);
  assert.equal(found.row.id, 1);
  assert.equal(found.adjustment.id, 7);
  august = payload([]);
  await reloadInventory(client, '2026-09', pending);
  assert.equal(inventoryAdjustment(client.getQueryData(edit.queryKey), pending.id).missing, true);
});

test('inventory requests scope the rows while retaining metadata for empty periods', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json(payload([])));
  const periods = [undefined, '', '全部', 'all', '2026-11', '2026-01~2026-11', '2026'];
  for (const period of periods) {
    const data = await getInventory(period);
    assert.deepEqual(data, {rows: [], adjustments: [], projects: ['甲项目'], materialProperties: ['主材']});
  }
  assert.deepEqual(fetch.mock.calls.map(call => call.arguments[0]), [
    '/api/m08/inventory', '/api/m08/inventory', '/api/m08/inventory', '/api/m08/inventory',
    '/api/m08/inventory?period=2026-11', '/api/m08/inventory?period=2026-01~2026-11',
    '/api/m08/inventory?period=2026',
  ]);
});

test('inventory row adjustment correspondence keeps the strict both-ways rule', () => {
  // A row claiming an adjustment that is absent stays rejected.
  assert.throws(() => readInventory(payload([row(1, true)])), error => error instanceof ApiError && /库存读取不完整/.test(error.message));
  // An adjustment whose row claims no adjustment stays rejected.
  assert.throws(() => readInventory({ ...payload([row(1)]), adjustments:[adjustment(1, 1)] }), /库存读取不完整/);
  // The matched pair is accepted and reports both sides.
  const data = readInventory({ ...payload([row(1, true), row(2)]), adjustments:[adjustment(1, 1)] });
  assert.equal(data.rows.length, 2);
  assert.equal(data.adjustments.length, 1);
  assert.equal(data.rows[0].adjusted, true);
});

test('dangling adjustments without a matching row stay accepted, not a new error', () => {
  const data = readInventory({ ...payload([row(1)]), adjustments:[adjustment(7, 999)] });
  assert.equal(data.adjustments.length, 1);
  assert.equal(data.adjustments[0].row_id, 999);
});

test('duplicate row ids and duplicate adjustment row ids stay rejected', () => {
  assert.throws(() => readInventory(payload([row(1), row(1)])), /库存读取不完整/);
  assert.throws(() => readInventory({ ...payload([row(1, true)]), adjustments:[adjustment(1, 1), adjustment(2, 1)] }), /库存读取不完整/);
});

test('amount and id validation still runs before the correspondence check', () => {
  assert.throws(() => readInventory({ ...payload([row(1)]), adjustments:[{ ...adjustment(1, 1), amount:'abc' }] }), /金额读取不完整/);
  assert.throws(() => readInventory({ ...payload([{ ...row(1), id:1.5 }]), adjustments:[] }), /库存读取不完整/);
});

test('projects with alias_warehouses expand inventory filter while preserving physical warehouse column', () => {
  const [project] = readProjects([{
    id: 12, name_full: '灵宝二期全名', warehouse_name: '灵宝二期', disp: '灵宝二期',
    project_type: 'normal', status: 'active', ord: 1, phid: '3700000000002422',
    alias_warehouses: ['灵宝粗铜'],
  }]);
  assert.deepEqual(project.alias_warehouses, ['灵宝粗铜']);
  const rows = [
    { ...row(1), ym: '2026-12', warehouse: '灵宝二期' },
    { ...row(2), ym: '2026-12', warehouse: '灵宝粗铜' },
    { ...row(3), ym: '2026-12', warehouse: '他项目仓' },
  ];
  const matched = coarseRows(rows, '2026-12', [project.warehouse_name, ...(project.alias_warehouses ?? [])], '全部', false);
  assert.deepEqual(matched.map(r => [r.id, r.warehouse]), [[1, '灵宝二期'], [2, '灵宝粗铜']]);
});
