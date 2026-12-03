import assert from 'node:assert/strict'
import { setImmediate as nextTurn } from 'node:timers/promises'
import test from 'node:test'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import fc from 'fast-check'
import { ApiError, beginIdentityVerification, requestJson, setRequestIdentity, uncertainWrite } from '../../src/api.ts'
import { CellSaveQueue } from '../../src/cell-save.ts'
import { readSubtableSnapshot, writeSubtableSnapshot } from '../../src/contract-subtable-recovery.ts'
import { ContractSubtableWorkspace } from '../../src/contract-subtable-workspace.ts'
import { readSubtableOperation } from '../../src/contract-subtables-api.ts'
import { createInlineFieldQueue } from '../../src/inline-field-queue.ts'
import { noticeTodosKey, resetNoticeTodos } from '../../src/notice-todos.ts'
import { countNewRuleMatches } from '../../src/rule-add-recovery.ts'

const options = { seed: 4193031, numRuns: 32 }
const positive = fc.integer({ min: 1, max: 10000 })
const distinct = count => fc.uniqueArray(positive, { minLength: count, maxLength: count })

test('A19 late or missing receipts retain a newer draft and scope readback to the submitted edit', async () => {
  await fc.assert(fc.asyncProperty(
    distinct(3), fc.constantFrom('saved', 'rejected', 'lost', 'read-failed'),
    fc.boolean(), fc.boolean(),
    async ([old, newer, neighbor], outcome, editDuringRead, queueNewer) => {
      const write = Promise.withResolvers()
      const read = Promise.withResolvers()
      const readStarted = Promise.withResolvers()
      const writes = []
      const reads = []
      const draft = (value, scope, revision) => ({ value: String(value), scope, revision, error: '' })
      const submitted = draft(old, 'north:remark', 1)
      const latest = draft(newer, 'north:remark', 2)
      const other = draft(neighbor, 'south:remark', 1)
      const queue = new CellSaveQueue(() => ({
        enabled: true,
        recoverInterrupted: true,
        write: row => {
          writes.push([row.scope, row.value])
          return row === submitted ? write.promise : Promise.resolve()
        },
        read: row => {
          reads.push(row?.scope)
          readStarted.resolve()
          return reads.length === 1 && outcome !== 'lost' ? read.promise : Promise.resolve()
        },
        acknowledge: (current, sent) => current.revision === sent.revision ? undefined : current,
        saved: () => '已保存',
      }))
      try {
        const edit = () => {
          queue.update(current => ({ ...current, a: latest }))
          if (queueNewer) queue.save('a')
        }
        queue.update(() => ({ a: submitted, b: other }))
        queue.save('a')
        if (editDuringRead && ['saved', 'read-failed'].includes(outcome)) {
          write.resolve()
          await readStarted.promise
          edit()
        } else {
          edit()
          if (outcome === 'lost') write.reject(new TypeError('reply lost'))
          else if (outcome === 'rejected') write.reject(new ApiError('write rejected', 400))
          else write.resolve()
        }
        assert.equal(queue.getSnapshot().drafts.a.value, latest.value)
        if (outcome === 'read-failed') {
          await readStarted.promise
          read.reject(new Error('readback failed'))
        } else read.resolve()
        await nextTurn()

        const uncertain = ['lost', 'read-failed'].includes(outcome)
        const sent = [[submitted.scope, submitted.value]]
        if (queueNewer && !uncertain) sent.push([latest.scope, latest.value])
        assert.deepEqual(writes, sent)
        assert.equal(queue.getSnapshot().uncertain, uncertain)
        assert.deepEqual(queue.getSnapshot().drafts.b, other)
        assert.equal(queue.getSnapshot().drafts.a?.value, queueNewer && !uncertain ? undefined : latest.value)

        if (uncertain) {
          queue.confirm()
          queue.save('a', true)
          queue.save('b', true)
          assert.equal(queue.getSnapshot().uncertain, true)
          assert.equal(await queue.reread(), true)
          queue.confirm()
          await nextTurn()
          assert.deepEqual(reads, Array(outcome === 'lost' ? 1 : 2).fill(submitted.scope))
          assert.deepEqual(writes, sent)
          assert.equal(queue.getSnapshot().uncertain, false)
          assert.equal(queue.getSnapshot().drafts.a.value, latest.value)
          assert.deepEqual(queue.getSnapshot().drafts.b, other)
        }
      } finally {
        queue.dispose()
      }
    },
  ), options)
})

