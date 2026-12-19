import assert from 'node:assert/strict'
import test from 'node:test'
import * as fc from 'fast-check'
import { readLinkConfirmation, readMatchPreview } from '../../src/features/notices/notice-link-matches.ts'
import { matchNoticeCodes, noticePrintRows, submitNoticeAction } from '../../src/features/notices/notices-api.ts'

test('notice detachment only retries the original action after explicit confirmation', async t => {
  const calls = []
  const message = '撤销人工抵消 1 组、通知书侧「不再补平」2 项'
  t.mock.method(globalThis, 'fetch', async (path, init) => {
    const data = JSON.parse(init.body)
    calls.push([path, data])
    return Response.json(data.confirm_mechanical_cleanup
      ? { ok: true, message: '已同步撤销' }
      : { ok: false, code: 'confirm_mechanical_cleanup', message })
  })
  for (const action of ['exclude', 'category', 'manual-save']) {
    const path = '/api/m03/actions/' + action
    const payload = action === 'manual-save' ? { row_id: '8', ownership_id: '3' } : { ids: [8], category: 'jc' }
    assert.equal(await submitNoticeAction(path, payload, async () => false), null)
    const result = await submitNoticeAction(path, payload, async text => {
      assert.equal(text, message)
      return true
    })
    assert.equal(result.value.message, '已同步撤销')
    assert.deepEqual(calls.splice(0), [[path, payload], [path, payload], [path, { ...payload, confirm_mechanical_cleanup: true }]])
  }
})

const options = { seed: 41021, numRuns: 70 }
const invalidReceipt = { code: 'invalid_response' }
const skipReason = '通知书金额、供应商或项目已变化，请重新预览'
const ids = fc.uniqueArray(fc.integer({ min: 1, max: 9999 }), { minLength: 3, maxLength: 9 })
const shuffle = values => fc.shuffledSubarray(values, { minLength: values.length, maxLength: values.length })
const code = (id, month) => `FKTZS2026${String(month).padStart(2, '0')}${String(id).padStart(4, '0')}`

const linkBatch = ids.chain(noticeIds => fc.record({
  order: shuffle(noticeIds),
  linkedIds: fc.subarray(noticeIds.slice(3)),
  numberlessIds: fc.subarray(noticeIds),
  contractBase: fc.integer({ min: 1, max: 10000 }),
}).map(({ order, linkedIds, numberlessIds, contractBase }) => {
  const [accepted, skipped, otherSkip] = noticeIds
  const selections = noticeIds.map((notice_id, index) => ({
    notice_id, contract_id: contractBase + index, expected_amount: '1.00',
    expected_jc_supplier: '供应商', expected_warehouse_key: '仓库', expected_contract_supplier: '供应商',
  }))
  const contracts = new Map(selections.map(row => [row.notice_id, row.contract_id]))
  const successes = new Set([accepted, ...linkedIds])
  const numberless = new Set(numberlessIds)
  const rows = order.map(notice_id => ({
    notice_id, code: code(notice_id, 1), contract_id: successes.has(notice_id) ? contracts.get(notice_id) : null,
    contract_no: successes.has(notice_id) && !numberless.has(notice_id) ? `HT-${contracts.get(notice_id)}` : '',
    reason: successes.has(notice_id) ? '已关联' : skipReason,
  }))
  return { selections, accepted, skipped, otherSkip, receipt: { ok: true, rows, linked: successes.size } }
}))

test('a counted link accepts a numberless manual contract and rejects a skipped reason', () => {
  const selections = [1, 2].map(id => ({
    notice_id: id, contract_id: id, expected_amount: '1.00',
    expected_jc_supplier: '供应商', expected_warehouse_key: '仓库', expected_contract_supplier: '供应商',
  }))
  const validMixed = {
    ok: true,
    linked: 1,
    rows: [
      { notice_id: 1, code: code(1, 1), contract_id: 1, contract_no: '', reason: '已关联' },
      { notice_id: 2, code: code(2, 1), contract_id: null, contract_no: '', reason: skipReason },
    ],
  }
  assert.deepEqual(readLinkConfirmation(validMixed, selections), validMixed)
  const contradictory = { notice_id: 1, code: code(1, 1), contract_id: 1, contract_no: '', reason: skipReason }
  assert.throws(() => readLinkConfirmation({ ok: true, linked: 1, rows: [contradictory] }, [selections[0]]), invalidReceipt)
})

test('A04 link receipts agree row by row with the submitted batch regardless of response order', async () => {
  await fc.assert(fc.asyncProperty(linkBatch, async ({ selections, accepted, skipped, otherSkip, receipt }) => {
    assert.deepEqual(readLinkConfirmation(receipt, selections), receipt)
    const allSkipped = { ...receipt, linked: 0, rows: receipt.rows.map(row => ({
      ...row, contract_id: null, contract_no: '', reason: skipReason,
    })) }
    assert.deepEqual(readLinkConfirmation(allSkipped, selections), allSkipped)

    const missing = receipt.rows.filter(row => row.notice_id !== skipped)
    const skipRow = receipt.rows.find(row => row.notice_id === skipped)
    const replacement = selections.find(row => row.notice_id === skipped).contract_id
    const mutations = [
      ['missing skipped row', { rows: missing }],
      ['duplicate skipped row with unchanged row count', { rows: receipt.rows.map(row =>
        row.notice_id === otherSkip ? skipRow : row) }],
      ['extra duplicate', { rows: [...receipt.rows, skipRow] }],
      ['wrong target contract', { rows: receipt.rows.map(row => row.notice_id === accepted
        ? { ...row, contract_id: replacement } : row) }],
      ...['skip reason with a contract number', 'empty reason on linked row', 'skip reason without a contract number'].map((label, index) => [label, {
        linked: receipt.linked + 1,
        rows: receipt.rows.map(row => row.notice_id === skipped ? { ...row, contract_id: replacement,
          contract_no: index === 0 ? 'HT-1' : '', reason: index === 1 ? '' : skipReason } : row),
      }]),
      ['skipped row claiming linked reason', { rows: receipt.rows.map(row => row.notice_id === skipped
        ? { ...row, reason: '已关联' } : row) }],
      ['skipped row carrying contract number', { rows: receipt.rows.map(row => row.notice_id === skipped
        ? { ...row, contract_no: 'HT-1' } : row) }],
      ['wrong linked count', { linked: receipt.linked + 1 }],
      ['contract ID on a skipped row', { rows: receipt.rows.map(row => row.notice_id === skipped
        ? { ...row, contract_id: replacement } : row) }],
    ]
    for (const [label, mutation] of mutations) {
      assert.throws(() => readLinkConfirmation({ ...receipt, ...mutation }, selections), invalidReceipt, label)
    }
  }), options)
})

