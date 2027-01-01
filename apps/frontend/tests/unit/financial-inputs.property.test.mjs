import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import test from 'node:test'
import * as fc from 'fast-check'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { ApiError } from '../../src/shared/api/api.ts'
import { nextArchiveNumbers } from '../../src/features/contracts/contracts-api.ts'
import { loadFlows, readDebt, readPaymentStats } from '../../src/features/flow/flow-api.ts'
import { effectiveValues, readInventory, sumRows } from '../../src/features/inventory/inventory-api.ts'
import { editable, saveLedgerCell } from '../../src/features/flow/ledger-api.ts'
import { editDetailRow } from '../../src/features/mechanical/mechanical-api.ts'
import { changeOilInvoice, readOilInvoice } from '../../src/features/oilcard/oilcard-invoice-api.ts'
import { projectPickerProjects } from '../../src/shared/api/project-picker-order.ts'

// constraint: Node renders the dialog content without Ant Design's browser controls or modal portal.
const reactUrl = JSON.stringify(import.meta.resolve('react'))
const hook = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith('.css')) return { url: 'data:text/javascript,export default {}', shortCircuit: true }
    if (specifier.startsWith('antd/es/')) {
      const control = 'const Control = () => null; Control.TextArea = Control; export default Control;'
      return { url: 'data:text/javascript,' + encodeURIComponent(control), shortCircuit: true }
    }
    if (specifier === './business-modal' || specifier === '@/shared/ui/business-modal') {
      const modal = `import { createContext } from ${reactUrl};
        export const BusinessModalTitle = createContext(null);
        export const BusinessModal = ({ children }) => children;`
      return { url: 'data:text/javascript,' + encodeURIComponent(modal), shortCircuit: true }
    }
    return nextResolve(specifier, context)
  },
})
const { validatePaymentAmount } = await import('../../src/features/notices/notice-payment.tsx')
const { OilInvoiceDialog } = await import('../../src/features/oilcard/oilcard-invoice-dialogs.tsx')
hook.deregister()

const options = { seed: 4011820, numRuns: 64 }
const limit = 999_999_999_999_999_999n
const safe = BigInt(Number.MAX_SAFE_INTEGER)
const cents = fc.oneof(fc.bigInt({ min: -limit, max: limit }), fc.constantFrom(0n, 1n, -1n, safe, safe + 1n))
const grouped = new Intl.NumberFormat('en-US')
const currency = value => '￥ ' + grouped.format(value / 100n) + '.' + money(value).split('.')[1]
const shuffle = values => fc.shuffledSubarray(values, { minLength: values.length, maxLength: values.length })

function fixedPoint(value, places) {
  const digits = (value < 0n ? -value : value).toString().padStart(places + 1, '0')
  return `${value < 0n ? '-' : ''}${digits.slice(0, -places)}.${digits.slice(-places)}`
}

const money = value => fixedPoint(value, 2)

test('A01 payment accepts positive amounts through the exact cent cap and rejects fractions of a cent', async () => {
  const remaining = fc.oneof(fc.bigInt({ min: 0n, max: limit }), fc.constantFrom(0n, 1n, safe - 1n, safe, safe + 1n, limit))
  await fc.assert(fc.asyncProperty(remaining, cents, async (due, arbitrary) => {
    for (const proposed of [arbitrary, -1n, 0n, 1n, due - 1n, due, due + 1n]) {
      const raw = proposed < 0n ? money(proposed) : currency(proposed)
      const result = validatePaymentAmount(raw, money(due))
      assert.equal(result.amount, proposed > 0n && proposed <= due ? money(proposed) : null, raw)
    }
    const belowCap = money(due / 2n)
    for (const fraction of ['0', '1', '5', '9']) {
      assert.equal(validatePaymentAmount(belowCap + fraction, money(due)).amount, null)
    }
    if (due >= 100n) {
      assert.equal(validatePaymentAmount('1', money(due)).amount, '1.00')
      assert.equal(validatePaymentAmount('0.1', money(due)).amount, '0.10')
    }
  }), { ...options, examples: [[0n, 1n], [1n, 0n], [safe - 1n, 1n], [safe, 0n], [safe + 1n, 0n], [limit, 1n]] })
})