test('A19 inline saves replace only the waiting edit for that cell and settle each caller', async () => {
  await fc.assert(fc.asyncProperty(distinct(4), fc.boolean(), async ([first, previous, latest, other], success) => {
    const queue = createInlineFieldQueue()
    const reply = Promise.withResolvers()
    const writes = []
    const start = async () => {
      for (let task = queue.take(); task; task = queue.take()) {
        const saved = await task.run()
        task.settle(saved)
        if (!saved) {
          queue.reject()
          break
        }
      }
      queue.release()
    }
    const submit = (key, value, receipt = true) => queue.push(key, async () => {
      writes.push(value)
      return receipt
    }, start)
    const initial = submit('north:arch_no', first, reply.promise)
    const superseded = submit('north:arch_no', previous)
    const independent = submit('south:arch_no', other)
    const replacement = submit('north:arch_no', latest)
    assert.deepEqual(writes, [first])
    reply.resolve(success)
    assert.deepEqual(await Promise.all([initial, superseded, independent, replacement]), [success, false, success, success])
    assert.deepEqual(writes, success ? [first, latest, other] : [first])
  }), options)
})

test('A19 rule readback counts new matches and ignores existing IDs and single-field mismatches', () => {
  const rows = fc.array(fc.constantFrom('old', 'match', 'kind', 'values', 'meaning'), { maxLength: 14 })
  fc.assert(fc.property(positive, positive, rows, (firstId, suffix, outcomes) => {
    const draft = { kind: '供应商', values: `简称${suffix}|全称${suffix}`, meaning: `公司${suffix}` }
    const matching = { kind: ' 供应商 ', values: `简称${suffix}，全称${suffix}｜简称${suffix}`, meaning: ` 公司${suffix} ` }
    const variants = { old: matching, match: matching, kind: { ...matching, kind: '项目' },
      values: { ...matching, values: '别名' }, meaning: { ...matching, meaning: '别的公司' } }
    const oldIds = new Set()
    const reread = ['old', ...outcomes].map((result, index) => {
      const id = firstId + index
      if (result === 'old') oldIds.add(id)
      return { ...variants[result], id }
    })
    const expected = outcomes.filter(result => result === 'match').length
    assert.equal(countNewRuleMatches(draft, oldIds, reread), expected)
    assert.equal(countNewRuleMatches(draft, oldIds, [...reread].reverse()), expected)
  }), options)
})

test('A19 contract subtable recovery checks only the original request and isolates account, contract, and draft', async t => {
  const oldStorage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  t.after(() => {
    if (oldStorage) Object.defineProperty(globalThis, 'sessionStorage', oldStorage)
    else Reflect.deleteProperty(globalThis, 'sessionStorage')
  })
  await fc.assert(fc.asyncProperty(distinct(4), distinct(2), fc.constantFrom('supplier', 'trade', 'payment'),
    fc.boolean(), fc.boolean(), async ([account, contract, newAccount, newContract], [amount, newer], kind, completed, changed) => {
      const storage = new Map()
      Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
        getItem: key => storage.get(key) ?? null,
        setItem: (key, value) => storage.set(key, value),
        removeItem: key => storage.delete(key),
      } })
      const date = '2026-10-08'
      const operation = { requestId: `request-${account}-${contract}`, kind, action: 'add', date, amount: String(amount), rowId: null, at: 1 }
      const draft = { amount: String(changed ? newer : amount), date, initialDate: date }
      const snapshot = { version: 1, accountId: account, contractId: contract,
        operations: { [kind]: operation }, drafts: { [kind]: draft } }
      assert.equal(writeSubtableSnapshot(snapshot), true)
      const pending = Promise.withResolvers()
      const requests = []
      const refreshes = []
      t.mock.method(globalThis, 'fetch', async (path, init) => {
        requests.push([path, init.method ?? 'GET'])
        return Response.json(await pending.promise)
      })
      const adapter = {
        allowed: () => true, lookup: readSubtableOperation, announce: () => {},
        refresh: async id => { refreshes.push(id) },
        write: async () => assert.fail('Recovery must not resend the operation'),
      }
      const owner = new ContractSubtableWorkspace(account, adapter)
      const other = new ContractSubtableWorkspace(newAccount, adapter)
      try {
        const restoring = owner.activate(contract, '')
        await other.activate(contract, '')
        await owner.activate(newContract, '')
        assert.equal(other.view(contract).dirty, false)
        assert.equal(owner.view(newContract).dirty, false)
        assert.equal(owner.view(contract).uncertain, true)
        pending.resolve(completed
          ? { ok: true, status: 'completed', result: { id: 700 } }
          : { ok: true, status: 'not_found' })
        await restoring
        assert.deepEqual(requests, [[`/api/m11/subtable-operation?request_id=${operation.requestId}`, 'GET']])
        assert.deepEqual(refreshes, completed ? [contract] : [])
        const view = owner.view(contract)
        assert.equal(view.drafts[kind].amount, completed && !changed ? '' : draft.amount)
        assert.deepEqual(view.focus, completed ? { kind, id: 700 } : null)
        assert.deepEqual(view.retry, completed ? [] : [kind])
        assert.deepEqual(readSubtableSnapshot(account, contract)?.operations[kind], completed ? undefined : operation)
        assert.equal(readSubtableSnapshot(newAccount, contract), null)
        assert.equal(readSubtableSnapshot(account, newContract), null)
      } finally {
        owner.dispose()
        other.dispose()
        t.mock.restoreAll()
      }
    }), options)
})

