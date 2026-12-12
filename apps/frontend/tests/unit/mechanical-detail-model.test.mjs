import assert from 'node:assert/strict'
import test from 'node:test'
import { activeDetailProject, detailProject, detailQueue } from '../../src/features/mechanical/mechanical-detail-model.ts'

const complete = { id: 'complete', device: '挖机', amount: '100', tax: '普票', plate: '豫A12345' }
const missing = { id: 'missing', device: '吊车', amount: '50', tax: '', plate: '豫B12345' }
const options = ['zero', '2026-07', []]

function group(warehouse, rows, draft) {
  return { warehouse, name: warehouse, saved: { rows, totals: { gross: rows.length ? '100.00' : null, net: rows.length ? '100.00' : null } }, draft }
}

test('detail queue pins drafts and missing fields before complete reports and empty projects', () => {
  const projects = [
    group('已齐', [complete]),
    group('无明细', []),
    group('缺税率', [missing]),
    group('未保存', [complete], { rows: [complete], error: '' }),
    group('保存失败', [complete], { rows: [complete], error: '保存失败' }),
    group('冲突', [complete], { rows: [missing], error: '冲突待核对', conflicted: true }),
  ].map(item => detailProject(item, ...options, false))
  assert.deepEqual(projects.map(item => item.bucket), ['本月有明细', '本月无明细', '待处理', '待处理', '待处理', '待处理'])
  assert.equal(activeDetailProject(projects, '', false).warehouse, '缺税率')
  assert.deepEqual(detailQueue(projects, '缺税', true).map(item => item.warehouse), ['缺税率'])
  assert.equal(activeDetailProject(projects, '已齐', true).warehouse, '缺税率')
  assert.equal(activeDetailProject(projects, '已齐', true, '已齐').warehouse, '已齐')
})

test('conflict review shows both complete project snapshots and filters by displayed rows', () => {
  const project = group('工地', [complete], { rows: [complete, missing], error: '冲突', conflicted: true })
  const saved = detailProject(project, ...options, false)
  const kept = detailProject(project, ...options, true)
  assert.deepEqual(saved.rows, [complete])
  assert.equal(saved.gross, '100.00')
  assert.equal(saved.net, '100.00')
  assert.deepEqual(kept.rows, [complete, missing])
  assert.deepEqual([...kept.problemIds], ['missing'])
  assert.equal(kept.gross, '150.00')
  assert.equal(kept.net, null)
})
