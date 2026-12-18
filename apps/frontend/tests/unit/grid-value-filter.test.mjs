import * as fc from 'fast-check';
import assert from 'node:assert/strict';
import test from 'node:test';
import { gridValueFilterNodes } from '../../src/shared/grid/grid-value-filter.tsx';
import { changeDraft, checkState, commitDraft, flattenFilterTree, openDraft, scopeDraft, selectByFrequency, sortFilterNodes, compareFilterValues, normalizeDateFilterValue, searchValueFilterTree, valueFilterCandidates, valueFilterKey, valueFilterPasses, valueFilterTree, visibleFilterCount, visibleFilterValues } from '../../src/shared/grid/grid-value-filter-model.ts';

test('repeated and equivalent raw values produce the same candidates and counts as one value per row', () => {
  const values = [null, undefined, '', 0, '0.00', '-0', 2, '2.000', '9', '10', '原文'];
  const rows = Array.from({length: 20_306}, (_, index) => ({value: values[index % values.length], include: index % 7 !== 0}));
  const api = {forEachLeafNode: visit => rows.forEach(data => visit({data}))};
  const format = value => `显示 ${value}`;
  const visible = rows.filter(row => row.include).map(row => row.value);
  assert.deepEqual(gridValueFilterNodes(api, {
    kind: 'number', value: row => row.value, includeCandidate: row => row.include, format,
  }), valueFilterTree(valueFilterCandidates(visible, 'number', format), 'number'));
});

test('date year/month/day selections keep independent source text and blank candidates',()=>{
  const values=['2025-12-31','2026-10-30','2026-10-31','2026-10-31','2026-11-01','原始数据','',null,'2026-02-30'];
  const candidates=valueFilterCandidates(values,'date');
  assert.equal(candidates.find(c=>c.key==='blank:').count,2);
  assert.equal(candidates.find(c=>c.key==='d:2026-10-31').count,2);
  assert.equal(candidates.find(c=>c.key==='t:2026-02-30').label,'2026-02-30');
  const tree=valueFilterTree(candidates,'date');
  const year=tree.find(n=>n.key==='year:2026');
  const october=year.children.find(n=>n.key==='month:2026-10');
  const selected = changeDraft(new Set(year.values), october.values, false);
  assert.equal(checkState(year.values, selected), 'indeterminate');
  assert.equal(checkState(october.values, selected), 'unchecked');
  assert.deepEqual([...selected], ['d:2026-11-01']);
});

test('search limits date parent selection to matched days and keeps total counts',()=>{
  const tree=valueFilterTree(valueFilterCandidates(['2026-10-30','2026-10-31','2026-10-31','原始数据'],'date'),'date');
  const model={values:['t:原始数据']};
  const searched=searchValueFilterTree(tree,'2026-10-31');
  assert.equal(searched.length,1);
  assert.equal(searched[0].children[0].children[0].count,2);
  assert.deepEqual(searched[0].values,['d:2026-10-31']);
  assert.equal(searched[0].count,3);
  assert.equal(valueFilterPasses(model,'原始数据','date'),true);
  assert.deepEqual(model,{values:['t:原始数据']});
});

test('inventory date filtering groups native Excel and ISO timestamps by their source calendar day', () => {
  const excel = '2026-08-05 00:00:00';
  const invalid = ['2026-02-30 00:00:00', '2026-08-05T25:00:00', '2026-08-05备注', '原始数据'];
  const values = [excel, '2026-08-05T23:30:00.123-04:00', '2026-08-05', '2026-08-06', ...invalid];
  const tree = valueFilterTree(valueFilterCandidates(values.map(normalizeDateFilterValue), 'date'), 'date');
  const year = tree.find(node => node.label === '2026年');
  const month = year.children.find(node => node.label === '8月');
  const day = month.children.find(node => node.label === '5日');
  assert.equal(day.count, 3);
  const model = {values: day.values};
  assert.deepEqual(values.filter(value => valueFilterPasses(model, normalizeDateFilterValue(value), 'date')), values.slice(0, 3));
  for (const value of invalid) assert.equal(tree.find(node => node.key === `t:${value}`)?.label, value);
});

