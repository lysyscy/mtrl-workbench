import assert from 'node:assert/strict';
import test from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { ApiError } from '../../src/shared/api/api.ts';
import { CellSaveQueue } from '../../src/shared/api/cell-save.ts';
import {
  MissingRowDrafts, ReadModeCell, ReadModeTextCell, createReadModeCellSession, discardReadModeCellDraft,
  readModeCellState, readModeEditorKey,
} from '../../src/shared/grid/read-mode-cell.tsx';

test('read mode renders the custom value and source without mounting an editor', () => {
  const html = renderToStaticMarkup(createElement(ReadModeCell, {
    cellKey: 'mech_est', label: '机械费测算', value: '1234.50',
    readDescription: '带入自 2026-11',
    saves: { drafts: {}, busy: false, uncertain: false, error: '' },
    onChange: () => assert.fail('read mode must not change the value'),
    beforeActivate: () => assert.fail('read mode must not request confirmation'),
    renderRead: (value, hasDraft) => {
      assert.equal(value, '1234.50');
      assert.equal(hasDraft, false);
      return createElement('span', null, '1,234.50 ', createElement('small', null, '2026-11 带入'));
    },
    renderEditor: () => assert.fail('read mode must not mount the editor'),
  }));
  assert.match(html, /<button[^>]*type="button"/);
  const description = html.match(/<button[^>]*aria-describedby="([^"]+)"/);
  assert.ok(description, 'the read button references a description');
  assert.ok(html.includes(`<span id="${description[1]}" hidden="">带入自 2026-11</span>`));
  assert.match(html, /1,234\.50 <small>2026-11 带入<\/small>/);
  assert.doesNotMatch(html, /<input\b|\bant-select\b/);
});

test('a read-mode session waits for confirmation and finishes only once per activation', async () => {
  let opens = 0;
  const session = createReadModeCellSession(() => { opens++; });
  session.activate(() => false);
  assert.equal(opens, 0);
  assert.equal(session.finish(), false);

  const approval = Promise.withResolvers();
  session.activate(() => approval.promise);
  session.activate(() => assert.fail('a confirmation is already pending'));
  assert.equal(opens, 0);
  approval.resolve(true);
  await approval.promise;
  assert.equal(opens, 1);
  assert.equal(session.finish(), true, 'commit closes the editor');
  assert.equal(session.finish(), false, 'blur after commit cannot submit twice');

  session.activate();
  assert.equal(opens, 2);
  assert.equal(session.finish(), true, 'cancel closes the editor');
  assert.equal(session.finish(), false, 'blur after cancel cannot submit');

  const stale = Promise.withResolvers();
  session.activate(() => stale.promise);
  session.reset();
  stale.resolve(true);
  await stale.promise;
  assert.equal(opens, 2, 'a lock or unmount invalidates outstanding approval');
  const failed = Promise.reject(new Error('confirmation unavailable'));
  session.activate(() => failed);
  await assert.rejects(failed);
  assert.equal(opens, 2);
  session.activate(() => true);
  assert.equal(opens, 3);
});

test('Enter and Escape never finish an editor during IME composition', () => {
  const idle = { active: false, isComposing: false, keyCode: 0 };
  for (const composing of [{ active: true }, { isComposing: true }, { keyCode: 229 }]) {
    assert.equal(readModeEditorKey('Enter', { ...idle, ...composing }), undefined);
    assert.equal(readModeEditorKey('Escape', { ...idle, ...composing }), undefined);
  }
  assert.equal(readModeEditorKey('Enter', idle), 'commit');
  assert.equal(readModeEditorKey('Escape', idle), 'cancel');
  assert.equal(readModeEditorKey('Tab', idle), undefined);
  assert.equal(readModeEditorKey('F2', idle), undefined);
});

test('an oil amount uses a read button with formatted text and keeps its existing invalid state', () => {
  const html = renderToStaticMarkup(createElement(ReadModeTextCell, {
    label: '充值金额', value: '1234.50', shown: '1,234.50', invalid: true, disabled: false,
    change: () => assert.fail('rendering cannot edit'), save: () => assert.fail('rendering cannot save'),
  }));
  assert.match(html, /<button[^>]*aria-invalid="true"[^>]*>1,234\.50<\/button>/);
  assert.doesNotMatch(html, /<input\b/);
});

