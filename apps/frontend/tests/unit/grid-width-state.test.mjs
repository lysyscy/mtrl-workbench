import assert from 'node:assert/strict';
import test from 'node:test';
import { bindGridColumns, gridWidthKey, gridWidthPreferences } from '../../src/shared/grid/grid-width-state.ts';
import { applyColumnSettingsToDefs } from '../../src/shared/grid/grid-column-settings-state.ts';
import { allocateColumnWidths, bindContentColumnWidths, contentColumn } from '../../src/shared/grid/grid-content-widths.ts';

const width = (id, pixels) => ({ id, kind: 'bounded', width: pixels });
const text = (id, minimum, preferred, pinned = false, typical = preferred) => ({ id, kind: 'demand', minimum, typical, preferred, pinned });
const layout = (columns, available) => Object.fromEntries(allocateColumnWidths(columns, available));

test('measured widths protect amounts and send constrained space to columns with unread text', () => {
  const columns = [width('amount', 113), text('title', 68, 368), text('project', 64, 124), text('remark', 40, 40)];
  assert.deepEqual(layout(columns, 465), { amount: 113, title: 218, project: 94, remark: 40 });
  assert.deepEqual(layout(columns, 645), { amount: 113, title: 368, project: 124, remark: 40 });
  assert.deepEqual(layout(columns, 685), { amount: 113, title: 388, project: 144, remark: 40 });
  assert.deepEqual(layout(columns, 220), { amount: 113, title: 68, project: 64, remark: 40 });
});

test('expandable amounts fill surplus only without unpinned demand and keep their measured widths in tight grids', () => {
  const name = text('name', 140, 160, true);
  const columns = [
    name,
    { ...width('prior', 90), expand: true },
    { ...width('current', 110), expand: true },
    { ...width('pinned', 50), expand: true, pinned: true },
    width('status', 40),
  ];
  assert.deepEqual(layout(columns, 550), { name: 160, prior: 140, current: 160, pinned: 50, status: 40 });
  assert.deepEqual(layout([...columns, text('note', 60, 60)], 550),
    { name: 160, prior: 90, current: 110, pinned: 50, status: 40, note: 100 });
  for (const available of [430, 400]) {
    assert.deepEqual(layout(columns, available), { name: 140, prior: 90, current: 110, pinned: 50, status: 40 });
  }
});

test('manual widths use the viewport budget unchanged until reset restores measured demand', () => {
  const material = text('material', 68, 240, true);
  const supplier = text('supplier', 64, 160);
  const amount = width('amount', 113);
  assert.deepEqual(layout([width('material', 50), supplier, amount], 560), { material: 50, supplier: 397, amount: 113 });
  assert.deepEqual(layout([material, supplier, amount], 560), { material: 240, supplier: 207, amount: 113 });
});

test('rare long remarks get space after routinely long text has room for a line', () => {
  const columns = [width('code', 100), text('title', 60, 380, false, 320), text('remark', 40, 600, false, 40)];
  assert.deepEqual(layout(columns, 460), { code: 100, title: 320, remark: 40 });
  assert.deepEqual(layout(columns, 1080), { code: 100, title: 380, remark: 600 });
});