test('numeric candidates and sort compare decimal values, including negatives, zero and large cents',()=>{
  const candidates=valueFilterCandidates(['10.00','2.00','-1.25','0.00','2.0','9999999999999999.98','9999999999999999.99'],'number');
  assert.deepEqual(candidates.slice(0,4).map(c=>c.label),['-1.25','0','2','10']);
  assert.equal(candidates.find(c=>c.key==='n:2').count,2);
  assert.equal(compareFilterValues('10.00','2.00','number'),1);
  assert.equal(compareFilterValues('9999999999999999.98','9999999999999999.99','number'),-1);
  assert.equal(valueFilterPasses({values:['n:0']},'0.00','number'),true);
  assert.equal(valueFilterPasses({values:['n:2']},'2.00','number'),true);
  assert.equal(valueFilterPasses({values:['n:2']},'20.00','number'),false);
});

test('a blank adjustment candidate stays separate from an explicit zero amount',()=>{
  const candidates=valueFilterCandidates(['',null,'0.00','0'], 'number', value => Number(value).toFixed(2));
  assert.deepEqual(candidates, [
    {key:'n:0',label:'0.00',count:2},
    {key:'blank:',label:'（空白）',count:2},
  ]);
  assert.equal(valueFilterPasses({values:['blank:']},'','number'),true);
  assert.equal(valueFilterPasses({values:['blank:']},'0.00','number'),false);
});

test('cascading counts skip self and unrelated filters, retaining selected zero-count values', () => {
  const model = { values: ['n:2', 'blank:'] };
  const rows = [{ n: 1, group: 'A' }, { n: 2, group: 'B' }, { n: '1.00', group: 'B', draft: true }, { n: 3, group: 'A', hidden: true }];
  const options = { kind: 'number', value: row => row.n, includeCandidate: row => !row.hidden, format: n => Number(n).toFixed(2) };
  const group = { kind: 'text', value: row => row.group, keepVisible: row => row.draft };
  const api = {
    forEachLeafNode: visit => rows.forEach(data => visit({ data })),
    getFilterModel: () => ({ n: model, group: { values: ['t:A'] }, unrelated: { values: ['other'] } }),
    getColumn: id => ({ getColDef: () => ({ filterParams: { valueFilter: { n: options, group }[id] } }) }),
  };
  const nodes = gridValueFilterNodes(api, options, { getColId: () => 'n' }, model);
  assert.deepEqual(nodes.map(node => [node.label, node.count]), [['1.00', 2], ['2.00', 0], ['（空白）', 0]]);
});

test('decimal keys preserve exact canonical values and fallback syntax', () => {
  assert.deepEqual(['-0', '-000.000', '-0e5', '-000.0200', '002.000', '9999999999999999.980', '2e-3', '原文'].map(value => valueFilterKey(value, 'number')),
    ['n:0', 'n:0', 'n:0', 'n:-0.02', 'n:2', 'n:9999999999999999.98', 'n:0.002', 't:原文']);
});

test('draft changes never mutate the applied model and commits pass exactly selected rows', async () => {
  await fc.assert(fc.asyncProperty(fc.uniqueArray(fc.integer(), {minLength: 2}), fc.array(fc.nat()), async (values, actions) => {
    const keys = values.map(value => valueFilterKey(value, 'number'));
    const model = { values: keys.slice(1) };
    let draft = openDraft(model, keys);
    for (const index of actions) draft = changeDraft(draft, [keys[index % keys.length]], 'invert');
    assert.deepEqual([...openDraft(model, keys)], keys.slice(1));
    assert.equal(commitDraft(openDraft(null, keys), keys), null);
    if (!draft.size) return;
    const result = commitDraft(draft, keys);
    assert.equal(result === null, draft.size === keys.length);
    for (const [index, value] of values.entries()) assert.equal(valueFilterPasses(result, value, 'number'), draft.has(keys[index]));
  }));
});

test('space-separated search selects the union by default and leaves the normal draft intact', async () => {
  await fc.assert(fc.asyncProperty(fc.array(fc.integer({min: 0, max: 99})), async values => {
    const tree = valueFilterTree(valueFilterCandidates([...values, 10, 22, 30], 'number'), 'number');
    const keys = visibleFilterValues(tree);
    const normal = openDraft({values: ['n:30']}, keys);
    const matched = visibleFilterValues(searchValueFilterTree(tree, ' 1   2 '));
    const search = openDraft(null, matched);
    assert.deepEqual(commitDraft(search, keys).values, keys.filter(key => key.includes('1') || key.includes('2')));
    assert.deepEqual([...normal], ['n:30']);
    assert.deepEqual(changeDraft(changeDraft(search, matched, 'invert'), matched, 'invert'), search);
  }));
});

