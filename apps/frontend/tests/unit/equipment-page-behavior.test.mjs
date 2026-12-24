import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const antd = new Set(['button', 'date-picker', 'modal', 'input', 'tree'].map(name => 'antd/es/' + name));
const hook = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('.css') || antd.has(specifier)) {
      return { url: 'data:text/javascript,export default () => null', shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});
const equipment = await import('../../src/features/equipment/equipment-ui.tsx').finally(() => hook.deregister());
const { decimalField, decimalInput, formatMoney, formatNum, issue, moneyField, projectTitle, retrySyncFeedback, SyncTag, syncReceipt } = equipment;

test('R02 and R18: money keeps exact cents across numeric(18,2) and rounds half up', () => {
  for (const value of [null, undefined, '']) assert.equal(formatMoney(value), '—');
  assert.equal(formatMoney('0'), '0.00');
  assert.equal(formatMoney('1234.5'), '1,234.50');
  assert.equal(formatMoney('1.005'), '1.01');
  assert.equal(formatMoney('9999999999999999.99'), '9,999,999,999,999,999.99');
  assert.equal(formatMoney('-1234.505'), '-1,234.51');
});

test('R18: quantities group thousands and trim insignificant decimal places', () => {
  for (const value of [null, '']) assert.equal(formatNum(value), '—');
  assert.equal(formatNum('1.5000'), '1.5');
  assert.equal(formatNum('1000'), '1,000');
  assert.equal(formatNum('0.1250'), '0.125');
  assert.equal(formatNum('99999999999999.9999'), '99,999,999,999,999.9999');
  assert.equal(decimalInput('1.2000'), '1.2');
  assert.equal(decimalInput('100.00'), '100');
});

test('money and quantity input preserve unfinished typing and strip thousands separators', () => {
  for (const [field, display] of [[moneyField, '1,234.50'], [decimalField, '1,234.5']]) {
    assert.equal(field.formatter('1234.5', { userTyping: false, input: '' }), display);
    assert.equal(field.formatter('1234', { userTyping: true, input: '1,234.' }), '1,234.');
    assert.equal(field.formatter(undefined, { userTyping: false, input: '' }), '');
    assert.equal(field.parser('9,876,543.2100'), '9876543.2100');
    assert.equal(field.parser(undefined), '');
  }
});

test('sync receipts count nonempty statuses in the fixed display order', () => {
  const receipt = (...statuses) => syncReceipt(statuses.map(status => ({ status })));
  assert.equal(receipt('not_applicable', 'conflict', 'pending', 'failed', 'synced', 'failed'),
    '待同步 1 项、已同步 1 项、同步失败 2 项、同步冲突 1 项、无需同步 1 项');
  assert.equal(receipt('synced', 'pending', 'synced'), '待同步 1 项、已同步 2 项');
  assert.equal(receipt(), '');
});