function fixture(storage, owner = 'reader', scoped = true, scale = 1) {
  const original = [
    {field:'name',minWidth:120*scale,maxWidth:240*scale,initialWidth:180*scale,initialFlex:1},
    {field:'amount',minWidth:140*scale,maxWidth:180*scale,initialWidth:140*scale},
    {field:'pick',minWidth:28*scale,maxWidth:28*scale,width:28*scale,resizable:false},
  ];
  const preferences=gridWidthPreferences(owner,'ledger',()=>storage);
  let dragging=null,layoutRevision=0;
  const compose=()=>scoped?applyColumnSettingsToDefs(original,null,{scale,savedWidths:preferences.getValue(),dragging}):original;
  let definitions=compose(),applyCalls=0;
  const listeners = new Map(), states = new Map(definitions.map(c=>[c.field,{colId:c.field,width:c.initialWidth??c.width,flex:c.flex??c.initialFlex??null}]));
  const emit = (type, event) => { for (const listener of listeners.get(type)??[]) listener(event); };
  const column = id => ({getColDef:()=>definitions.find(c=>c.field===id),getColId:()=>id,getActualWidth:()=>states.get(id).width,getFlex:()=>states.get(id).flex});
  const api = {
    isDestroyed:()=>false,
    getGridOption:()=>definitions,
    setGridOption:()=>assert.fail('React is the sole columnDefs owner'),
    getColumnState:()=>[...states.values()].map(s=>({...s})),
    applyColumnState:({state})=>{applyCalls++;for(const update of state){const current=states.get(update.colId),def=column(update.colId).getColDef();Object.assign(current,update);current.width=Math.max(def.minWidth??36,Math.min(def.maxWidth??Infinity,current.width));}},
    getColumn:id=>states.has(id)?column(id):undefined,
    getAllDisplayedColumns:()=>[...states.keys()].map(column),
    resetColumnState:()=>{for(const def of definitions)states.set(def.field,{colId:def.field,width:def.initialWidth??def.width,flex:def.flex??def.initialFlex??null});},
    autoSizeColumns:()=>{},
    addEventListener:(type,listener)=>{if(!listeners.has(type))listeners.set(type,new Set());listeners.get(type).add(listener);},
    removeEventListener:(type,listener)=>listeners.get(type)?.delete(listener),
  };
  const render=()=>{
    definitions=compose();
    // Like native AG, a new definition clamps actual widths before newColumnsLoaded.
    for(const def of definitions){const current=states.get(def.field);current.width=Math.max(def.minWidth??36,Math.min(def.maxWidth??Infinity,current.width));}
    emit('newColumnsLoaded',{});
  };
  const unsubscribe=preferences.subscribe(render);
  const binding=bindGridColumns(api,{preferences,scale:()=>scale,layoutKey:()=>`${scale}:${layoutRevision}`,activeDragId:()=>dragging,
    dragFinished:()=>{dragging=null;render();},onReset:()=>{layoutRevision++;render();}});
  return {api,binding:{...binding,dispose:()=>{unsubscribe();binding.dispose();}},definition:id=>column(id).getColDef(),width:id=>states.get(id).width,
    applyCalls:()=>applyCalls,
    cancelDrag:(id,width)=>{binding.beginDrag(id);dragging=id;render();api.applyColumnState({state:[{colId:id,width,flex:null}]});emit('dragCancelled',{});},
    reread:()=>{render();},
    drag:(id,width)=>{
      binding.beginDrag(id);dragging=id;render();
      api.applyColumnState({state:[{colId:id,width,flex:null}]});
      emit('columnResized',{source:'uiColumnResized',finished:true,column:column(id)});
    }};
}
function memoryStorage() {const data=new Map();return {getItem:key=>data.get(key)??null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};}

test('scoped manual widths cross automatic bounds, persist, scale and reset to automatic bounds',async()=>{
  const storage=memoryStorage(),first=fixture(storage);
  assert.equal(first.definition('name').maxWidth,240);
  first.drag('name',620);
  assert.equal(first.width('name'),620);
  assert.equal(first.definition('name').maxWidth,undefined);
  first.drag('name',72);
  assert.equal(first.width('name'),72);
  first.drag('amount',40);
  assert.equal(first.width('amount'),40);
  await Promise.resolve();first.binding.dispose();
  const reloaded=fixture(storage,'reader',true,1.25);
  assert.equal(reloaded.width('name'),90);
  assert.equal(reloaded.definition('name').minWidth,undefined);
  assert.equal(reloaded.width('amount'),50);
  const applied=reloaded.applyCalls();
  reloaded.reread();
  assert.equal(reloaded.width('name'),90);
  assert.equal(reloaded.width('amount'),50);
  assert.equal(reloaded.applyCalls(),applied,'ordinary definition refresh must not replay unchanged column state');
  reloaded.binding.reset();await Promise.resolve();
  assert.equal(reloaded.definition('name').minWidth,150);
  assert.equal(reloaded.definition('name').maxWidth,300);
  assert.equal(reloaded.width('name'),225);
  assert.equal(reloaded.definition('amount').minWidth,175);
  assert.equal(reloaded.api.getColumnState().find(c=>c.colId==='name').flex,1);
  assert.equal(storage.getItem(gridWidthKey('reader','ledger')),null);
  reloaded.binding.dispose();
});

