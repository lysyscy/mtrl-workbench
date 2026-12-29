import test from 'node:test';
import assert from 'node:assert/strict';
import { CellSaveQueue } from '../../src/shared/api/cell-save.ts';
import { ApiError } from '../../src/shared/api/api.ts';

test('cell_save_snapshots_and_unknown_result_lock', async () => {
  const deferred = () => { let resolve, reject; const promise = new Promise((yes,no) => {resolve=yes;reject=no}); return {promise,resolve,reject}; };
  const untilIdle = queue => new Promise(resolve => {
    if (!queue.getSnapshot().busy) return resolve();
    const release = queue.subscribe(() => {if (!queue.getSnapshot().busy) {release();resolve()}});
  });
  const draft = (value,revision) => ({value,revision,error:''});
  const options = {
    enabled:true, write:async()=>{}, read:async()=>({}),
    acknowledge:(current,sent)=>current.revision === sent.revision ? undefined : {...current,original:sent.value},
    saved:()=> '已保存', describe:sent=>'范围 '+sent.value+'：', stopOnRejection:true,
  };
  const queue = new CellSaveQueue(() => options);
  assert.equal(queue.getSnapshot().activeKey, null);
  const write = deferred(); const submitted=[];
  options.write = async value => {submitted.push(value);await write.promise};
  queue.update(() => ({a:draft('1.25',1)})); queue.save('a');
  assert.equal(queue.getSnapshot().activeKey, 'a');
  queue.update(current => ({...current,a:draft('2.50',2)}));
  write.resolve(); await untilIdle(queue);
  assert.equal(queue.getSnapshot().activeKey, null);
  assert.equal(submitted.length,1);
  assert.equal(queue.getSnapshot().drafts.a.value,'2.50');
  assert.equal(queue.getSnapshot().drafts.a.original,'1.25');

  // Keep the acknowledged value visible while the server readback is still pending.
  const pendingRead = deferred();
  options.write = async () => {}; options.read = () => pendingRead.promise;
  queue.save('a'); await Promise.resolve();
  assert.equal(queue.getSnapshot().activeKey, 'a');
  assert.equal(queue.getSnapshot().drafts.a?.value,'2.50','Do not flash the old cached value before readback');
  pendingRead.resolve({}); await untilIdle(queue);
  assert.equal(queue.getSnapshot().drafts.a,undefined);
  options.read = async () => ({});
  queue.update(() => ({a:draft('2.50',2)}));

  // A clear rejection retains the draft and does not silently retry it.
  options.write = async () => {throw new ApiError('明确拒绝',400)};
  queue.save('a'); await untilIdle(queue);
  assert.equal(queue.getSnapshot().activeKey, null);
  assert.equal(queue.getSnapshot().uncertain,false);
  assert.equal(queue.getSnapshot().drafts.a.value,'2.50');
  assert.equal(queue.getSnapshot().drafts.a.error,'明确拒绝');

  queue.save('a');
  assert.equal(queue.getSnapshot().busy, false, 'Blur must not retry a rejected draft');

  // A committed write followed by a failed read is not a failed write.
  const read = deferred(); let writes=0;
  options.write = async () => {writes++}; options.read = () => read.promise;
  queue.save('a',true);
  await Promise.resolve();
  queue.update(current => ({...current,a:draft('3.75',3)}));
  read.reject(new Error('读回失败')); await untilIdle(queue);
  assert.equal(queue.getSnapshot().activeKey, null);
  assert.equal(writes,1); assert.equal(queue.getSnapshot().uncertain,true);
  assert.match(queue.getSnapshot().error,/^范围 2\.50：/,'Failure feedback identifies the submitted snapshot, not the newer draft');
  assert.equal(queue.getSnapshot().drafts.a.value,'3.75');
  queue.save('a',true); assert.equal(writes,1);
  queue.update(() => ({})); queue.confirm();
  assert.equal(queue.getSnapshot().uncertain,true,'Discard cannot release an unknown result');
  options.read = async () => {throw new Error('仍不可读')};
  assert.equal(await queue.reread(),false); queue.confirm();
  assert.equal(queue.getSnapshot().uncertain,true);
  options.read = async () => ({});
  assert.equal(await queue.reread(),true);
  assert.equal(queue.getSnapshot().uncertain,true,'Readback still requires the existing human acknowledgement');
  queue.confirm(); assert.equal(queue.getSnapshot().uncertain,false); assert.equal(writes,1);

  // A known successful write stays visible on a failed read, then retires after explicit reconciliation.
  options.write = async () => {}; options.read = async () => {throw new Error('读回失败')};
  queue.update(() => ({c:draft('4.00',4)})); queue.save('c'); await untilIdle(queue);
  assert.equal(queue.getSnapshot().drafts.c.value,'4.00');
  options.read = async () => ({}); await queue.reread(); queue.confirm();
  assert.equal(queue.getSnapshot().drafts.c,undefined);

  // A lost write response must retain its submitted draft, not acknowledge it.
  options.write = async () => {writes++;throw new Error('连接中断')};
  queue.update(() => ({b:draft('5.00',4)})); queue.save('b'); await untilIdle(queue);
  assert.equal(queue.getSnapshot().uncertain,true);
  assert.equal(queue.getSnapshot().drafts.b.value,'5.00');
  queue.save('b',true); assert.equal(writes,2);
  queue.dispose();
  console.log('Submission snapshots, rejection, committed/read-failed and lost-reply protection passed');
});

