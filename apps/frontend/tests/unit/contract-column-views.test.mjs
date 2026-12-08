import test from 'node:test';
import assert from 'node:assert/strict';
import { contractColumnViews, showContractColumn } from '../../src/contract-column-views.ts';

test('contract views keep identity columns and expose the columns needed for each task', () => {
  assert.deepEqual(contractColumnViews.map(view => view.label), ['核对与子表', '归档与收发', '全部列']);
  const identity = ['project_seq', 'date', 'material', 'contract_no'];
  const amounts = ['contract_amt', 'inv_sum', 'trade_inv_sum', 'pay_sum', 'debt'];
  const filing = ['arch', 'arch_no', 'ret_date'];
  const columns = [...identity, ...amounts, ...filing];
  const shown = (view, showTrade = true) => columns.filter(key => showContractColumn(key, view, showTrade));
  assert.deepEqual(shown('all', false), columns);
  assert.deepEqual(shown('review'), [...identity, ...amounts]);
  assert.deepEqual(shown('review', false), [...identity, 'contract_amt', 'inv_sum', 'pay_sum', 'debt']);
  assert.deepEqual(shown('archive'), [...identity, ...filing]);
});