test('manual business widths use native limits; fixed columns, other owners and unscoped grids keep defaults',async()=>{
  const storage=memoryStorage(),scoped=fixture(storage);
  scoped.drag('amount',50);
  assert.equal(scoped.width('amount'),50);
  assert.equal(scoped.definition('amount').minWidth,undefined);
  scoped.drag('amount',0);
  assert.equal(scoped.width('amount'),36);
  scoped.drag('amount',460);
  assert.equal(scoped.width('amount'),460);
  scoped.drag('pick',100);
  assert.equal(scoped.width('pick'),28);
  const other=fixture(storage,'other');
  assert.equal(other.width('name'),180);
  const normal=fixture(memoryStorage(),'normal',false);
  normal.drag('name',620);
  assert.equal(normal.width('name'),240);
  normal.drag('name',50);
  assert.equal(normal.width('name'),120);
  await Promise.resolve();
  scoped.binding.dispose();other.binding.dispose();normal.binding.dispose();
});


test('the first content fit includes flexible columns and respects saved manual widths', async () => {
  const view = fixture(memoryStorage());
  const fitted = [];
  view.api.autoSizeColumns = columns => fitted.push(columns.map(column => column.getColId()));
  view.binding.fit();
  assert.ok(!fitted.at(-1).includes('name'));
  view.drag('amount', 64);
  await Promise.resolve();
  view.binding.fit(true);
  assert.ok(fitted.at(-1).includes('name'));
  assert.ok(!fitted.at(-1).includes('amount'));
  assert.equal(view.width('amount'), 64);
  view.binding.dispose();
});

test('a divider click or cancelled resize keeps automatic sizing and saved preferences',async()=>{
  const storage=memoryStorage(),grid=fixture(storage);
  grid.drag('name',180);
  assert.equal(storage.getItem(gridWidthKey('reader','ledger')),null);
  assert.equal(grid.api.getColumnState().find(c=>c.colId==='name').flex,1);
  assert.equal(grid.definition('name').minWidth,120);
  grid.cancelDrag('name',400);
  assert.equal(grid.width('name'),180);
  assert.equal(grid.api.getColumnState().find(c=>c.colId==='name').flex,1);
  assert.equal(storage.getItem(gridWidthKey('reader','ledger')),null);
  grid.drag('name',350);
  await Promise.resolve();
  const saved=storage.getItem(gridWidthKey('reader','ledger'));
  grid.drag('name',350);
  grid.cancelDrag('name',420);
  assert.equal(grid.width('name'),350);
  assert.equal(storage.getItem(gridWidthKey('reader','ledger')),saved);
  grid.binding.dispose();
});