test('A01 changing mechanical rate or measure rounds the product once, half away from zero', async () => {
  const rates = fc.bigInt({ min: -10_000_000_000_000_000n, max: 10_000_000_000_000_000n })
  const measures = fc.bigInt({ min: 0n, max: 1_000_000n })
  const examples = [4n, 5n, 6n, -4n, -5n, -6n, 15n].map(rate => [rate, 1000n])
  examples.push([1005n, 500n], [1005n, 1005n])
  await fc.assert(fc.asyncProperty(rates, measures, async (rate, measure) => {
    const product = rate * measure
    const remainder = product % 10000n
    const carry = remainder >= 5000n ? 1n : remainder <= -5000n ? -1n : 0n
    const expected = money(product / 10000n + carry)
    for (const [category, field, unused] of [['zero', 'qty', 'used'], ['monthly', 'used', 'qty']]) {
      const row = { id: 'rental', rate: fixedPoint(rate, 3), [field]: fixedPoint(measure, 3),
        [unused]: '17.321', amount: '987.65', net: '678.90', tax: '普票' }
      for (const changed of ['rate', field]) {
        const result = editDetailRow({ ...row, [changed]: '999' }, changed, row[changed], category)
        assert.equal(result.amount, expected)
        assert.equal(result.net, undefined)
        assert.equal(result[unused], row[unused])
      }
    }
  }), { ...options, examples })
})

const oilInvoice = (total, amounts, order) => ({
  id: 1, invoice_no: '20261031000000000001', invoice_date: '2026-10-31', card_no: null,
  amount: money(total), status: 'registered', kind: total < 0n ? 'credit' : 'normal',
  related_invoice_id: total < 0n ? 2 : null, deleted: false, void_date: null, reason: '',
  remark: '', change_note: '', version: '00000000-0000-4000-8000-000000000001',
  manual_request_id: null, manual_date_text: null, manual_cutoff_ym: null, originals: [],
  allocations: order.map(index => ({ id: index + 1, account_id: index + 10, project_id: 1, card_id: null, amount: money(amounts[index]) })),
})

const splits = fc.array(fc.bigInt({ min: 2n, max: limit / 5n }), { minLength: 2, maxLength: 5 })
  .chain(amounts => fc.tuple(fc.constant(amounts), shuffle(amounts.map((_, index) => index))))

test('A18 split remainder is exact in the dialog regardless of allocation order', async () => {
  await fc.assert(fc.asyncProperty(splits, fc.constantFrom(-1n, 0n, 1n), fc.constantFrom(-1n, 1n),
    async ([unsigned, order], gap, sign) => {
      const parts = unsigned.map(amount => amount * sign)
      const total = parts.reduce((sum, part) => sum + part, 0n) + gap * sign
      const expected = gap === 0n ? '分配一致' : gap > 0n ? '待分配 0.01' : '超分 0.01'
      for (const indices of [order, [...order].reverse()]) {
        const row = oilInvoice(total, parts, indices)
        const markup = renderToStaticMarkup(createElement(OilInvoiceDialog, {
          row, mode: 'edit', source: null, projects: [], archives: { accounts: [] },
          disabled: false, busy: false, error: '', close: () => {}, submit: () => {},
        }))
        assert.match(markup, /role="status"/)
        assert.ok(markup.includes(`>${expected}</span>`), expected)
        if (gap === 0n) assert.equal(readOilInvoice(row).amount, money(total))
        else assert.throws(() => readOilInvoice(row), ApiError)
      }
    }), { ...options, numRuns: 24 })
})

