import assert from 'node:assert/strict';
import test from 'node:test';
import { bigManualRead } from '../../src/features/big/big-manual.ts';

test('大表带入、改写和清空读回各自显示正确的来源', () => {
  const prior = { value: '1234.50', from: '2026-11' };
  const current = { value: '0.00', from: '' };
  assert.deepEqual(bigManualRead('mech_est', prior), { text: '1,234.50', sourceMonth: '2026-11' });
  assert.deepEqual(bigManualRead('mech_est', prior, '0'), { text: '0', sourceMonth: '' });
  assert.deepEqual(bigManualRead('mech_est', current), { text: '0.00', sourceMonth: '' });
  assert.deepEqual(bigManualRead('mech_est', current, ''), { text: '', sourceMonth: '' });
  assert.deepEqual(bigManualRead('mech_est', prior), { text: '1,234.50', sourceMonth: '2026-11' });
});

test('大表空值、开工年月、备注和被拒绝的输入保留原义', () => {
  assert.deepEqual(bigManualRead('contract', { value: null, from: '' }), { text: '', sourceMonth: '' });
  assert.deepEqual(bigManualRead('open_ym', { value: '2025-02', from: '2026-11' }),
    { text: '2025-02', sourceMonth: '2026-11' });
  assert.deepEqual(bigManualRead('note', { value: '包月机械', from: '' }), { text: '包月机械', sourceMonth: '' });
  assert.deepEqual(bigManualRead('contract', { value: '20.00', from: '2026-10' }, '12x'),
    { text: '12x', sourceMonth: '' });
});
