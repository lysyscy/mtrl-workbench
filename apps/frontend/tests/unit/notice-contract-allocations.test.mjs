import test from 'node:test';
import assert from 'node:assert/strict';
import { allocationSummary, allocationsChanged, currentAllocations, fillRemainingAllocation, linkPayload, matchesCandidateFilter, moveAllocation, pinCurrentCandidates, remainingForRow, selectSingleContract, toggleContract }
  from '../../src/features/notices/notice-contract-allocations.ts';
import { readPaymentContext, settlementWarnings, termWarnings } from '../../src/features/notices/payment-context.ts';
import { readNotices } from '../../src/features/notices/notice-list.ts';
import { loadSubtables } from '../../src/features/contracts/contract-subtables-api.ts';

const first = { id: 1, date: '2025-01-01', supplier: '甲 ', debt: '37699.23', contract_amt: '434347.16' };
const second = { ...first, id: 2, supplier: '甲', date: '2025-02-01' };
const total = '53068.55';
const select = (rows, item) => toggleContract(rows, item, total);
const pair = select(select([], second), first);
const ids = rows => rows.map(item => item.candidate.id);

test('contract date, then id, with undated contracts last and manual order preserved on addition', () => {
  const undated = { ...first, id: 3, date: '' };
  const tied = { ...first, id: 4 };
  assert.deepEqual(ids([undated, tied, second, first].reduce(select, [])), [1,4,2,3]);
  const moved = moveAllocation(pair, 0, 1);
  assert.deepEqual(ids(select(moved, undated)), [2,1,3]);
  assert.deepEqual(moveAllocation(moved, 1, -1), pair);
  assert.deepEqual(moveAllocation(pair, 0, -1), pair);
  assert.deepEqual(ids(select(pair, first)), [2]);
});

test('prefill uses earlier contract debt, then contract amount, and preserves manual edits', () => {
  assert.deepEqual(linkPayload(1328, pair, total), { notice_id: 1328, allocations: [
    { contract_id: 1, amount: '37699.23' }, { contract_id: 2, amount: '15369.32' },
  ] });
  const fallback = [{ ...first, debt: '0' }, second].reduce((rows, c) => toggleContract(rows,c,'489789.90'), []);
  assert.deepEqual(fallback.map(item => item.amount), ['434347.16','55442.74']);
  const edited = select([{candidate:first, amount:'50.5', edited:true}], second);
  assert.deepEqual(edited.map(item => item.amount), ['50.5','53018.05']);
  assert.equal(linkPayload(1, edited, total).allocations[0].amount, '50.50');
  const full = select(select([], { ...first, debt:total }), second);
  assert.deepEqual(full.map(item => item.amount), [total,'']);
  assert.equal(linkPayload(1, full, total), null);
  assert.doesNotThrow(() => select(select(full, first), first));
});

test('different or empty supplier replaces a single choice and cannot extend a split', () => {
  for (const supplier of ['乙','  ']) {
    const other = { ...second, id:3, supplier };
    assert.deepEqual(ids(select(select([], first), other)), [3]);
    assert.deepEqual(select(pair, other), pair);
    assert.equal(linkPayload(1, [pair[0], { ...pair[1], candidate:other }], total), null);
  }
  assert.equal(linkPayload(1, [pair[0], { ...pair[1], candidate:first }], total), null);
  const excluded = { ...second, id: 4, tag: '不纳入' };
  assert.deepEqual(ids(select(select([], first), excluded)), [4]);
  assert.deepEqual(select(pair, excluded), pair);
  assert.equal(linkPayload(1, [pair[0], { ...pair[1], candidate: excluded }], total), null);
});

test('invalid, under- and over-allocated drafts never produce a write', () => {
  for (const amount of ['', '0', '-1', '1.001', '1e2', '15369.31', '15369.33']) {
    const draft = [pair[0], { ...pair[1], amount }];
    assert.equal(linkPayload(1, draft, total), null);
    assert.equal(allocationsChanged(pair, draft), true);
  }
  assert.equal(allocationSummary(pair, '53068.56').remaining, 1n);
  assert.equal(allocationSummary(pair, '53068.54').remaining, -1n);
  assert.equal(allocationSummary(pair, total).total, 5306855n);
});