test('filter clear reuses full widths; refreshed values, scale and manual widths stay isolated', t => {
  let width = 0, samples = 0, manual = false, editing = false;
  const full = [{id:1, text:'A'}, {id:2, text:'AAA'}];
  const state = {active:true, scale:1, layoutKey:'1:0', content:{rows:full, fullRows:full}, dragging:null};
  const definition = {field:'text', ...contentColumn('bounded', (row, measure) => {
    samples++;
    return measure.text(row.text);
  })};
  const column = { getColDef:() => definition, getColId:() => 'text', getActualWidth:() => width, getMinWidth:() => 10 };
  const api = {getAllDisplayedColumns:() => [column], getEditingCells:() => editing ? [{}] : [], isDestroyed:() => false,
    addEventListener() {}, removeEventListener() {}, setColumnWidths:changes => { width = changes[0].newWidth; }};
  const grid = sampleGrid(['text']);
  const root = {clientWidth:300, contains:() => false, querySelector:s => s === '.ag-root' ? grid : null,
    addEventListener() {}, removeEventListener() {}};
  const globals = {
    requestAnimationFrame:() => 1, cancelAnimationFrame:() => {}, ResizeObserver:class { disconnect() {} },
    getComputedStyle:() => ({fontFamily:'test', fontSize:'14px', fontWeight:'400'}),
    document:{activeElement:null, createElement:() => ({ getContext:() => ({measureText:text => ({width:text.length * 10})}) })},
  };
  let binding;
  t.after(() => binding?.dispose());
  for (const [key, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable:true });
    t.after(() => { if (original) Object.defineProperty(globalThis, key, original); else delete globalThis[key]; });
  }
  binding = bindContentColumnWidths(api, root, () => state, () => manual);
  binding.fit();
  const initial = width;
  state.content = {rows:full.slice(0,1), fullRows:full};
  binding.fit();
  state.content = {rows:full, fullRows:full};
  const beforeClear = samples;
  binding.fit();
  assert.equal(samples, beforeClear);
  assert.equal(width, initial);

  const replace = label => {
    const rows = [{...full[0], text:label}, full[1]];
    state.content = {rows, fullRows:rows};
  };
  replace('A'.repeat(12));
  editing = true;
  binding.fit();
  assert.equal(width, initial);
  editing = false;
  binding.fit();
  assert.ok(width > initial);
  state.scale = 1.4;
  state.layoutKey = '1.4:0';
  const beforeScale = samples;
  binding.fit();
  assert.ok(samples > beforeScale);
  width = 141;
  manual = true;
  state.layoutKey = '1.4:1';
  binding.fit();
  assert.equal(width, 141);
  manual = false;
  state.layoutKey = '1.4:2';
  assert.equal(binding.fit(), true);
  assert.equal(width, 120);
});

function sampleGrid(ids) {
  return {
    clientWidth: 320,
    headers: ids.map(id => ({getAttribute: () => id, querySelector: () => null})),
    cell: {paddingLeft: '5px', paddingRight: '5px'},
    querySelector(selector) { return selector === '.ag-row:not(.ag-row-pinned) .ag-cell' ? this.cell : null; },
    querySelectorAll(selector) { return selector === '.ag-header-cell[col-id]' ? this.headers : []; },
  };
}

function contentFixture(t, definitions, content) {
  const widths = new Map(Object.keys(definitions).map(id => [id, 0]));
  const columns = Object.entries(definitions).map(([id, definition]) => ({
    getColId: () => id, getActualWidth: () => widths.get(id), getMinWidth: () => 10, getColDef: () => definition,
  }));
  const grid = sampleGrid(Object.keys(definitions));
  const root = new EventTarget();
  const elements = new Set();
  Object.assign(root, {
    clientWidth: 320,
    querySelector: selector => selector === '.ag-root' ? grid : null,
    contains: element => elements.has(element),
  });
  let scheduled = 0, frame;
  const measureCalls = [];
  const document = {
    activeElement: null,
    createElement: () => ({getContext: () => ({
      measureText: text => { measureCalls.push(text); return {width: text.length * 10}; },
    })}),
  };
  class Element {
    constructor(textEditor = false) { this.textEditor = textEditor; elements.add(this); }
    matches() { return this.textEditor; }
  }
  const restore = [];
  for (const [key, value] of Object.entries({
    document, Element,
    requestAnimationFrame: callback => { frame = callback; return ++scheduled; }, cancelAnimationFrame: () => {},
    ResizeObserver: class {disconnect() {}},
    getComputedStyle: element => element === grid.cell ? element : {fontFamily: 'test', fontSize: '14px', fontWeight: '500'},
  })) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true });
    restore.push(() => { if (original) Object.defineProperty(globalThis, key, original); else delete globalThis[key]; });
  }
  const writes = [];
  const api = Object.assign(new EventTarget(), {
    getDisplayedRowCount: () => state.content.rows.length,
    getAllDisplayedColumns: () => columns, getEditingCells: () => [], isDestroyed: () => false,
    setColumnWidths(changes) {
      writes.push(changes);
      changes.forEach(({key, newWidth}) => widths.set(key, newWidth));
    },
  });
  const state = {active: true, scale: 1, layoutKey: 'test', dragging: null, content};
  const binding = bindContentColumnWidths(api, root, () => state, () => false);
  t.after(() => { binding.dispose(); restore.forEach(reset => reset()); });
  const focusout = (target, relatedTarget) => {
    const event = new Event('focusout');
    Object.defineProperties(event, {target: {value: target}, relatedTarget: {value: relatedTarget}});
    root.dispatchEvent(event);
  };
  return {api, writes, flush: () => frame(), document, state, grid, widths, binding, measureCalls, focusout, Element, scheduled: () => scheduled};
}

