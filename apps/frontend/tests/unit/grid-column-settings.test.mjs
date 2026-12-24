import assert from 'node:assert/strict';
import test from 'node:test';
import {
  applyColumnSettingsToDefs,
  extractColumnMeta,
  gridColumnSettingsKey,
  gridColumnSettingsStore,
  hasGroupedHeaders,
  isColumnSettingsCustomized,
  parseGridColumnSettings,
  reconcileColumnSettings,
  reorderColumnWithinGroup,
  setColumnPin,
  toggleColumnVisibility,
} from '../../src/shared/grid/grid-column-settings-state.ts';
import { gridWidthKey } from '../../src/shared/grid/grid-width-state.ts';

function memoryStorage() {
  const data = new Map();
  return {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
    _map: data,
  };
}

const sampleColumns = [
  { colId: 'select', headerName: '选择', pinned: 'left', lockPosition: 'left', lockVisible: true, width: 28 },
  { field: 'code', headerName: '编号', pinned: 'left', initialWidth: 100 },
  { field: 'name', headerName: '名称', initialFlex: 1, minWidth: 120 },
  { field: 'amount', headerName: '金额', initialWidth: 110 },
  { field: 'remark', headerName: '备注', flex: 2, minWidth: 140 },
  { colId: 'actions', headerName: '操作', pinned: 'right', width: 96 },
];

test('grouped headers are detected and degrade safely without losing children', () => {
  const grouped = [
    { field: 'project', headerName: '项目', pinned: 'left' },
    {
      headerName: '金额汇总',
      children: [
        { field: 'jan', headerName: '1月', initialFlex: 1 },
        { field: 'feb', headerName: '2月', pinned: 'left', initialFlex: 1, minWidth: 90 },
      ],
    },
  ];
  assert.equal(hasGroupedHeaders(grouped), true);
  assert.equal(hasGroupedHeaders(sampleColumns), false);
  assert.deepEqual(extractColumnMeta(grouped), []);

  const applied = applyColumnSettingsToDefs(grouped, null, { scale: 1, savedWidths: {} });
  assert.equal(applied.length, 2);
  assert.equal(applied[1].children.length, 2);
  assert.equal(applied[1].children[1].flex, null);
  assert.equal(applied[1].children[1].width, 90);
});

test('protected columns are excluded from configurable metadata and keep their original buckets', () => {
  const columns = [
    ...sampleColumns,
    { colId: 'ag-Grid-SelectionColumn', headerName: '', pinned: 'left' },
    { field: 'lockedVis', headerName: '必显', lockVisible: true },
    { field: 'chk', headerName: '勾选', checkboxSelection: true },
  ];
  const metas = extractColumnMeta(columns);
  const configurableIds = metas.filter(m => !m.locked).map(m => m.colId);
  assert.deepEqual(configurableIds, ['code', 'name', 'amount', 'remark', 'actions']);

  const reconciled = reconcileColumnSettings(metas, null);
  const defs = applyColumnSettingsToDefs(columns, reconciled, { scale: 1, savedWidths: {} });
  assert.equal(defs[0].colId, 'select');
  assert.equal(defs[1].colId, 'ag-Grid-SelectionColumn');
  assert.equal(defs[2].field, 'code');
  assert.equal(defs.at(-1).colId, 'actions');
});

test('schema reconciliation inserts added columns in definition order and silently drops removed columns', () => {
  const metas = extractColumnMeta(sampleColumns);
  const saved = [
    { colId: 'code', hide: false, pinned: 'left' },
    { colId: 'obsolete_col', hide: false, pinned: null },
    { colId: 'remark', hide: true, pinned: null },
    { colId: 'name', hide: false, pinned: null },
    { colId: 'actions', hide: false, pinned: 'right' },
  ];
  // 'amount' is new (defined right after 'name'); 'obsolete_col' was deleted.
  const reconciled = reconcileColumnSettings(metas, saved);
  assert.deepEqual(
    reconciled.map(e => [e.colId, e.hide, e.pinned]),
    [
      ['code', false, 'left'],
      ['remark', true, null],
      ['name', false, null],
      ['amount', false, null],
      ['actions', false, 'right'],
    ],
  );
  assert.equal(isColumnSettingsCustomized(metas, reconciled), true);
});

test('corrupted JSON and invalid payloads degrade safely to defaults', () => {
  assert.deepEqual(parseGridColumnSettings(null), { entries: null, invalid: false });
  assert.deepEqual(parseGridColumnSettings(''), { entries: null, invalid: false });
  assert.deepEqual(parseGridColumnSettings('{broken json'), { entries: null, invalid: true });
  assert.deepEqual(parseGridColumnSettings(JSON.stringify({ version: 2, columns: [] })), { entries: null, invalid: true });
  assert.deepEqual(parseGridColumnSettings(JSON.stringify({ version: 1, columns: 'not-array' })), { entries: null, invalid: true });

  const storage = memoryStorage();
  const key = gridColumnSettingsKey('user-a', 'demo-table');
  storage.setItem(key, '{not-valid-json');
  const store = gridColumnSettingsStore('user-a', 'demo-table', () => storage);
  assert.equal(store.getEntries(), null);
  assert.ok(store.getError().length > 0);
  const metas = extractColumnMeta(sampleColumns);
  const reconciled = reconcileColumnSettings(metas, store.getEntries());
  assert.equal(isColumnSettingsCustomized(metas, reconciled), false);
});

