import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import test, { beforeEach } from 'node:test';
import { act, createElement, useLayoutEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { contentColumn } from '../../src/shared/grid/grid-content-widths.ts';
import { useGridColumns } from '../../src/shared/grid/grid-columns.ts';
import { gridColumnSettingsKey } from '../../src/shared/grid/grid-column-settings-state.ts';
import { gridWidthKey } from '../../src/shared/grid/grid-width-state.ts';
import { GridWidthOwner } from '../../src/shared/grid/grid-width-owner.ts';

class Header extends EventTarget {
  contains() { return false; }
  closest(selector) { return ['.ag-header-cell-resize', '.ag-header-cell'].includes(selector) ? this : null; }
  getAttribute(name) { return name === 'col-id' ? this.id : null; }
}

beforeEach(() => {
  const data = new Map();
  const localStorage = {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
  };
  Object.assign(globalThis, {
    IS_REACT_ACT_ENVIRONMENT: true,
    window: Object.assign(new EventTarget(), { HTMLIFrameElement: class {}, localStorage }),
    document: new EventTarget(),
    Element: Header,
    ResizeObserver: class { observe() {} disconnect() {} },
    cancelAnimationFrame() {},
  });
});

function leaves(columns) {
  return columns.flatMap(column => column.children ? leaves(column.children) : column);
}

function fakeGrid() {
  const listeners = new Map();
  const emit = (type, event = {}) => listeners.get(type)?.forEach(listener => listener(event));
  let definitions, byId, states = new Map();
  const column = id => ({
    getColId: () => id,
    getColDef: () => byId.get(id),
    getActualWidth: () => states.get(id).width,
    getFlex: () => states.get(id).flex,
    getMinWidth: () => 20,
  });

  function update(id, patch, current) {
    const def = byId.get(id);
    const next = current ?? {
      colId: id, width: def.initialWidth ?? 200, flex: def.initialFlex || null,
      pinned: null, hide: false, sort: null,
    };
    for (const key of ['width', 'flex', 'pinned', 'hide', 'sort']) {
      if (patch[key] !== undefined) next[key] = patch[key];
    }
    next.width = Math.max(def.minWidth ?? 20, Math.min(def.maxWidth ?? Infinity, next.width));
    return next;
  }

  const api = {
    isDestroyed: () => false,
    addEventListener(type, listener) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(listener);
    },
    removeEventListener: (type, listener) => listeners.get(type)?.delete(listener),
    getGridOption: key => key === 'columnDefs' ? definitions : undefined,
    getColumn: id => states.has(id) ? column(id) : null,
    getColumnState: () => [...states.values()].map(state => ({ ...state })),
    getAllDisplayedColumns: () => api.getColumnState().filter(s => !s.hide).map(s => column(s.colId)),
    autoSizeColumns() {},
    applyColumnState({ state, applyOrder }) {
      for (const patch of state) update(patch.colId, patch, states.get(patch.colId));
      if (applyOrder) states = new Map([...state.map(({ colId }) => [colId, states.get(colId)]), ...states]);
    },
    resetColumnState() {
      states = new Map([...byId].map(([id, def]) => [id, update(id, def)]));
    },
  };
  function load(next) {
    definitions = next;
    byId = new Map(leaves(next).map(def => [def.colId ?? def.field, def]));
    // AG applies initialWidth and initialFlex only on creation or reset.
    states = new Map([...byId].map(([id, def]) => [id, update(id, def, states.get(id))]));
    queueMicrotask(() => emit('newColumnsLoaded'));
  }
  return { api, load, emit, state: id => states.get(id), def: id => byId.get(id) };
}

const defaults = [
  { field: 'name', width: 160, minWidth: 100, maxWidth: 200, flex: 2 },
  { field: 'memo', width: 120, flex: 1 },
  { field: 'code', width: 90 },
  { field: 'amount', width: 110 },
];