test('A18 same total on a different account does not confirm the submitted allocation', async t => {
  let saved
  t.mock.method(globalThis, 'fetch', async () => Response.json({ ok: true, item: saved }))
  await fc.assert(fc.asyncProperty(splits, async ([parts, order]) => {
    const total = parts.reduce((sum, part) => sum + part, 0n)
    const before = oilInvoice(total, parts, parts.map((_, index) => index))
    const fields = { allocations: before.allocations.map(({ project_id, account_id, amount }) => ({ project_id, account_id, amount })) }
    const change = () => changeOilInvoice(before, 'allocations', fields, new AbortController().signal)
    saved = oilInvoice(total, parts, order)
    assert.deepEqual((await change()).allocations, saved.allocations)
    const [changed, ...remaining] = saved.allocations
    saved = { ...saved, allocations: [{ ...changed, account_id: 999 }, ...remaining] }
    assert.equal(readOilInvoice(saved).amount, money(total))
    await assert.rejects(change(), { code: 'invalid_response' })
  }), options)
})

test('A20 required statistics, debt, and flow fields survive intact or fail the read', async t => {
  let payload
  t.mock.method(globalThis, 'fetch', async () => Response.json(payload))
  await fc.assert(fc.asyncProperty(cents, fc.boolean(), fc.boolean(), async (value, revoked, orphan) => {
    const amount = money(value)
    const flow = {
      id: 17, notice_id: orphan ? null : 3, project_id: orphan ? null : 8,
      flow_no: 'F001', doc_no: 'D001', doc_date: '2026-10-01', bill_name: '付款通知书',
      project_key: 'P', project_display: '项目', payee: '供应商', category_label: '辅材',
      amount_approved: orphan ? null : '100.00', pay_date: '2026-10-07', amount,
      pay_method: '现汇', remark: '', created_by: '录入人', status: revoked ? 'revoked' : 'effective',
      status_label: revoked ? '已撤销' : '生效', revoke_reason: revoked ? '重复录入' : '',
    }
    const load = row => { payload = { rows: [row] }; return loadFlows() }
    assert.deepEqual(await load(flow), [flow])
    for (const key of ['amount', 'amount_approved', 'notice_id', 'project_id', 'status']) {
      const { [key]: omitted, ...incomplete } = flow
      await assert.rejects(load(incomplete), ApiError, key)
      await assert.rejects(load({ ...flow, [key]: [] }), ApiError, key)
    }

    const bar = { key: 'P', label: '项目', amount }
    const selected = { bucket: '2026-10', projects: [bar], total: amount, count: 1 }
    const stats = { granularity: 'month', buckets: ['2026-10'], right: [amount], counts: [1], selected }
    assert.deepEqual(readPaymentStats(stats), stats)
    for (const bad of [
      { ...stats, selected: { bucket: selected.bucket, projects: [bar], count: 1 } },
      { ...stats, selected: { ...selected, projects: [{ key: 'P', label: '项目' }] } },
      { ...stats, selected: { ...selected, total: 0 } },
      { ...stats, right: [] },
      { ...stats, right: ['0.001'] },
    ]) assert.throws(() => readPaymentStats(bad), ApiError)

    const debt = { project_id: 1, project: '项目', jc: amount, material: amount, mech: amount }
    const read = row => readDebt({ by_project_category: [row] })
    assert.deepEqual(read(debt), [debt])
    for (const key of ['jc', 'material', 'mech']) {
      const { [key]: omitted, ...incomplete } = debt
      assert.throws(() => read(incomplete), ApiError, key)
      assert.throws(() => read({ ...debt, [key]: 0 }), ApiError, key)
    }
  }), { ...options, numRuns: 32 })
})

