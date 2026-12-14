import assert from 'node:assert/strict';
import test from 'node:test';
import { gridValueFilterNodes } from '../../src/shared/grid/grid-value-filter.tsx';
import { checkedValueFilterNodes, compareFilterValues, normalizeDateFilterValue, searchValueFilterTree, toggleValueFilter, valueFilterCandidates, valueFilterKey, valueFilterPasses, valueFilterTree, visibleFilterValues } from '../../src/shared/grid/grid-value-filter-model.ts';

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

test('inactive and last-unchecked selections show all; changing one column preserves the others',()=>{
  const first=valueFilterKey('甲','text'), second=valueFilterKey('乙','text');
  assert.equal(valueFilterPasses(null,'甲','text'),true);
  const columnB={values:[valueFilterKey('调整','text')]};
  const state={a:null,b:columnB};
  state.a=toggleValueFilter(state.a,[first],true);
  assert.equal(valueFilterPasses(state.a,'甲','text'),true);
  assert.equal(valueFilterPasses(state.a,'乙','text'),false);
  state.a=toggleValueFilter(state.a,[second],true);
  state.a=toggleValueFilter(state.a,[first],false);
  assert.deepEqual(state.a,{values:[second]});
  state.a=toggleValueFilter(state.a,[second],false);
  assert.equal(state.a,null);
  assert.equal(valueFilterPasses(state.a,'甲','text'),true);
  assert.equal(state.b,columnB);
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
  let model=toggleValueFilter(null,year.values,true);
  assert.equal(valueFilterPasses(model,'2026-11-01','date'),true);
  assert.equal(valueFilterPasses(model,'原始数据','date'),false);
  model=toggleValueFilter(model,october.values,false);
  assert.equal(valueFilterPasses(model,'2026-10-31','date'),false);
  assert.equal(valueFilterPasses(model,'2026-11-01','date'),true);
  assert.ok(checkedValueFilterNodes(tree,model).halfChecked.includes('year:2026'));
  model=toggleValueFilter(model,['t:原始数据','blank:'],true);
  assert.equal(valueFilterPasses(model,'原始数据','date'),true);
  assert.equal(valueFilterPasses(model,null,'date'),true);
  assert.deepEqual(checkedValueFilterNodes(tree,null),{checked:[],halfChecked:[]});
});

test('search only narrows displayed candidates and keeps selection/counts and full date membership',()=>{
  const tree=valueFilterTree(valueFilterCandidates(['2026-10-30','2026-10-31','2026-10-31','原始数据'],'date'),'date');
  const model={values:['t:原始数据']};
  const searched=searchValueFilterTree(tree,'2026-10-31');
  assert.equal(searched.length,1);
  assert.equal(searched[0].children[0].children[0].count,2);
  assert.deepEqual(searched[0].values,['d:2026-10-30','d:2026-10-31']);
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
  const model = toggleValueFilter(null, day.values, true);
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

test('batch actions affect only matching date leaves, preserving hidden selections', () => {
  const tree = valueFilterTree(valueFilterCandidates(['2026-01-01', '2026-01-02', '2026-01-03'], 'date'), 'date');
  const visible = visibleFilterValues(searchValueFilterTree(tree, '2026-01-02'));
  const model = { values: ['d:2026-01-01'] };
  const all = toggleValueFilter(model, visible, true);
  assert.deepEqual(all.values, ['d:2026-01-01', 'd:2026-01-02']);
  assert.deepEqual(toggleValueFilter(all, visible, 'invert'), model);
  assert.deepEqual(toggleValueFilter(model, visible, 'invert'), all);
});

test('decimal keys preserve exact canonical values and fallback syntax', () => {
  assert.deepEqual(['-0', '-000.000', '-000.0200', '002.000', '9999999999999999.980', '2e-3', '原文'].map(value => valueFilterKey(value, 'number')),
    ['n:0', 'n:0', 'n:-0.02', 'n:2', 'n:9999999999999999.98', 'n:0.002', 't:原文']);
});
