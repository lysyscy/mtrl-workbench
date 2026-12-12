import test from 'node:test';
import assert from 'node:assert/strict';
import { createInlineFieldQueue } from '../../src/shared/api/inline-field-queue.ts';

const noop = () => {};

test('saving a value then advancing archive status completes both writes in order', async () => {
  const queue = createInlineFieldQueue(noop, noop);
  const writes = [];
  const firstWrite = Promise.withResolvers();
  const first = queue.push('1:arch_no', async () => {
    writes.push('arch_no');
    return firstWrite.promise;
  }, noop);
  const second = queue.push('1:arch', async () => { writes.push('arch'); return 'saved'; }, noop);
  assert.deepEqual(writes, ['arch_no']);
  firstWrite.resolve('saved');
  assert.deepEqual(await Promise.all([first, second]), [true, true]);
  assert.deepEqual(writes, ['arch_no', 'arch']);
  assert.equal(queue.running, false);
});

test('a superseded pending value settles false and only its replacement is written', async () => {
  const queue = createInlineFieldQueue(noop, noop);
  const firstWrite = Promise.withResolvers();
  const first = queue.push('2:arch_no', () => firstWrite.promise, noop);
  const stale = queue.push('2:remark', () => assert.fail('stale value was written'), noop);
  const latest = queue.push('2:remark', async () => 'saved', noop);
  assert.equal(await stale, false);
  firstWrite.resolve('saved');
  assert.deepEqual(await Promise.all([first, latest]), [true, true]);
  assert.equal(await queue.push('2:ret_date', async () => 'saved', noop), true);
});

test('an explicit rejection lets the next independent field save', async () => {
  const queue = createInlineFieldQueue(noop, noop);
  const response = Promise.withResolvers();
  const rejected = queue.push('1:arch_no', () => response.promise, noop);
  const following = queue.push('2:ret_date', async () => 'saved', () => assert.fail('independent write was interrupted'));
  response.resolve('rejected');
  assert.deepEqual(await Promise.all([rejected, following]), [false, true]);
});

test('an unknown outcome leaves the next field unsaved and tells its editor it was interrupted', async () => {
  const queue = createInlineFieldQueue(noop, noop);
  const response = Promise.withResolvers();
  const unknown = queue.push('1:arch_no', () => response.promise, noop);
  let interrupted = false;
  const following = queue.push('2:ret_date', () => assert.fail('write ran during an unknown outcome'), () => { interrupted = true; });
  response.resolve('pause');
  assert.deepEqual(await Promise.all([unknown, following]), [false, false]);
  assert.equal(interrupted, true);
  assert.equal(queue.running, false);
});