globalThis.MockGrid = function AgGridReact({ columnDefs, onGridReady, onFirstDataRendered }) {
  useLayoutEffect(() => {
    const { api, load, emit } = fakeGrid();
    load(columnDefs);
    Object.assign(api, {
      setGridOption() {}, getEditingCells: () => [], getPinnedBottomRowCount: () => 0,
      isAnimationFrameQueueEmpty: () => true,
      emit, getDisplayedRowCount: () => 1,
      renderData: () => onFirstDataRendered({ api }),
      autoSizeColumns() { api.fits++; }, resetRowHeights() { api.resets++; },
      fits: 0, resets: 0,
    });
    queueMicrotask(() => onGridReady({ api }));
    return () => emit('gridPreDestroyed');
  }, []);
  return null;
};

const hooks = registerHooks({
  resolve(name, context, next) {
    if (name === 'ag-grid-react') return { url: 'data:text/javascript,export const AgGridReact = globalThis.MockGrid', shortCircuit: true };
    if (name === './grid-column-settings') return {
      url: 'data:text/javascript,export const GridColumnSettingsTrigger = () => null', shortCircuit: true,
    };
    if (name === 'antd/es/button') return { url: 'data:text/javascript,export default "button"', shortCircuit: true };
    return next(name, context);
  },
});
const { ReadGrid, BusinessGrid } = await import('../../src/shared/grid/business-grid.tsx');
hooks.deregister();
delete globalThis.MockGrid;

function mockGridDom() {
  Object.assign(globalThis, {
    MutationObserver: ResizeObserver, requestAnimationFrame: queueMicrotask, getComputedStyle: () => ({}),
  });
  document.createElement = tag => Object.assign(new Header(), {
    nodeType: 1, tagName: tag.toUpperCase(), ownerDocument: document, style: {}, dataset: {}, clientWidth: 800,
    appendChild() {}, removeChild() {}, setAttribute() {}, removeAttribute() {},
    querySelector() { return this; }, querySelectorAll: () => [],
  });
}

for (const Grid of [BusinessGrid, ReadGrid]) {
  test(`${Grid.name} waits for content samples even when the measured width is unchanged`, async t => {
    mockGridDom();
    let api, layout, hasCell = false;
    const create = document.createElement.bind(document);
    document.createElement = tag => Object.assign(create(tag), {
      getContext: () => ({measureText: text => ({width: text.length * 10})}),
      setAttribute(name, value) { if (name === 'data-layout-state') layout = value; },
      querySelector(selector) {
        if (selector === '.ag-row:not(.ag-row-pinned) .ag-cell') return hasCell ? this : null;
        if (selector.startsWith('.ag-body-vertical-scroll')) return null;
        return this;
      },
      querySelectorAll: selector => selector === '.ag-header-cell[col-id]'
        ? [{getAttribute: () => 'code', querySelector: () => null}] : [],
    });
    const react = createRoot(document.createElement('div'));
    t.after(() => act(async () => react.unmount()));
    const rows = [{code: '0123456789'}];
    await act(async () => react.render(createElement(Grid, {
      table: t.name, rows, rowId: () => '1', scale: 1, domLayout: 'normal', singleLine: true,
      columns: [{field: 'code', ...contentColumn('bounded')}], contentWidths: {rows},
      grid: {onGridReady: event => { api = event.api; }},
    })));
    if (Grid === ReadGrid) await act(async () => api.renderData());
    assert.equal(layout, 'preparing');
    hasCell = true;
    await act(async () => api.emit(Grid === BusinessGrid ? 'firstDataRendered' : 'gridSizeChanged'));
    assert.equal(layout, 'ready');
    assert.equal(api.getColumn('code').getActualWidth(), 100);
  });
}

for (const [Grid, rows] of [[ReadGrid, [{}]], [ReadGrid, []], [BusinessGrid, [{}]]]) {
  test(`${Grid.name} fits each new grid after an owner change ${rows.length ? 'with data' : 'without data'}`, async t => {
    mockGridDom();
    const react = createRoot(document.createElement('div'));
    t.after(() => act(async () => react.unmount()));
    const instances = [];
    const props = {
      table: t.name, rows, rowId: () => '1', scale: 1, domLayout: 'normal', singleLine: true,
      columns: [{ field: 'code', width: 90 }], fitOnFirstRender: true,
      grid: { onGridReady: ({ api }) => instances.push(api) },
    };
    for (const owner of ['alice', 'bob']) {
      await act(async () => react.render(createElement(GridWidthOwner, { value: owner }, createElement(Grid, props))));
      const api = instances.at(-1);
      if (Grid === ReadGrid && rows.length) {
        assert.equal(api.fits, 0, owner);
        await act(async () => api.renderData());
      }
      assert.equal(api.fits, 1, owner);
      if (Grid === ReadGrid) assert.equal(api.resets, 1, owner);
    }
    assert.equal(instances.length, 2);
  });
}