test('A20 inventory requires original facts and keeps absent adjustments distinct from zero', async () => {
  await fc.assert(fc.asyncProperty(cents, fc.boolean(), async (value, asNumber) => {
    const amount = money(value)
    const originals = { qty: '1', price_excl: amount, price_incl: amount, amount, tax_total: amount, material_property: '辅材' }
    const row = { ...originals, id: 1, ym: '2026-10', direction: '入库', project_full_name: '项目',
      adjusted: false, edit_token: 'version', doc_no: 'I001', seq: '1', material: '配件', spec: '', unit: '件',
      adj_amount: null, biz_type: '采购', vendor: '供应商', doc_date: '2026-10-01', warehouse: '仓库',
      wbs_name: '', cbs_name: '', original_values: originals }
    const read = (source, adjustments = []) => readInventory({
      rows: [source], adjustments, projects: ['项目'], material_properties: ['辅材'],
    })
    const blank = read(row)
    assert.equal(blank.rows[0].adj_amount, '')
    assert.equal(sumRows(blank.rows, 'adj_amount'), '')
    assert.deepEqual(effectiveValues(blank.rows[0]), originals)
    for (const key of Object.keys(originals)) {
      const { [key]: omitted, ...incomplete } = originals
      assert.throws(() => read({ ...row, original_values: incomplete }), ApiError, key)
      assert.throws(() => read({ ...row, original_values: { ...originals, [key]: null } }), ApiError, key)
    }
    for (const key of ['amount', 'edit_token', 'original_values']) {
      const { [key]: omitted, ...incomplete } = row
      assert.throws(() => read(incomplete), ApiError, key)
    }
    const zero = asNumber ? 0 : '0.00'
    const adjustment = { id: 10, row_id: row.id, before_amount: amount, amount: zero,
      remark: '调整为零', operator: '录入人', changed_at: '2026-10-02', values: { amount: zero }, before_values: null }
    const adjusted = read({ ...row, adjusted: true, adj_amount: zero }, [adjustment])
    assert.equal(adjusted.rows[0].adj_amount, String(zero))
    assert.equal(sumRows(adjusted.rows, 'adj_amount'), '0.00')
    assert.equal(adjusted.adjustments[0].before_values, null)
    assert.equal(effectiveValues(adjusted.rows[0], adjusted.adjustments[0]).amount, String(zero))
  }), options)
})

test('A25 archive numbers increment the largest valid number within each project', async () => {
  const number = fc.bigInt({ min: 0n, max: limit })
  const numeric = fc.tuple(number, fc.integer({ min: 0, max: 4 })).map(([value, zeros]) => ({
    arch_no: ` ${'0'.repeat(zeros)}${value} `, value,
  }))
  const invalid = fc.constantFrom('', ' ', '-4', '3.1', '+22', '1e12', '２３', '2026/9', '档10')
    .map(arch_no => ({ arch_no, value: 0n }))
  const rows = fc.array(fc.tuple(fc.constantFrom('north', 'south'), fc.oneof(numeric, invalid)), { maxLength: 16 })
    .chain(entries => fc.tuple(fc.constant(entries), shuffle(entries)))
  await fc.assert(fc.asyncProperty(rows, async ([entries, permuted]) => {
    const source = [['no-number', { arch_no: '还未编号', value: 0n }], ...entries]
    const lookup = items => nextArchiveNumbers(items.map(([project_key, { arch_no }]) => ({ project_key, arch_no })))
    const suggestions = lookup(source)
    assert.deepEqual(lookup([...permuted, source[0]]), suggestions)
    assert.equal(suggestions.get('no-number'), '1')
    for (const project of ['north', 'south']) {
      const values = entries.filter(([key]) => key === project).map(([, item]) => item.value)
      const maximum = values.reduce((max, value) => value > max ? value : max, 0n)
      assert.equal(suggestions.get(project) ?? '1', String(maximum + 1n))
    }
    const withOtherProject = lookup([...source, ['unrelated', { arch_no: String(limit + 1n) }]])
    assert.equal(withOtherProject.get('unrelated'), String(limit + 2n))
    withOtherProject.delete('unrelated')
    assert.deepEqual(withOtherProject, suggestions)
  }), options)
})

