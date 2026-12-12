import assert from 'node:assert/strict';
import test from 'node:test';
import { body, requestJson } from '../../src/shared/api/api.ts';

for (const [label, init, expected] of [
  ['no caller headers', {}, { accept: 'application/json' }],
  ['JSON body', body({ id: 1 }), { accept: 'application/json', 'content-type': 'application/json' }],
  ['plain object', { headers: { Accept: 'text/plain', Authorization: 'test' } },
    { accept: 'text/plain', authorization: 'test' }],
  ['Headers instance', { headers: new Headers({ 'X-Caller': 'unit' }) },
    { accept: 'application/json', 'x-caller': 'unit' }],
  ['tuple list', { headers: [['accept', ''], ['Content-Type', 'text/csv'], ['X-Caller', 'unit']] },
    { accept: '', 'content-type': 'text/csv', 'x-caller': 'unit' }],
]) {
  test('requestJson sends the expected headers for ' + label, async t => {
    const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({}));
    await requestJson('/example', init);
    const [, options] = fetch.mock.calls[0].arguments;
    assert.deepEqual(Object.fromEntries(new Headers(options.headers)), expected);
    if (init.headers instanceof Headers) assert.equal(init.headers.has('accept'), false);
  });
}