async function mount(t, { columns = defaults, scale = 1, enabled = true, prepared = false, table = t.name } = {}) {
  const root = { current: new Header() };
  const grid = fakeGrid();
  const { api, load, emit } = grid;
  let current;
  function Probe() {
    const result = useGridColumns({ table, root, columns, scale, active: true, columnSettings: enabled,
      prepared: prepared ? { scope: 'ledger', hasRows: true } : undefined });
    useLayoutEffect(() => { current = result; });
    useLayoutEffect(() => load(result.definitions), [result.definitions]);
    return null;
  }
  const react = createRoot(Object.assign(new EventTarget(), { nodeType: 1, tagName: 'DIV', ownerDocument: document }));
  t.after(async () => {
    emit('gridPreDestroyed');
    await act(async () => react.unmount());
  });
  await act(async () => react.render(createElement(Probe)));
  await act(async () => {
    current.attach(api);
  });
  return {
    ...grid,
    get settings() { return current.settings; },
    get widths() { return current.widths; },
    setScale: next => act(async () => {
      scale = next;
      react.render(createElement(Probe));
    }),
    order: () => api.getColumnState().map(s => s.colId),
    start: id => act(async () => {
      root.current.id = id;
      root.current.dispatchEvent(Object.assign(new Event('pointerdown'), { button: 0 }));
    }),
    resize: (id, width, finished = true) => act(async () => {
      api.applyColumnState({ state: [{ colId: id, width }] });
      emit('columnResized', { source: 'uiColumnResized', finished, column: api.getColumn(id) });
    }),
    pin: (id, side) => act(async () => current.settings.setPin(id, side)),
  };
}

test('drag lifts bounds immediately, cancellation restores flex, and only a finished resize persists', async t => {
  const g = await mount(t, { scale: 1.25 });
  const saved = () => window.localStorage.getItem(gridWidthKey('anonymous', t.name));
  await g.start('name');
  assert.equal(g.state('name').flex, null);
  assert.equal(g.def('name').minWidth, undefined);
  assert.equal(g.def('name').maxWidth, undefined);
  await g.resize('name', 350, false);
  assert.equal(g.state('name').width, 350);
  assert.equal(saved(), null);
  await act(async () => g.emit('dragCancelled'));
  assert.equal(g.state('name').width, 160);
  assert.equal(g.state('name').flex, 2);
  assert.equal(g.def('name').maxWidth, 200);
  assert.equal(saved(), null);
  await g.start('name');
  await g.resize('name', 75);
  assert.deepEqual(JSON.parse(saved()), { version: 1, widths: { name: 60 } });
  assert.equal(g.state('name').width, 75);
  const peer = await mount(t);
  assert.equal(peer.state('name').width, 60);
  assert.equal(peer.state('name').flex, null);
});

for (const side of ['left', 'right']) {
  test(`unpinning from ${side} restores automatic flex but keeps a manual width`, async t => {
    const g = await mount(t, { scale: 1.25 });
    g.api.applyColumnState({ state: [{ colId: 'name', width: 186 }] });
    await g.pin('name', side);
    assert.equal(g.state('name').pinned, side);
    assert.equal(g.state('name').flex, null);
    assert.equal(g.state('name').width, 186);
    await g.pin('name', null);
    assert.equal(g.state('name').pinned, null);
    assert.equal(g.state('name').flex, 2);
    await g.start('name');
    await g.resize('name', 315);
    await g.pin('name', side);
    assert.equal(g.state('name').width, 315);
    await g.pin('name', null);
    assert.equal(g.state('name').pinned, null);
    assert.equal(g.state('name').flex, null);
    assert.equal(g.state('name').width, 315);
  });
}