test('mount waits for a header and a body sample before caching full widths', t => {
  const rows = [{a: 'abcd', b: 'xyz'}];
  const {api, grid, state, binding, writes, measureCalls, flush} = contentFixture(t, {
    a: {field: 'a', ...contentColumn('bounded')},
    b: {field: 'b', ...contentColumn('bounded')},
  }, {rows, fullRows: rows});
  const [header] = grid.headers;
  grid.headers = [];
  assert.equal(binding.fit(), false);
  grid.headers = [header];
  grid.cell = null;
  assert.equal(binding.fit(), false);
  assert.deepEqual(writes, []);
  assert.deepEqual(measureCalls, []);
  grid.cell = {borderLeftWidth: '1px', borderRightWidth: '1px'};
  state.active = false;
  api.dispatchEvent(new Event('firstDataRendered'));
  flush();
  assert.deepEqual(writes, []);
  state.active = true;
  api.dispatchEvent(new Event('newColumnsLoaded'));
  flush();
  assert.deepEqual(writes, [[{key: 'a', newWidth: 42}, {key: 'b', newWidth: 32}]]);
  grid.headers = [];
  grid.cell = null;
  assert.equal(binding.fit(), true);
  assert.equal(writes.length, 1);
});

test('empty and fully filtered grids can fit without a body cell', t => {
  const {api, grid, binding, state, widths} = contentFixture(t, {
    a: {field: 'a', ...contentColumn('bounded')},
  }, {rows: []});
  grid.cell = null;
  assert.equal(binding.fit(), true);
  assert.equal(widths.get('a'), 10);
  state.content = {rows: [{a: 'abcd'}]};
  api.getDisplayedRowCount = () => 0;
  assert.equal(binding.fit(), true);
  assert.equal(widths.get('a'), 50);
});

test('20,306 cold rows produce the exact sorted p95 with one scan of each field', t => {
  const count = 20_306;
  let reads = 0;
  const rows = Array.from({length: count}, (_, index) => new Proxy({
    material: index < 18_000 ? '材'.repeat(5) : index < 19_290 ? '材'.repeat(21) : '材'.repeat(29),
    warehouse: index % 5 ? '库'.repeat(7) : '库'.repeat(13),
  }, {getOwnPropertyDescriptor: (row, field) => { reads++; return Reflect.getOwnPropertyDescriptor(row, field); }}));
  const totals = [{material: '合'.repeat(33), warehouse: '合'}];
  const fixture = contentFixture(t, {
    material: {field: 'material', headerName: '材', pinned: 'left', ...contentColumn('demand')},
    warehouse: {field: 'warehouse', headerName: '库', ...contentColumn('demand')},
  }, {rows, totals, fullRows: rows});
  const expected = ['material', 'warehouse'].map(id => {
    const samples = rows.map(row => row[id].length * 10).sort((a, b) => a - b);
    const typical = samples[Math.ceil(count * .95) - 1] + 10;
    const preferred = Math.max(samples.at(-1), totals[0][id].length * 10) + 10;
    return text(id, typical <= 132 ? typical : 10, preferred, id === 'material', typical);
  });
  for (const available of [280, 410, 530]) {
    fixture.grid.clientWidth = available;
    fixture.binding.fit();
    assert.deepEqual(Object.fromEntries(fixture.widths), layout(expected, available));
  }
  assert.equal(reads, count * 2);
  assert.equal(fixture.measureCalls.length, 9);
  fixture.state.content = {rows: rows.slice(0, 500), totals, fullRows: rows};
  fixture.binding.fit();
  const readsWhileFiltered = reads;
  assert.equal(readsWhileFiltered, (count + 500) * 2);
  fixture.state.content = {rows, totals, fullRows: rows};
  fixture.binding.fit();
  assert.equal(reads, readsWhileFiltered);
  assert.deepEqual(Object.fromEntries(fixture.widths), layout(expected, 530));
});