test('at least one configurable column always stays visible', () => {
  const metas = extractColumnMeta([
    { field: 'a', headerName: 'A' },
    { field: 'b', headerName: 'B' },
  ]);
  let entries = reconcileColumnSettings(metas, null);
  entries = toggleColumnVisibility(entries, 'a');
  assert.deepEqual(entries.map(e => [e.colId, e.hide]), [['a', true], ['b', false]]);

  // Attempting to hide the last remaining visible column is refused.
  const refused = toggleColumnVisibility(entries, 'b');
  assert.deepEqual(refused.map(e => [e.colId, e.hide]), [['a', true], ['b', false]]);

  // Even if saved storage somehow has every column hidden, reconciliation recovers one visible column.
  const recovered = reconcileColumnSettings(metas, [
    { colId: 'a', hide: true, pinned: null },
    { colId: 'b', hide: true, pinned: null },
  ]);
  assert.equal(recovered.some(e => !e.hide), true);
});

test('reorder only operates within the same pin group and respects before/after drop positions', () => {
  const metas = extractColumnMeta(sampleColumns);
  const initial = reconcileColumnSettings(metas, null);
  // Center group is [name, amount, remark].
  const movedAfter = reorderColumnWithinGroup(initial, null, 'name', 'remark', 'after');
  assert.deepEqual(
    movedAfter.filter(e => e.pinned === null).map(e => e.colId),
    ['amount', 'remark', 'name'],
  );

  const movedBefore = reorderColumnWithinGroup(movedAfter, null, 'name', 'remark', 'before');
  assert.deepEqual(
    movedBefore.filter(e => e.pinned === null).map(e => e.colId),
    ['amount', 'name', 'remark'],
  );

  // Cross-group drag attempt (left 'code' into center 'name') is ignored.
  const crossGroup = reorderColumnWithinGroup(initial, null, 'code', 'name', 'before');
  assert.deepEqual(crossGroup, initial);
});

test('dynamically pinning a flex column converts it to a concrete pixel width and unpinning restores flex', () => {
  const metas = extractColumnMeta(sampleColumns);
  const initial = reconcileColumnSettings(metas, null);
  const pinned = setColumnPin(initial, 'name', 'left');
  assert.deepEqual(
    pinned.filter(e => e.pinned === 'left').map(e => e.colId),
    ['code', 'name'],
  );

  const actualWidths = new Map([['name', 216]]);
  const pinnedDefs = applyColumnSettingsToDefs(sampleColumns, pinned, {
    scale: 1,
    savedWidths: {},
    actualWidths,
  });
  const namePinned = pinnedDefs.find(c => c.field === 'name');
  assert.equal(namePinned.pinned, 'left');
  assert.equal(namePinned.width, 216);
  assert.equal(namePinned.flex, null);
  assert.equal(namePinned.suppressAutoSize, true);

  // Saved manual width takes precedence over actualWidths when pinning.
  const pinnedWithManual = applyColumnSettingsToDefs(sampleColumns, pinned, {
    scale: 1.25,
    savedWidths: { name: 200 },
    actualWidths,
  });
  assert.equal(pinnedWithManual.find(c => c.field === 'name').width, 250);

  // Unpinning restores original initialFlex.
  const unpinned = setColumnPin(pinned, 'name', null);
  const unpinnedDefs = applyColumnSettingsToDefs(sampleColumns, unpinned, {
    scale: 1,
    savedWidths: {},
  });
  const nameRestored = unpinnedDefs.find(c => c.field === 'name');
  assert.equal(nameRestored.pinned, null);
  assert.equal(nameRestored.initialFlex, 1);
  assert.equal(nameRestored.width, undefined);

  // Pinned non-flex contentColumn (initialFlex: 0, initialWidth: 100) must not get a forced reactive width.
  const contentCols = [
    { field: 'seq', headerName: '序号', pinned: 'left', initialWidth: 100, initialFlex: 0, suppressAutoSize: true },
    { field: 'title', headerName: '标题', initialWidth: 100, initialFlex: 0, suppressAutoSize: true },
  ];
  const contentMetas = extractColumnMeta(contentCols);
  const contentPinned = setColumnPin(reconcileColumnSettings(contentMetas, null), 'title', 'left');
  const contentDefs = applyColumnSettingsToDefs(contentCols, contentPinned, { scale: 1, savedWidths: {} });
  assert.equal(contentDefs.find(c => c.field === 'seq').width, undefined);
  assert.equal(contentDefs.find(c => c.field === 'title').width, undefined);
});

test('column settings persistence syncs across instances and is independent from manual widths', () => {
  const storage = memoryStorage();
  const widthStorageKey = gridWidthKey('u1', 'contracts');
  const colStorageKey = gridColumnSettingsKey('u1', 'contracts');
  storage.setItem(widthStorageKey, JSON.stringify({ version: 1, widths: { name: 260 } }));

  const storeA = gridColumnSettingsStore('u1', 'contracts', () => storage);
  const storeB = gridColumnSettingsStore('u1', 'contracts', () => storage);
  let notifications = 0;
  const unsubA = storeA.subscribe(() => {});
  const unsubB = storeB.subscribe(() => { notifications++; });

  const metas = extractColumnMeta(sampleColumns);
  const customized = toggleColumnVisibility(reconcileColumnSettings(metas, null), 'remark');
  storeA.save(customized);
  assert.equal(notifications, 1);
  assert.deepEqual(storeB.getEntries(), customized);
  assert.ok(storage.getItem(colStorageKey));

  // Resetting column settings clears only column settings, leaving manual widths untouched.
  storeB.reset();
  assert.equal(storage.getItem(colStorageKey), null);
  assert.equal(storage.getItem(widthStorageKey), JSON.stringify({ version: 1, widths: { name: 260 } }));
  assert.equal(storeA.getEntries(), null);

  unsubA();
  unsubB();
});
