import test from 'node:test';
import assert from 'node:assert/strict';
import { confirmNoticeAmount, noticeAmountMatches, saveNoticeAmount } from '../../src/features/notices/notices-api.ts';
import { cents, money, uncertainWrite } from '../../src/shared/api/api.ts';
import { settlementWarnings } from '../../src/features/notices/payment-context.ts';

test('settlement advisories aggregate selected notices by contract and compare exact cents', () => {
  const rows = [1, 2, 3].map(notice_id => ({ notice_id, contract_id: 9, contract_no: 'JC-1',
    contract_amounts: { settlement: '100.00', paid: '40.00' } }));
  rows.push({ ...rows[0], notice_id: 4, contract_id: 10 });
  const proposed = new Map([[1, '30.00'], [2, '30.00'], [4, '30.00']]);
  assert.deepEqual(settlementWarnings(rows, proposed), []);
  proposed.set(2, '30.01');
  assert.deepEqual(settlementWarnings(rows, proposed), [{ id: 9, number: 'JC-1', settlement: '100.00',
    paid: '40.00', proposed: '60.01', excess: '0.01' }]);
  proposed.delete(1);
  assert.deepEqual(settlementWarnings(rows, proposed), []);
});

test('linked contracts with null, blank, or zero settlement always show the proposed amount and paid total', () => {
  for (const settlement of [null, '', '0.00']) {
    const rows = [{ notice_id: 1, contract_id: 9, contract_no: 'JC-1', contract_amounts: { settlement, paid: '0.00' } },
      { notice_id: 2 }];
    assert.deepEqual(settlementWarnings(rows, new Map([[1, '15.25'], [2, '20.00']])), [{ id: 9, number: 'JC-1',
      settlement: null, paid: '0.00', proposed: '15.25', excess: null }]);
  }
});

test('cent values and money labels keep signed decimal precision and reject malformed amounts', () => {
  for (const [raw, amount, label] of [
    ['-000.0', 0n, '0.00'], ['-000.01', -1n, '-0.01'], ['0001200', 120000n, '1,200.00'],
    ['-12345678901234567890.7', -1234567890123456789070n, '-12,345,678,901,234,567,890.70'],
  ]) {
    assert.equal(cents(raw), amount);
    assert.equal(money(raw), label);
  }
  for (const raw of ['1,200', '1.234', '1e3', '1.']) {
    assert.throws(() => cents(raw), /金额读取不完整/);
    assert.throws(() => money(raw), /金额读取不完整/);
  }
});

test('amount reconciliation follows accepted separators and HALF_UP without another write',()=>{
  for(const [input,actual] of [['1,234.50','1234.50'],[' 1，234.50 ','1234.50'],['12.345','12.35'],['-0.00','0.00'],['1.2e2','120.00']])assert.equal(noticeAmountMatches(input,actual),true);
  assert.equal(noticeAmountMatches('12.345','12.34'),false);
  assert.equal(noticeAmountMatches('','0.00'),false);
  assert.equal(noticeAmountMatches('NaN','0.00'),false);
});

test('notice cell receipts must identify the operation and its actual result',()=>{
  confirmNoticeAmount({ok:true,changed:false,notice_id:7,field:'stat_settle',message:'unchanged'},7,'stat_settle');
  const changed={ok:true,changed:true,notice_id:7,field:'stat_settle',before:'0.00',after:'12.35',label:'统计结算金额',message:'saved'};
  confirmNoticeAmount(changed,7,'stat_settle');
  confirmNoticeAmount({...changed,field:'amount_approved'},7,'amount_approved');
  for(const result of [{ok:true},{...changed,notice_id:8},{...changed,after:null},{...changed,field:'stat_paid'}]){
    assert.throws(()=>confirmNoticeAmount(result,7,'stat_settle'),failure=>uncertainWrite(failure));
  }
  for(const result of [{ok:true,row_id:'7',message:'saved'},{...changed,field:'amount_approved',notice_id:8},{ok:true,changed:false,message:'unchanged'}]) {
    assert.throws(()=>confirmNoticeAmount(result,7,'amount_approved'),failure=>uncertainWrite(failure));
  }
});

test('all notice cells submit only the amount intent and reject uncertain receipts',async t=>{
  const originalFetch=globalThis.fetch;
  t.after(()=>{globalThis.fetch=originalFetch;});
  let calls=0, invalid=false;
  globalThis.fetch=async(path,init)=>{
    calls++;
    assert.equal(path,'/api/m03/actions/amount');
    assert.equal(init.method,'POST');
    const payload=JSON.parse(init.body);
    assert.deepEqual(Object.keys(payload).sort(),['field','notice_id','value']);
    assert.equal(payload.notice_id,7);assert.equal(payload.value,'12.35');
    return Response.json(invalid?{ok:true}:{ok:true,changed:true,notice_id:7,field:payload.field,before:'20.00',after:'12.35',label:'金额',message:'saved'});
  };
  for(const field of ['amount_approved','stat_settle','stat_paid'])await saveNoticeAmount(7,field,'12.35');
  invalid=true;
  await assert.rejects(saveNoticeAmount(7,'amount_approved','12.35'),failure=>uncertainWrite(failure));
  assert.equal(calls,4,'An uncertain receipt must never trigger an automatic retry');
});