test('current links round-trip by priority and normalized amount, legacy single ignores split values', () => {
  const data = { rows:[first,second], current_contract_id:1, notice_amount:total };
  const single = currentAllocations(data);
  assert.equal(allocationsChanged(single, [pair[0]]), false);
  assert.deepEqual(linkPayload(1, [pair[0]], total), {notice_id:1,contract_id:1});
  assert.equal(allocationsChanged(single, []), true);
  assert.equal(allocationsChanged(single, pair), true);
  const initial = currentAllocations({...data, current_links:[
    {contract_id:1,alloc_order:2,alloc_amount:'50.00'}, {contract_id:2,alloc_order:1,alloc_amount:'53018.55'},
  ]});
  assert.deepEqual(ids(initial), [2,1]);
  assert.equal(allocationsChanged(initial, [initial[0], {...initial[1],amount:'50'}]), false);
  assert.equal(allocationsChanged(initial, moveAllocation(initial,0,1)), true);
  assert.deepEqual(linkPayload(1, initial, total).allocations.map(item => item.contract_id), [2,1]);
});

test('single selection replaces or clears, current pinning keeps API order when unlinked, and remaining fill balances splits', () => {
  const third = { ...first, id: 3, material: '水泥', contract_no: 'CGHT-003', supplier: '甲' };
  const rows = [
    { ...first, material: '钢筋', contract_no: 'CGHT-001' },
    { ...second, material: '砂浆', contract_no: 'CGHT-002' },
    third,
  ];
  assert.deepEqual(ids(selectSingleContract([], rows[0], total)), [1]);
  assert.deepEqual(ids(selectSingleContract([{ candidate: rows[0], amount: total }], rows[1], total)), [2]);
  assert.deepEqual(ids(selectSingleContract([{ candidate: rows[1], amount: total }], rows[1], total)), []);

  assert.deepEqual(pinCurrentCandidates(rows, new Set()).map(item => item.id), [1, 2, 3]);
  assert.deepEqual(pinCurrentCandidates(rows, new Set([3])).map(item => item.id), [3, 1, 2]);
  assert.equal(matchesCandidateFilter(third, 'cght-003'), true);
  assert.equal(matchesCandidateFilter(third, '水泥'), true);
  assert.equal(matchesCandidateFilter(third, '砂浆'), false);

  const partial = [{ candidate: rows[0], amount: '30000.00' }, { candidate: rows[1], amount: '' }];
  assert.equal(remainingForRow(partial, 1, total), 2306855n);
  const filled = fillRemainingAllocation(partial, 1, total);
  assert.deepEqual(filled.map(item => item.amount), ['30000.00', '23068.55']);
  assert.equal(filled[1].edited, true);
});

const date = '2026-01-01';
const warning = { message:'未满账期',payment_term:'60天',max_days:60,pay_date:date,invoice_side:'supplier',
  invoices:[{invoice_id:5,invoice_date:'2025-12-01',remind_through:null}] };
const contracts = [1,2].map(id => ({ contract_id:id,contract_no:'JC-'+id,material_name:'材料'+id,
  alloc_order:id,alloc_amount:'50.00',payment_term:'60天',payment_method:id === 1 ? '现汇' : '银行承兑',
  contract_amounts:{paid:id === 1 ? '40.00' : '0.00',settlement:id === 1 ? '49.00' : '20.00'},term_warning:warning }));
const legacy = {notice_id:2,default_pay_method:'现汇',default_pay_method_source:'fallback',
  contract_id:2,contract_no:'JC-2',payment_term:'60天',contract_payment_method:'',term_warning:warning,
  contract_amounts:contracts[1].contract_amounts};
const split = {...legacy,notice_id:1,contract_id:1,contracts,notice_paid:'40.00',method_conflict:true,
  term_warnings:contracts.map(({contract_id,contract_no,material_name}) => ({...warning,contract_id,contract_no,material_name}))};