test('readback retains the submitted operation scope through uncertain recovery', async () => {
  const reads=[]; let fail=true;
  const options={enabled:true,write:async()=>{},read:async submitted=>{reads.push(submitted?.field??'full');if(fail)throw new Error('read failed');return{};},acknowledge:()=>undefined,saved:()=>''};
  const queue=new CellSaveQueue(()=>options);
  const idle=()=>new Promise(resolve=>{if(!queue.getSnapshot().busy)return resolve();const off=queue.subscribe(()=>{if(!queue.getSnapshot().busy){off();resolve();}});});
  queue.update(()=>({a:{field:'remark',value:'x',error:''}}));queue.save('a');await idle();
  assert.equal(queue.getSnapshot().uncertain,true);
  fail=false;assert.equal(await queue.reread(),true);queue.confirm();
  assert.equal(await queue.run(async()=>{},()=>''),'saved');
  assert.deepEqual(reads,['remark','remark','full']);
  options.write=async()=>{throw new ApiError('rejected',400)};
  queue.update(()=>({b:{field:'remark',value:'invalid',error:''}}));queue.save('b');await idle();
  await queue.reread();assert.equal(reads.at(-1),'full');queue.dispose();
});

test('an older rejection does not poison a newer queued draft of the same cell', async () => {
  let reject;const pending=new Promise((_,no)=>{reject=no;});const writes=[];
  const queue=new CellSaveQueue(()=>({enabled:true,read:async()=>({}),write:async draft=>{writes.push(draft.value);if(draft.value==='bad')await pending;},acknowledge:(current,sent)=>current===sent?undefined:current,saved:()=>''}));
  queue.update(()=>({a:{value:'bad',error:''}}));queue.save('a');
  queue.update(()=>({a:{value:'12.00',error:''}}));queue.save('a');reject(new ApiError('invalid amount',400));
  for(let i=0;i<20&&(queue.getSnapshot().busy||writes.length<2);i++)await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(writes,['bad','12.00']);assert.equal(queue.getSnapshot().drafts.a,undefined);assert.equal(queue.getSnapshot().uncertain,false);queue.dispose();
});

for (const [name, error] of [['rejected', new ApiError('invalid amount', 400)], ['unknown', new TypeError('network interrupted')]]) {
  test(`save outcome ${name} exposes interrupted submissions for scoped recovery`, async () => {
    let reject;
    const pending = new Promise((_, no) => { reject = no; });
    const writes = [];
    const queue = new CellSaveQueue(() => ({
      enabled: true, stopOnRejection: true, recoverInterrupted: true,
      write: async draft => {
        writes.push(draft.value);
        if (draft.value === 'first') await pending;
      },
      read: async () => ({}), acknowledge: () => undefined, saved: () => '',
    }));
    queue.update(() => ({
      a: { value: 'first', error: '' },
      b: { value: 'second', error: '' },
      c: { value: 'still editing', error: '' },
    }));
    queue.save('a'); queue.save('b');
    reject(error);
    await new Promise(resolve => setImmediate(resolve));
    const { drafts, uncertain } = queue.getSnapshot();
    assert.equal(uncertain, name === 'unknown');
    assert.equal(drafts.a.error, uncertain ? '保存已中断，输入已保留。' : 'invalid amount');
    assert.equal(drafts.b.error, '保存已中断，输入已保留。');
    assert.equal(drafts.c.error, '');
    assert.deepEqual(writes, ['first']);
    if (uncertain) {
      queue.save('b', true);
      assert.deepEqual(writes, ['first']);
      assert.equal(await queue.reread(), true);
      queue.confirm();
    }
    queue.update(drafts => { const rest = { ...drafts }; delete rest.a; return rest; });
    queue.save('b', true);
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(writes, ['first', 'second']);
    assert.deepEqual(queue.getSnapshot().drafts, { c: { value: 'still editing', error: '' } });
    queue.dispose();
  });
}

test('no-op write returning false skips readback and cannot trigger uncertain lock', async () => {
  let reads = 0;
  const queue = new CellSaveQueue(() => ({
    enabled: true,
    write: async () => false,
    read: async () => { reads++; throw new Error('read should not run'); },
    acknowledge: (current, sent) => current.revision === sent.revision ? undefined : current,
    saved: () => '已保存',
  }));
  queue.update(() => ({ a: { value: 'same', revision: 1, error: '' } }));
  queue.save('a');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(reads, 0);
  assert.equal(queue.getSnapshot().uncertain, false);
  assert.equal(queue.getSnapshot().drafts.a, undefined);
  queue.dispose();
});

test('resume drains queued saves after canWrite flips false then true', async () => {
  let release;
  const first = new Promise(resolve => { release = resolve; });
  let canWrite = true;
  const writes = [];
  const queue = new CellSaveQueue(() => ({
    enabled: true,
    canWrite,
    write: async draft => {
      writes.push(draft.value);
      if (draft.value === 'first') await first;
    },
    read: async () => ({}),
    acknowledge: () => undefined,
    saved: () => '',
  }));
  queue.update(() => ({
    a: { value: 'first', error: '' },
    b: { value: 'second', error: '' },
  }));
  queue.save('a');
  queue.save('b');
  canWrite = false;
  release();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(writes, ['first']);
  assert.equal(queue.getSnapshot().drafts.b?.value, 'second');

  canWrite = true;
  queue.resume();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(writes, ['first', 'second']);
  assert.equal(queue.getSnapshot().drafts.b, undefined);
  queue.dispose();
});