test('only a missing row offers a named cancel action, and only after the rows are loaded', () => {
  const drafts = { a: { row: '1', label: '甲仓金额' }, b: { row: '2', label: '乙仓金额' } };
  const render = rowKeys => renderToStaticMarkup(createElement(MissingRowDrafts, {
    drafts, rowKeys, draftRowKey: draft => draft.row, label: draft => draft.label, disabled: false, cancel: () => {},
  }));
  assert.equal(render(undefined), '');
  assert.equal(render(new Set(['1', '2'])), '');
  const html = render(new Set(['1']));
  assert.match(html, /aria-label="取消乙仓金额的输入"/);
  assert.equal((html.match(/<button\b/g) ?? []).length, 1);
  assert.doesNotMatch(html, /甲仓/);
});

test('queue failure, retry and scoped cancel preserve the unknown-receipt lock through readback', async () => {
  const sent = [];
  let rejectWrite = true, rejectRead = false;
  const queue = new CellSaveQueue(() => ({
    enabled: true,
    write: async draft => {
      sent.push(draft.value);
      if (rejectWrite) throw new ApiError('金额不合法', 400);
    },
    read: async () => { if (rejectRead) throw new Error('读回失败'); },
    acknowledge: (current, submitted) => current === submitted ? undefined : current,
    saved: () => '',
  }));
  const idle = () => new Promise(resolve => {
    if (!queue.getSnapshot().busy) { resolve(); return; }
    const release = queue.subscribe(() => { if (!queue.getSnapshot().busy) { release(); resolve(); } });
  });
  const cellState = key => {
    const snapshot = queue.getSnapshot();
    return readModeCellState(snapshot, snapshot.drafts[key]);
  };
  const renderCell = key => renderToStaticMarkup(createElement(ReadModeCell, {
    cellKey: key, label: '金额', value: '20', onChange: () => {},
    saves: { ...queue.getSnapshot(), save: queue.save, update: queue.update },
  }));
  queue.update(() => ({ a: { value: '30', error: '' }, b: { value: '40', error: '' } }));
  queue.save('a');
  assert.deepEqual(cellState('a'), { kind: 'saving' });
  assert.deepEqual(cellState('untouched'), { kind: 'ready' }, 'saving one cell leaves another available');
  assert.match(renderCell('a'), /role="status"[^>]*>保存中/);
  await idle();
  assert.deepEqual(cellState('a'), { kind: 'error', reason: '金额不合法' });
  const rejected = renderCell('a');
  assert.match(rejected, /role="alert"[^>]*>金额不合法<\/span>/);
  assert.match(rejected, /<button[^>]*>重试<\/button><button[^>]*>取消<\/button>/);
  rejectWrite = false;
  rejectRead = true;
  queue.save('a', true);
  await idle();

  assert.equal(cellState('a').kind, 'unknown');
  assert.equal(cellState('untouched').kind, 'unknown');
  const locked = renderCell('a');
  assert.match(locked, /<button[^>]*disabled/);
  assert.match(locked, /保存，重读失败/);
  assert.doesNotMatch(locked, />重试<|>取消<|<input\b/);
  queue.update(drafts => discardReadModeCellDraft(drafts, 'a'));
  assert.deepEqual(queue.getSnapshot().drafts, { b: { value: '40', error: '' } });
  queue.save('b', true);
  assert.deepEqual(sent, ['30', '30']);
  assert.equal(cellState('b').kind, 'unknown');
  assert.equal(await queue.reread(), false);
  queue.confirm();
  assert.equal(cellState('b').kind, 'unknown');
  rejectRead = false;
  assert.equal(await queue.reread(), true);
  assert.equal(cellState('b').kind, 'unknown');
  queue.confirm();
  assert.deepEqual(cellState('b'), { kind: 'ready' });
  queue.dispose();
});