test('A29 project candidates keep caller order for multi-select and stable ties for single-select', async () => {
  const project = fc.record({
    status: fc.constantFrom('active', 'archived'),
    project_type: fc.constantFrom('normal', 'shell', 'small'),
    ord: fc.integer({ min: 0, max: 4 }),
    disp: fc.constantFrom('同名项目', '另一个项目'),
  })
  await fc.assert(fc.asyncProperty(fc.array(project, { maxLength: 20 }), async rows => {
    const projects = rows.map((row, index) => ({ ...row, id: index + 1 }))
    const ids = entries => entries.map(row => row.id)
    const configuredOrder = [0, 1, 2, 3, 4]
    const singleOrder = ['active', 'archived'].flatMap(status => configuredOrder.flatMap(ord =>
      projects.filter(row => row.status === status && row.ord === ord)))
    const multiOrder = projects.filter(row => ['normal', 'small'].includes(row.project_type))
    assert.deepEqual(ids(projectPickerProjects(projects, false)), ids(singleOrder))
    assert.deepEqual(ids(projectPickerProjects(projects, true)), ids(multiOrder))
    assert.deepEqual(ids(projects), rows.map((_, index) => index + 1))
  }), options)
})

test('A32 field permissions cover every ledger row kind, category, editability, and token combination', () => {
  const writable = {
    manual: { material: ['month', 'other_expense', 'payment', 'remark'], mechanical: ['month', 'payment', 'remark'] },
    month: { material: ['other_expense', 'payment', 'remark'], mechanical: ['other_expense', 'payment', 'remark'] },
    undated: { material: ['other_expense', 'payment', 'remark'], mechanical: ['payment', 'remark'] },
  }
  for (const [row_kind, fieldsByCategory] of Object.entries(writable)) {
    for (const [category, fields] of Object.entries(fieldsByCategory)) {
      for (const isEditable of [false, true]) {
        for (const token of ['', 'row-token']) {
          const allowed = token === '' ? [] : isEditable ? fields : ['remark']
          for (const field of ['month', 'other_expense', 'payment', 'remark']) {
            const row = { row_kind, category, editable: isEditable, token }
            assert.equal(editable(row, field), allowed.includes(field), JSON.stringify({ ...row, field }))
          }
        }
      }
    }
  }
})

test('A32 read-only remarks submit the row scope and remark without sending financial fields', async t => {
  const sent = []
  t.mock.method(globalThis, 'fetch', async (path, init) => {
    sent.push([path, init.method, new Headers(init.headers).get('Content-Type'), JSON.parse(init.body)])
    return Response.json({ ok: true })
  })
  const row = { row_kind: 'month', category: 'mechanical', editable: false, token: 'row-token', month: '2026-10',
    remark: '原备注', other_expense: '19.14', payment: '4.32' }
  await saveLedgerCell(9, row, 'remark', ' 新备注 ', new AbortController().signal)
  assert.deepEqual(sent, [['/api/m05/ledger/remark', 'POST', 'application/json', {
    project_id: 9, category: 'mechanical', ym: '2026-10', remark: '新备注', token: 'row-token',
  }]])
})

test('editable historical cells send JSON and require a positive integer receipt id', async t => {
  const row = { row_kind: 'month', category: 'material', editable: true, token: 'v1', month: '2025-11',
    record_id: 7, remark: '备注', other_expense: '19.14', payment: '4.32' }
  let id = 7
  t.mock.method(globalThis, 'fetch', async (path, init) => {
    assert.equal(path, '/api/m05/history/save')
    assert.equal(init.method, 'POST')
    assert.equal(new Headers(init.headers).get('Content-Type'), 'application/json')
    assert.deepEqual(JSON.parse(init.body), {
      id: 7, project_id: 9, category: 'material', entry_kind: 'month', cutoff_ym: '2025-11',
      settle_amount: '19.14', paid_amount: '5.00', remark: '备注', token: 'v1',
    })
    return Response.json({ ok: true, id })
  })
  const save = () => saveLedgerCell(9, row, 'payment', '5.00', new AbortController().signal)
  await save()
  for (id of [undefined, 0, -1, 1.5, '7']) await assert.rejects(save(), /保存结果未确认/)
})