test('i8 retry counts linked equipment only through transfers and preserves issue labels', () => {
  const scope = {
    equipment: [{ id: 1 }, { id: 2, code: 'EQ2', name: '水泵' }],
    transfers: [{ id: 2, equipment_id: 1, from_project: '甲', to_project: '乙' }],
  };
  assert.deepEqual(equipment.retryTargets(scope).ids, { equipment_ids: [2], transfer_ids: [2] });
  const render = (equipmentRows, transfers = []) => renderToStaticMarkup(createElement(equipment.RetrySummary,
    { scope, result: { equipment: equipmentRows, transfers }, duration: 1.25 }));
  assert.match(render([]), /无可补同步项/);
  assert.match(render([{ id: 2, status: 'synced' }]), /补同步完成/);
  assert.match(render([{ id: 9, status: 'failed' }]), /补同步失败.*设备 #9/);
  const mixed = render([{ id: 2, status: 'pending', message: '等待核对' }], [{ id: 2, status: 'conflict' }]);
  assert.match(mixed, /部分未同步.*耗时 1.3 秒.*EQ2 水泵.*等待核对.*甲 → 乙.*同步冲突/);
});

test('retrySyncFeedback always produces non-empty feedback, surfaces failure reasons, and flags alerts', () => {
  assert.deepEqual(retrySyncFeedback([], 'i8 补同步结果：'), {
    text: 'i8 补同步结果：没有可补同步的记录（可能已同步或不适用 i8 同步）。',
    alert: false,
  });
  assert.deepEqual(retrySyncFeedback([
    { status: 'synced', message: '已同步并核对 i8 所在项目' },
  ], 'i8 补同步结果：'), {
    text: 'i8 补同步结果：已同步 1 项',
    alert: false,
  });
  assert.deepEqual(retrySyncFeedback([
    { status: 'pending', message: 'i8接口暂未接通，已保存本地待同步' },
    { status: 'failed', message: '项目未映射到 i8' },
    { status: 'failed', message: '项目未映射到 i8' },
  ], 'i8 补同步结果：'), {
    text: 'i8 补同步结果：待同步 1 项、同步失败 2 项（i8接口暂未接通，已保存本地待同步；项目未映射到 i8）',
    alert: true,
  });
});

test('project tooltip identifies distinct system ownership and preserves the display otherwise', () => {
  assert.equal(projectTitle('系统项目', '库房', '当前所在项目'), '归属系统项目：系统项目');
  for (const [disp, custom] of [[null, '库房'], ['系统项目', null], ['系统项目', '系统项目']]) {
    assert.equal(projectTitle(disp, custom, '当前所在项目'), '当前所在项目');
  }
});

test('sync tags identify exceptions and give each visible status a text label', () => {
  const labels = [
    ['pending', '待同步', true], ['failed', '同步失败', true], ['conflict', '同步冲突', true],
    ['synced', '已同步', false], ['not_applicable', '无需同步', false],
  ];
  for (const [status, label, isIssue] of labels) {
    const render = showNormal => renderToStaticMarkup(createElement(SyncTag, { status, showNormal }));
    const text = new RegExp('>' + label + '<');
    assert.equal(issue(status), isIssue);
    assert.match(render(true), text);
    if (isIssue) assert.match(render(), text);
    else assert.equal(render(), '');
  }
});

const src = new URL('../../src/features/equipment/', import.meta.url);
const read = file => readFileSync(new URL(file, src), 'utf8');
const distribution = read('equipment-distribution.tsx');
const inventory = read('equipment-inventory.tsx');
const rental = read('equipment-rental.tsx');

test('R18: the three ledger exports keep their entry points and supported formats', () => {
  for (const [source, label, kind] of [
    [distribution, '导出分布 Excel', 'distribution'],
    [rental, '导出租赁 Excel', 'rental'],
    [inventory, '导出盘点 Excel', 'inventory'],
  ]) {
    assert.ok(source.includes(label), label);
    assert.match(source, new RegExp(`\\bexportEquipment\\(\\s*['"]${kind}['"]\\s*[,)]`));
  }
  const kinds = read('equipment-api.ts').match(/async function exportEquipment\(\s*kind:\s*([^,]+),/)?.[1];
  assert.ok(kinds, 'exportEquipment kind');
  assert.deepEqual(kinds.split('|').map(kind => kind.trim().slice(1, -1)).sort(), ['distribution', 'inventory', 'rental']);
  for (const file of readdirSync(src).filter(file => /^equipment.*\.tsx$/.test(file))) {
    assert.doesNotMatch(read(file), /对账/, file);
  }
});

function gridProps(source, table) {
  const props = [...source.matchAll(/<(?:BusinessGrid|ReadGrid)\b[\s\S]*?\/>/g)]
    .map(([tag]) => tag).find(tag => table.test(tag));
  assert.ok(props, `Missing grid with ${table}`);
  return props;
}

test('R04 and R18: the grids keep their width keys and the ledger header filters', () => {
  for (const [source, table] of [
    [distribution, /\btable=\{\s*['"]equipment-['"]\s*\+\s*category\s*\}/],
    [distribution, /\btable=['"]equipment-transfers['"]/],
    [distribution, /\btable=['"]equipment-scraps['"]/],
    [inventory, /\btable=\{\s*['"]equipment-inventory-['"]\s*\+\s*category\s*\}/],
  ]) {
    const props = gridProps(source, table);
    if (/\benableFilterHandlers:\s*true\b/.test(props)) continue;
    const config = props.match(/\bgrid=\{\s*(?:\{\s*\.\.\.)?(\w+)/)?.[1];
    assert.ok(config, `Missing filter options on ${table}`);
    assert.match(source, new RegExp(`\\b${config}\\s*=\\s*\\{[^}]*\\benableFilterHandlers:\\s*true\\b`));
  }
  gridProps(read('equipment-dialogs.tsx'), /\btable=['"]equipment-movement['"]/);
  assert.match(gridProps(rental, /\btable=['"]equipment-rental['"]/), /\bscope=\{[^}]+\}/);
});

test('R06: rental errors offer per-cell cancellation', () => {
  assert.match(rental, /role="alert"[\s\S]*?取消修改/);
  assert.doesNotMatch(rental, /取消未保存修改|撤销未保存修改|取消本项目修改|放弃未保存输入|放弃未保存的修改|放弃并关闭/);
});