test('A04 a skipped preview must still account for each requested notice exactly once', async () => {
  await fc.assert(fc.asyncProperty(linkBatch, async ({ selections, receipt }) => {
    const requested = selections.map(row => row.notice_id)
    const rows = receipt.rows.map(({ notice_id, code }) => ({
      notice_id, code, title: '', project_name: '', expected_jc_supplier: '', expected_warehouse_key: '',
      rule_code: '', reason: '无需关联', payable_codes: [], candidates: [], expected_amount: null,
      bucket: 'skipped', target: null,
    }))
    assert.deepEqual(readMatchPreview({ ok: true, rows }, requested), {
      kind: 'preview', groups: { auto_ready: [], needs_review: [], skipped: rows },
    })
    assert.throws(() => readMatchPreview({ ok: true, rows: rows.slice(1) }, requested), invalidReceipt)
    assert.throws(() => readMatchPreview({ ok: true, rows: [rows[1], ...rows.slice(1)] }, requested), invalidReceipt)
  }), options)
})

const pastedBatch = fc.uniqueArray(fc.integer({ min: 1, max: 9000 }), { minLength: 8, maxLength: 14 })
  .chain(noticeIds => fc.record({
    noticeIds: fc.constant(noticeIds),
    month: fc.integer({ min: 1, max: 12 }),
    pasted: shuffle(noticeIds.slice(0, -2)),
    repeats: fc.array(fc.constantFrom(...noticeIds.slice(0, -2)), { minLength: 1, maxLength: 8 }),
    records: shuffle(noticeIds),
    visible: fc.shuffledSubarray(noticeIds),
    quote: fc.constantFrom(['', ''], ['“', '”'], ['【', '】'], ["'", "'"]),
    separator: fc.constantFrom('，', '\n', '\t', '／', '\\', '；', '|'),
    lowerCase: fc.boolean(),
  }))

test('A21 paste selects eligible unique notices by first appearance and preserves print priority', async () => {
  await fc.assert(fc.asyncProperty(pastedBatch, async ({ noticeIds, month, pasted, repeats, records, visible, quote, separator, lowerCase }) => {
    const [excluded, withdrawn, ambiguous, missing, paid] = noticeIds
    const invalid = code(9999, 13)
    const rows = records.filter(id => id !== missing).map(id => ({
      notice_id: id, bill_no: code(id, month), pay_status: id === paid ? '已付清' : '未付清',
      is_excluded: id === excluded, is_revoked: id === withdrawn,
    }))
    rows.push({ ...rows.find(row => row.notice_id === ambiguous), notice_id: 10000 })
    rows.push({ notice_id: 10001, bill_no: invalid, is_excluded: false, is_revoked: false, pay_status: '未付清' })
    const tokens = [...repeats, ...pasted]
    const raw = [...tokens.map(id => {
      const text = code(id, month)
      return `${quote[0]}${lowerCase ? text.toLowerCase() : text}${quote[1]}`
    }), invalid].join(separator)

    const eligible = new Set(noticeIds.slice(4, -2))
    const expectedPaste = [...new Set(tokens)].filter(id => eligible.has(id))
    const matched = matchNoticeCodes(raw, rows)
    assert.equal(matched.total, tokens.length + 1)
    assert.deepEqual(matched.ids, expectedPaste)
    assert.deepEqual(matched.invalid, [invalid])
    assert.deepEqual(matched.missing, [code(missing, month)])
    assert.deepEqual(matched.paid, [code(paid, month)])
    assert.deepEqual(matched.ambiguous, [`${code(ambiguous, month)}（系统2条）`])
    assert.deepEqual(new Set(matched.blocked.map(row => row.notice_id)), new Set([excluded, withdrawn]))

    const selected = rows.filter(row => eligible.has(row.notice_id) || noticeIds.slice(-2).includes(row.notice_id))
    const selectedIds = selected.map(row => row.notice_id)
    const grid = { forEachNodeAfterFilterAndSort(visit) {
      for (const id of visible) visit({ data: rows.find(row => row.notice_id === id) })
    } }
    for (const activeGrid of [null, grid]) {
      const ordered = noticePrintRows(selected, new Set(matched.ids), activeGrid)
      const preference = [...expectedPaste, ...(activeGrid ? visible : []), ...selectedIds]
      assert.deepEqual(ordered.map(row => row.notice_id), [...new Set(preference)].filter(id => selectedIds.includes(id)))
    }
    assert.deepEqual(selected.map(row => row.notice_id), selectedIds)
  }), options)
})