test('width reset keeps column settings, protected positions and live sort', async t => {
  const columns = [
    ...defaults, { colId: 'actions', pinned: 'right', lockPosition: 'right' },
    { colId: 'select', pinned: 'left', lockVisible: true }, { colId: 'index', lockPosition: true },
  ];
  const g = await mount(t, { columns });
  await g.start('name');
  await g.resize('name', 340);
  await g.pin('amount', 'right');
  await g.pin('code', 'left');
  await act(async () => g.settings.reorder(null, 'memo', 'name', 'before'));
  await act(async () => g.settings.toggleVisible('memo'));
  g.api.applyColumnState({ state: [{ colId: 'name', sort: 'desc' }] });
  const expected = ['select', 'code', 'index', 'memo', 'name', 'amount', 'actions'];
  assert.deepEqual(g.order(), expected);
  await act(async () => g.widths.reset());
  assert.equal(g.widths.custom, false);
  assert.equal(g.state('name').flex, 2);
  assert.equal(g.state('name').width, 160);
  assert.equal(g.def('name').maxWidth, 200);
  assert.deepEqual(g.order(), expected);
  assert.equal(g.state('memo').hide, true);
  assert.equal(g.state('code').pinned, 'left');
  assert.equal(g.state('amount').pinned, 'right');
  assert.equal(g.state('name').sort, 'desc');
  assert.deepEqual(g.settings.entries.map(e => e.colId), ['code', 'memo', 'name', 'amount']);
});

test('a pinned automatic flex column keeps the measured pixels through scale and width reset', async t => {
  const g = await mount(t, { prepared: true });
  g.api.applyColumnState({ state: [{ colId: 'name', width: 186 }] });
  await g.pin('name', 'right');
  assert.equal(g.state('name').flex, null);
  await g.setScale(1.25);
  assert.equal(g.state('name').width, 186);
  await g.start('memo');
  await g.resize('memo', 310);
  await act(async () => g.widths.reset());
  assert.equal(g.state('name').width, 186);
  await g.pin('name', null);
  assert.equal(g.state('name').flex, 2);
});

test('resetting a manually resized then pinned flex column matches a fresh grid', async t => {
  const g = await mount(t, { prepared: true });
  await g.start('memo');
  await g.resize('memo', 310);
  await g.pin('memo', 'right');
  assert.equal(g.state('memo').width, 310);
  await act(async () => g.widths.reset());
  const fresh = await mount(t, { prepared: true });
  assert.equal(fresh.state('memo').width, 120);
  assert.equal(g.state('memo').pinned, 'right');
  assert.equal(g.state('memo').width, fresh.state('memo').width);
});

test('scale updates the mounted grid without losing manual widths or pinned settings', async t => {
  const g = await mount(t, { prepared: true });
  await g.start('name');
  await g.resize('name', 320);
  await g.pin('name', 'right');
  await act(async () => g.settings.toggleVisible('code'));
  await g.setScale(1.25);
  assert.equal(g.state('name').width, 400);
  assert.equal(g.state('name').flex, null);
  assert.equal(g.state('name').pinned, 'right');
  assert.equal(g.state('code').hide, true);
  assert.deepEqual(g.order(), ['memo', 'code', 'amount', 'name']);
  await g.setScale(1);
  assert.equal(g.state('name').width, 320);
});

test('settings reset restores default order and automatic flex without clearing manual widths', async t => {
  const g = await mount(t);
  await g.start('name');
  await g.resize('name', 330);
  await g.pin('name', 'right');
  await g.pin('memo', 'left');
  await act(async () => g.settings.toggleVisible('amount'));
  assert.equal(g.state('memo').flex, null);
  await act(async () => g.settings.reset());
  assert.equal(g.settings.customized, false);
  assert.deepEqual(g.order(), ['name', 'memo', 'code', 'amount']);
  assert.equal(g.state('amount').hide, false);
  assert.equal(g.state('memo').pinned, null);
  assert.equal(g.state('memo').flex, 1);
  assert.equal(g.state('name').pinned, null);
  assert.equal(g.state('name').flex, null);
  assert.equal(g.state('name').width, 330);
  assert.deepEqual(JSON.parse(window.localStorage.getItem(gridWidthKey('anonymous', t.name))).widths, { name: 330 });
});