test('object and function cells are not measured as their string tags', t => {
  const fixture = contentFixture(t, {
    note: { field: 'note', headerName: 'H', ...contentColumn('bounded') },
  }, { rows: [{ note: {} }, { note: () => 0 }, { note: null }, { note: '甲' }, { note: 12 }, { note: false }] });
  fixture.binding.fit();
  assert.equal(fixture.widths.get('note'), 60);
  assert.equal(fixture.measureCalls.includes('[object Object]'), false);
  assert.equal(fixture.measureCalls.some(text => text.includes('=>')), false);
  assert.deepEqual(fixture.measureCalls.filter(text => text === '12' || text === 'false' || text === '甲').sort(), ['12', 'false', '甲']);
});

test('custom widths measure each row once', t => {
  const visited = [];
  const sample = (row, measure) => { visited.push(row.label); return measure.text(row.label) + measure.px(3); };
  const fixture = contentFixture(t, {id: {headerName: 'H', ...contentColumn('bounded', sample)}}, {rows: [{label: 'warm'}]});
  fixture.binding.fit();
  visited.length = 0;
  fixture.state.content = {rows: [{label: 'warm'}, {label: '鲜'.repeat(10)}, {label: 'warm'}]};
  fixture.binding.fit();
  assert.deepEqual(visited, ['warm', '鲜'.repeat(10), 'warm']);
  assert.equal(fixture.widths.get('id'), 113);
});

test('only releasing a text editor with a deferred fit schedules another frame', t => {
  const fixture = contentFixture(t, {id: {headerName: 'H', ...contentColumn('bounded')}}, {rows: []});
  const initial = fixture.scheduled();
  const buttonOrCheckbox = new fixture.Element();
  const editor = new fixture.Element(true), nextEditor = new fixture.Element(true);
  fixture.focusout(buttonOrCheckbox, null);
  fixture.focusout(editor, null);
  assert.equal(fixture.scheduled(), initial);
  fixture.document.activeElement = editor;
  fixture.binding.fit();
  fixture.focusout(buttonOrCheckbox, null);
  fixture.focusout(editor, nextEditor);
  assert.equal(fixture.scheduled(), initial);
  fixture.document.activeElement = null;
  fixture.focusout(nextEditor, buttonOrCheckbox);
  assert.equal(fixture.scheduled(), initial + 1);
  fixture.binding.fit();
  fixture.focusout(editor, null);
  assert.equal(fixture.scheduled(), initial + 1);
});

test('same-scope readback preserves rendered widths until a committed amount needs more room', t => {
  const fixture = contentFixture(t, {
    amount: { field: 'amount', headerName: '金额', ...contentColumn('bounded', undefined, undefined, { expand: true, growOnReadback: true }) },
    other: { field: 'other', headerName: '累计', ...contentColumn('bounded', undefined, undefined, { expand: true }) },
  }, { rows: [{ id: 1, amount: '1.00', other: '3.00' }], retainBy: row => row.id, retainWidthScope: 'project:2026' });
  const update = amount => { fixture.state.content = { ...fixture.state.content, rows: [{ id: 1, amount, other: '3.00' }] }; };
  fixture.binding.fit();
  const initial = Object.fromEntries(fixture.widths);
  update('123,456.00');
  fixture.binding.fit();
  assert.deepEqual(Object.fromEntries(fixture.widths), initial, 'the new amount fits the width already visible');
  fixture.document.activeElement = new fixture.Element(true);
  update('12,345,678,901,234.56');
  fixture.binding.fit();
  assert.deepEqual(Object.fromEntries(fixture.widths), initial, 'no resize while a text editor is active');
  fixture.document.activeElement = null;
  fixture.binding.fit();
  assert.deepEqual(Object.fromEntries(fixture.widths), { ...initial, amount: 220 });
  update('5.00');
  fixture.binding.fit();
  assert.deepEqual(Object.fromEntries(fixture.widths), { ...initial, amount: 220 }, 'readback never shrinks the widened column');
});