test('partial payment crosses the first cap, then combines only the second share with another notice', () => {
  const proposed = new Map([[1,'25.00'],[2,'5.01']]);
  assert.deepEqual(settlementWarnings([split, legacy], proposed), [
    {id:1,number:'JC-1',paid:'40.00',proposed:'10.00',settlement:'49.00',excess:'1.00'},
    {id:2,number:'JC-2',paid:'0.00',proposed:'20.01',settlement:'20.00',excess:'0.01'},
  ]);
  assert.equal(settlementWarnings([{...split,notice_paid:'99.99'}], proposed)[0].proposed, '25.00');
  assert.deepEqual(settlementWarnings([{...legacy,contracts:[contracts[1]]}], proposed), []);
  // Partial payment absorbed entirely by contract 1 must not trigger a 0.00 warning for contract 2
  const noSettlementSecond = {...split, notice_paid:'0.00', contracts:[
    {...contracts[0], contract_amounts:{paid:'0.00',settlement:'50.00'}},
    {...contracts[1], contract_amounts:{paid:'0.00',settlement:null}},
  ]};
  assert.deepEqual(settlementWarnings([noSettlementSecond], new Map([[1,'30.00']])), []);
  // Tail payment after contract 1 is saturated must not emit a 0.00 warning for contract 1
  const saturatedFirst = {...split, notice_paid:'50.00', contracts:[
    {...contracts[0], contract_amounts:{paid:'50.00',settlement:null}},
    {...contracts[1], contract_amounts:{paid:'0.00',settlement:'50.00'}},
  ]};
  assert.deepEqual(settlementWarnings([saturatedFirst], new Map([[1,'20.00']])), []);
});

function mockJson(t, value) {
  const fetch = globalThis.fetch;
  t.after(() => { globalThis.fetch = fetch; });
  globalThis.fetch = async () => Response.json(value);
}

test('payment context validates nested contracts and warnings and supports legacy warnings', async t => {
  const value = {ok:true,pay_date:date,rows:[split,legacy]};
  mockJson(t, value);
  const read = () => readPaymentContext([1,2],date,['现汇']);
  const context = await read();
  assert.deepEqual(context.rows, [split,legacy]);
  assert.deepEqual(termWarnings(context.rows[0]).map(item => item.material_name), ['材料1','材料2']);
  assert.equal(termWarnings(context.rows[1])[0].contract_id, 2);
  for (const invalid of [{method_conflict:'true'}, {notice_paid:'x'}, {term_warnings:[{...split.term_warnings[0],invoices:[]}]},
    {contracts:[contracts[0],{...contracts[1],alloc_amount:null}]}, {contracts:[{...contracts[0],contract_amounts:{paid:'x'}}]}]) {
    value.rows[0] = {...split,...invalid};
    await assert.rejects(read(), /合同账期/);
  }
});

test('notice list defaults old link counts and rejects fractional counts', () => {
  const row = {notice_id:1,ownership_id:null,doc_date:'',bill_no:'N',project_display:'',project_name:'',category:'jc',
    category_label:'',bill_name:'',biz_type:'',payee:'',jc_supplier:'',input_by:'',approve_status:'',pay_status:'',
    exclude_source:'',exclude_rule_hint:'',planned_pay_method:'',pay_block_reason:'',is_excluded:false,is_revoked:false,
    is_manual:false,is_overpaid:false,has_link:true,has_any_flow:false,edited_fields:[],amount_approved:total,
    amount_paid:'0',pay_amount:'0',stat_settle:'0',stat_paid:'0'};
  assert.deepEqual(readNotices({items:[row,{...row,link_count:2,jc_link_warning:'合同分配合计与审批金额不一致'}]}).map(item => [item.link_count, item.jc_link_warning]), [[0,''],[2,'合同分配合计与审批金额不一致']]);
  assert.throws(() => readNotices({items:[{...row,link_count:1.5}]}));
});

test('contract payments preserve split flow and stat metadata, allow manual zero order and reject malformed flags', async t => {
  const payment = {id:1,date,amount:'10',source:'notice',notice_id:1,alloc_amount:'50',alloc_order:1,split_count:2};
  const flow = {...payment,is_split:true,display_kind:'flow',flow_id:3};
  const data = {id:1,supplier:'甲',trade_co:null,inv_sum:'0',trade_inv_sum:'0',settle:'0',pay_sum:'10',debt:'0',
    supplier_invoices:[],trade_invoices:[],payments:[payment,{...payment,id:2,source:'manual',notice_id:null,alloc_amount:null,alloc_order:0,split_count:0}],
    payment_display_rows:[flow,{...payment,is_split:true,display_kind:'stat',mismatch:true}]};
  mockJson(t,{data});
  assert.deepEqual((await loadSubtables(1)).payment_display_rows, data.payment_display_rows);
  for (const invalid of [{is_split:1},{alloc_amount:'x'},{alloc_order:-1},{split_count:1.5}]) {
    data.payment_display_rows[0] = {...flow,...invalid};
    await assert.rejects(loadSubtables(1), /合同付款来源/);
  }
});