for (const grouped of [true, false]) {
  test(`${grouped ? 'grouped' : 'disabled'} settings still strip pinned flex in prepared columns`, async t => {
    const items = [{ ...defaults[0], pinned: 'left' }, defaults[1]];
    const columns = grouped ? [{ headerName: 'Details', children: items }] : items;
    const g = await mount(t, { columns, enabled: grouped, prepared: true });
    assert.equal(g.settings.enabled, false);
    assert.equal(g.state('name').flex, null);
    assert.equal(g.state('name').width, 160);
    assert.equal(g.def('name').suppressAutoSize, true);
    assert.equal(g.state('memo').flex, 1);
    await g.pin('memo', 'right');
    assert.equal(g.state('memo').pinned, null);
  });
}

test('prepared grid loads pinned columns at scale and restores only unsaved flex on unpin', async t => {
  window.localStorage.setItem(gridWidthKey('anonymous', t.name), JSON.stringify({
    version: 1, widths: { name: 240 },
  }));
  window.localStorage.setItem(gridColumnSettingsKey('anonymous', t.name), JSON.stringify({
    version: 1, columns: [
      { colId: 'name', pinned: 'left', hide: false },
      { colId: 'memo', pinned: 'right', hide: false },
    ],
  }));
  const g = await mount(t, { scale: 1.25, prepared: true });
  assert.equal(g.state('name').pinned, 'left');
  assert.equal(g.state('name').width, 300);
  assert.equal(g.state('memo').pinned, 'right');
  assert.equal(g.state('memo').flex, null);
  await g.pin('name', null);
  await g.pin('memo', null);
  assert.equal(g.state('name').width, 300);
  assert.equal(g.state('name').flex, null);
  assert.equal(g.state('memo').flex, 1);
});

test('mounted grids share widths and settings only within the same table', async t => {
  const g = await mount(t);
  const peer = await mount(t, { scale: 1.25, prepared: true });
  const other = await mount(t, { table: 'other' });
  await g.start('name');
  await g.resize('name', 320);
  await g.pin('memo', 'left');
  assert.equal(peer.state('memo').flex, null);
  await g.pin('memo', null);
  assert.equal(peer.state('memo').flex, 1);
  await g.pin('amount', 'right');
  await act(async () => g.settings.toggleVisible('code'));
  assert.equal(peer.state('name').width, 400);
  assert.equal(peer.state('amount').pinned, 'right');
  assert.equal(peer.state('code').hide, true);
  assert.equal(other.state('name').width, 160);
  assert.equal(other.settings.customized, false);
  await act(async () => peer.widths.reset());
  assert.equal(g.state('name').flex, 2);
  assert.equal(g.state('code').hide, true);
});

test('settings reload from storage, recover from invalid data and report failed writes', async t => {
  const key = gridColumnSettingsKey('anonymous', t.name);
  assert.equal(key, `mtrl:grid-columns:v1:${JSON.stringify(['anonymous', t.name])}`);
  const reload = raw => act(async () => {
    window.localStorage.setItem(key, raw);
    window.dispatchEvent(Object.assign(new Event('storage'), { key }));
  });
  const g = await mount(t);
  await act(async () => g.settings.toggleVisible('code'));
  const saved = window.localStorage.getItem(key);
  await act(async () => g.settings.reset());
  assert.equal(window.localStorage.getItem(key), null);
  await reload(saved);
  assert.equal(g.state('code').hide, true);
  await g.pin('name', 'left');
  await reload('{');
  assert.equal(g.state('name').flex, 2);
  assert.equal(g.state('code').hide, false);
  assert.ok(g.settings.error);
  await reload(saved);
  assert.equal(g.settings.error, '');
  window.localStorage.setItem = () => { throw new Error('quota'); };
  await g.pin('amount', 'right');
  assert.equal(g.state('amount').pinned, 'right');
  assert.ok(g.settings.error);
  assert.equal(window.localStorage.getItem(key), saved);
});
