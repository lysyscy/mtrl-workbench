import assert from 'node:assert/strict';
import test from 'node:test';
import { collectTextFonts, loadTextFonts, textMeasurementContext } from '../../src/appearance-ready.ts';
import { applyGridRowHeights, plainTextFitsLine, planGridRowHeights } from '../../src/grid-layout.ts';

const rows = [{id: 'a', text: '长文本'}, {id: 'b', text: '短'}, {id: 'c', text: '长文本'}];
const rowId = row => row.id;
const column = {id: 'title', wrap: true, text: row => row.text, width: () => 40};

test('layout and width font collectors share pending and loaded glyphs per weight and reuse the canvas', async t => {
  const before = Object.getOwnPropertyDescriptor(globalThis, 'document');
  const loads = [], complete = [];
  let canvases = 0;
  const context = {};
  Object.defineProperty(globalThis, 'document', { configurable: true, value: {
    createElement() { canvases++; return {getContext: () => context}; },
    fonts: {load: (font, text) => new Promise(resolve => { loads.push([font, text]); complete.push(resolve); })},
  } });
  t.after(() => { if (before) Object.defineProperty(globalThis, 'document', before); else delete globalThis.document; });
  const first = loadTextFonts('材材料', [400]);
  const next = collectTextFonts();
  assert.equal(next.add('材料库', 400), false);
  assert.equal(next.add('材', 600), false);
  const second = next.load();
  assert.deepEqual(loads, [['400 14px MiSans', '材料'], ['400 14px MiSans', '库'], ['600 14px MiSans', '材']]);
  complete.forEach(resolve => resolve());
  await Promise.all([first, second]);
  const warm = collectTextFonts();
  assert.equal(warm.add('材料库', 400), true);
  assert.equal(warm.add('材', 600), true);
  await warm.load();
  assert.equal(loads.length, 3);
  assert.equal(textMeasurementContext(), context);
  assert.equal(textMeasurementContext(), context);
  assert.equal(canvases, 1);
});

test('filter apply and clear reuse prior cell heights, with distinct widths, classes and pinned weights', () => {
  const cache = new Map();
  const plan = planGridRowHeights(rows, [column], false, rowId, 36, cache);
  assert.equal(plan.jobs.length, 2);
  for (const job of plan.jobs) plan.complete(job, job.text === '长文本' ? 54 : 36);
  assert.deepEqual([...plan.heights], [['a', 54], ['c', 54]]);

  const filtered = planGridRowHeights([rows[1]], [column], false, rowId, 36, cache);
  assert.equal(filtered.jobs.length, 0);
  assert.equal(filtered.heights.size, 0);
  const cleared = planGridRowHeights([...rows], [column], false, rowId, 36, cache);
  assert.equal(cleared.jobs.length, 0);
  assert.deepEqual(cleared.heights, plan.heights);
  assert.equal(planGridRowHeights(rows, [{...column, width: () => 50}], false, rowId, 36, cache).jobs.length, 2);
  assert.equal(planGridRowHeights(rows, [{...column, className: 'note'}], false, rowId, 36, cache).jobs.length, 2);
  assert.equal(planGridRowHeights(rows, [column], true, rowId, 36, cache).jobs.length, 2);
  assert.equal(planGridRowHeights([{...rows[0], text: '变更'}], [column], false, rowId, 36, cache).jobs.length, 1);
});

test('plain short texts avoid canvas and explicit line breaks require DOM measurement', () => {
  const measured = [];
  const measure = text => { measured.push(text); return 44; };
  assert.equal(plainTextFitsLine('规格 A1', 180, 14, measure), true);
  assert.equal(plainTextFitsLine('折\n行', 180, 14, measure), false);
  assert.equal(plainTextFitsLine('😀', 180, 14, measure), true);
  assert.equal(plainTextFitsLine('长或紧的内容', 40, 14, measure), false);
  assert.deepEqual(measured, ['😀', '长或紧的内容']);
});

test('uniform or already applied row heights skip the body scan and only changed nodes publish a geometry change', () => {
  const makeNode = (id, rowHeight) => ({
    data: {id}, rowHeight, writes: 0,
    setRowHeight(next) { this.rowHeight = next; this.writes++; },
  });
  const body = [makeNode('a', 36), makeNode('b', 36)], pinned = makeNode('a', 36);
  let scans = 0, published = 0;
  const grid = {
    forEachNode(callback) { scans++; body.forEach(callback); },
    getPinnedBottomRowCount: () => 1, getPinnedBottomRow: () => pinned,
    onRowHeightChanged() { published++; },
  };
  const empty = new Map(), wrapped = new Map([['a', 54]]);
  applyGridRowHeights(grid, rowId, 36, { minimum: 36, rows: empty }, empty, wrapped);
  assert.equal(scans, 0);
  assert.equal(published, 1);
  assert.equal(body[0].rowHeight, 36);
  assert.equal(pinned.rowHeight, 54);

  applyGridRowHeights(grid, rowId, 36, { minimum: 36, rows: empty }, wrapped, wrapped);
  assert.equal(scans, 1);
  assert.equal(published, 2);
  assert.equal(body[0].rowHeight, 54);
  assert.equal(body[1].writes, 0);

  applyGridRowHeights(grid, rowId, 36, { minimum: 36, rows: wrapped }, new Map(wrapped), wrapped);
  assert.equal(scans, 1);
  assert.equal(published, 2);
  applyGridRowHeights(grid, rowId, 48, { minimum: 36, rows: wrapped }, empty, empty);
  assert.equal(scans, 2);
  assert.equal(published, 3);
  assert.deepEqual(body.map(node => node.rowHeight), [48, 48]);
  assert.equal(pinned.rowHeight, 48);
});