test('A30 successive writes keep stale home counts out of the cache in every response order', async () => {
  const completionOrder = fc.shuffledSubarray([0, 1, 2], { minLength: 3, maxLength: 3 })
  await fc.assert(fc.asyncProperty(distinct(4), completionOrder, async ([old, intermediate, newest, reopened], order) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const unrelatedKey = [...noticeTodosKey, 'different-scope']
    const reads = []
    const query = { queryKey: noticeTodosKey, queryFn: ({ signal }) => {
      const response = Promise.withResolvers()
      reads.push({ response, signal })
      return response.promise
    } }
    const home = new QueryObserver(client, query)
    const unsubscribe = home.subscribe(() => {})
    try {
      client.setQueryData(unrelatedKey, { jc: old })
      const first = resetNoticeTodos(client)
      const second = resetNoticeTodos(client)
      assert.equal(reads.length, 3)
      assert.deepEqual(reads.map(read => read.signal.aborted), [true, true, false])
      const counts = [old, intermediate, newest]
      for (const index of order) {
        reads[index].response.resolve({ jc: counts[index] })
        await nextTurn()
        assert.ok([undefined, newest].includes(client.getQueryData(noticeTodosKey)?.jc))
      }
      await Promise.all([first, second])
      assert.deepEqual(client.getQueryData(noticeTodosKey), { jc: newest })

      home.setOptions({ ...query, enabled: false })
      await resetNoticeTodos(client)
      assert.equal(reads.length, 3)
      assert.equal(client.getQueryData(noticeTodosKey), undefined)
      home.setOptions(query)
      assert.equal(reads.length, 4)
      reads[3].response.resolve({ jc: reopened })
      await home.refetch()
      assert.deepEqual(client.getQueryData(noticeTodosKey), { jc: reopened })
      assert.deepEqual(client.getQueryData(unrelatedKey), { jc: old })
    } finally {
      unsubscribe()
      client.clear()
    }
  }), options)
})

test('A31 only live write intents cross the latest successful identity verification', async t => {
  const scenario = fc.constantFrom('same', 'switched', 'cancelled', 'failed')
  await fc.assert(fc.asyncProperty(distinct(2), scenario, fc.boolean(), async ([a, b], outcome, oldFinishesFirst) => {
    let account = String(a)
    setRequestIdentity(account)
    const sent = []
    t.mock.method(globalThis, 'fetch', async (path, init) => {
      sent.push([account, path, init.method ?? 'GET'])
      return Response.json({})
    })
    const controller = new AbortController()
    const old = beginIdentityVerification()
    const failed = error => error.code === 'identity_unverified' && !uncertainWrite(error)
    const expected = outcome === 'same' ? null : outcome === 'failed' ? failed : { name: 'AbortError' }
    const write = requestJson('/write', { method: 'POST', signal: controller.signal })
    const settled = expected ? assert.rejects(write, expected) : write
    const latest = beginIdentityVerification()
    try {
      await requestJson('/api/m15/users')
      assert.deepEqual(sent, [[String(a), '/api/m15/users', 'GET']])
      if (oldFinishesFirst) {
        old()
        await nextTurn()
        assert.equal(sent.length, 1)
      }
      if (outcome === 'switched') {
        account = String(b)
        setRequestIdentity(account)
      }
      if (outcome === 'cancelled') controller.abort()
      latest(outcome === 'failed' ? 'verification failed' : '')
      if (!oldFinishesFirst) old()
      await settled
      if (outcome === 'failed') await assert.rejects(requestJson('/still-blocked', { method: 'POST' }), failed)
      assert.deepEqual(sent.slice(1), outcome === 'same' ? [[String(a), '/write', 'POST']] : [])

      const verify = beginIdentityVerification()
      const current = requestJson('/current', { method: 'POST' })
      await nextTurn()
      assert.equal(sent.length, outcome === 'same' ? 2 : 1)
      verify()
      await current
      assert.deepEqual(sent.at(-1), [account, '/current', 'POST'])
    } finally {
      controller.abort()
      old()
      latest()
      beginIdentityVerification()()
      setRequestIdentity('')
      t.mock.restoreAll()
    }
  }), options)
})