test('candidate orders pin blank first and preserve exact numeric order', () => {
  const tree = valueFilterTree(valueFilterCandidates([10, 10, 2, 1, 1, 1, null], 'number'), 'number');
  for (const [by, direction, expected] of [
    ['name', 'asc', [1, 2, 10]], ['name', 'desc', [10, 2, 1]],
    ['count', 'desc', [1, 10, 2]], ['count', 'asc', [2, 10, 1]],
  ]) {
    assert.deepEqual(sortFilterNodes(tree, {by, direction}).map(node => node.key), ['blank:', ...expected.map(n => 'n:' + n)]);
  }
});

test('date rows start collapsed, count repeated days, and propagate partial checks', () => {
  const tree = valueFilterTree(valueFilterCandidates(['2024-11-01', '2025-02-02', '2025-02-01', '2025-02-01', null], 'date'), 'date');
  const nodes = sortFilterNodes(tree, {by: 'name', direction: 'asc'});
  const selected = selectByFrequency(nodes, 'duplicate');
  assert.deepEqual([...selected], ['d:2025-02-01']);
  assert.deepEqual([...selectByFrequency(nodes, 'unique')], ['blank:', 'd:2025-02-02', 'd:2024-11-01']);
  assert.deepEqual(flattenFilterTree(nodes, selected, new Set()).map(row => row.key), ['blank:', 'year:2025', 'year:2024']);
  const rows = flattenFilterTree(nodes, selected, new Set(['year:2025', 'month:2025-02']));
  assert.deepEqual(rows.slice(1, 5).map(row => [row.depth, row.checkState, row.node.count]), [
    [0, 'indeterminate', 3], [1, 'indeterminate', 3], [2, 'checked', 2], [2, 'unchecked', 1],
  ]);
  assert.equal(checkState(visibleFilterValues(nodes), selected), 'indeterminate');
});

test('cascading Decimal filters keep exact cents and count only the other column’s matches', async () => {
  await fc.assert(fc.asyncProperty(fc.array(fc.boolean(), {minLength: 1}), async flags => {
    const amounts = ['9999999999999999.98', '9999999999999999.99'];
    const rows = flags.map((flag, index) => ({ amount: amounts[Number(flag)], group: String(index % 3) }));
    const money = {kind: 'number', value: row => row.amount};
    const group = {kind: 'text', value: row => row.group};
    const api = {
      forEachLeafNode: visit => rows.forEach(data => visit({data})),
      getFilterModel: () => ({amount: {values: ['n:' + amounts[1]]}, group: {values: ['t:0']}}),
      getColumn: id => ({getColDef: () => ({filterParams: {valueFilter: {amount: money, group}[id]}})}),
    };
    const result = gridValueFilterNodes(api, group, {getColId: () => 'group'});
    const expected = rows.filter(row => row.amount === amounts[1]).map(row => row.group);
    assert.deepEqual(result, valueFilterTree(valueFilterCandidates(expected, 'text'), 'text'));
  }));
});

test('empty model values, pruned ghost keys, zero search matches, and search-mode collapse behave consistently', () => {
  const available = ['t:A', 't:B'];
  assert.deepEqual([...openDraft({ values: [] }, available)], available);
  const ghostDraft = new Set(['t:A', 't:B', 't:GONE']);
  assert.deepEqual([...scopeDraft(ghostDraft, available)], available);
  assert.equal(commitDraft(ghostDraft, available), null);
  assert.deepEqual([...scopeDraft(new Set(['t:GONE']), available)], []);

  const dateTree = valueFilterTree(valueFilterCandidates(['2025-03-01', '2025-03-01', '2025-03-02', '2024-05-01'], 'date'), 'date');
  assert.deepEqual(searchValueFilterTree(dateTree, '不存在'), []);
  assert.equal(visibleFilterCount(searchValueFilterTree(dateTree, '不存在')), 0);
  assert.deepEqual([...openDraft(null, visibleFilterValues(searchValueFilterTree(dateTree, '不存在')))], []);

  const matchedDay = searchValueFilterTree(dateTree, '2025-03-01');
  assert.equal(visibleFilterCount(matchedDay), 2);
  assert.deepEqual([...selectByFrequency(matchedDay, 'duplicate')], ['d:2025-03-01']);

  const expandedInSearch = flattenFilterTree(matchedDay, new Set(['d:2025-03-01']), new Set(), true);
  assert.deepEqual(expandedInSearch.map(row => row.key), ['year:2025', 'month:2025-03', 'd:2025-03-01']);
  const collapsedInSearch = flattenFilterTree(matchedDay, new Set(['d:2025-03-01']), new Set(['year:2025']), true);
  assert.deepEqual(collapsedInSearch.map(row => row.key), ['year:2025']);
});
