import test from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import {detailProblems,readDetail,companySummaryRows,historyInitialization,internalAmount,readInternalSave,readI8Preview,readMechanicalReport,readReconciliationState,readWorkbench,readWorkbenchPage,readWorkResult,reconcileDetailDraft} from '../../src/features/mechanical/mechanical-api.ts';
import { normalizeAmountInput, parseSignedAmount, previewUnexplained, validAmount } from '../../src/features/mechanical/mechanical-api.ts';
import { countPendingByMode, gapClass, monthDraftKey, monthOffsetSelection, noticeAction, noticeSelection, partitionPreviewUnmapped, projectQueue, signedMoney, unmappedCycleGroups } from '../../src/features/mechanical/mechanical-work-model.ts';
import { filterNoticeComparison } from '../../src/features/mechanical/mechanical-months.tsx';
import { ProjectDesk, ProjectQueue } from '../../src/features/mechanical/mechanical-project-desk.tsx';

test('new difference items reduce the gap by the signed amount while an inquiry leaves it unchanged', () => {
  assert.deepEqual(previewUnexplained('100.30', 'timing', '0.10'), {
    kind: 'valid', before: '100.30', after: '100.20', signReversed: false,
  });
  assert.deepEqual(previewUnexplained('-100.30', 'permanent', '-40.13'), {
    kind: 'valid', before: '-100.30', after: '-60.17', signReversed: false,
  });
  assert.deepEqual(previewUnexplained('100.30', 'clue', ''), { kind: 'clue', unchanged: '100.30' });
  assert.deepEqual(previewUnexplained('100.30', 'timing', '1.001'), { kind: 'invalid' });
  assert.deepEqual(previewUnexplained('100.30', 'timing', '0.00'), { kind: 'invalid' });
});

test('amount entry accepts grouped pasted numbers without accepting misplaced commas or precision', () => {
  for (const [input, normalized] of [[' 18,800.00 ', '18800.00'], ['-1,234.5', '-1234.5'], ['1,000', '1000'], [' +100.5 ', '100.5']]) {
    assert.equal(normalizeAmountInput(input), normalized);
    assert.equal(parseSignedAmount(input), normalized);
    assert.equal(validAmount(input), true);
  }
  for (const input of ['1,2', '1000,50', '1,,000', '12.3,4', '1.001', 'NaN', '1 000']) {
    assert.equal(normalizeAmountInput(input), null);
    assert.equal(validAmount(input), false);
    assert.equal(internalAmount(input), null);
    assert.deepEqual(previewUnexplained('20000.50', 'timing', input), { kind:'invalid' });
  }
  assert.equal(validAmount('0.00'), false);
  assert.equal(parseSignedAmount('-0.00'), null);
  assert.equal(internalAmount(' 0.00 '), '0.00');
  assert.equal(internalAmount(' 18,800.00 '), '18800.00');
  assert.equal(internalAmount('-1,234.5'), null);
  assert.equal(previewUnexplained('20000.50', 'timing', '18,800.00').after, '1200.50');
  assert.equal(previewUnexplained('20000.50', 'permanent', ' 100.5 ').after, '19900.00');
});

test('a warning appears when a deduction makes the gap larger, including a wrong-sign amount', () => {
  assert.deepEqual(previewUnexplained('100.00', 'timing', '-25'), {
    kind: 'valid', before: '100.00', after: '125.00', signReversed: true,
  });
  assert.deepEqual(previewUnexplained('100.00', 'permanent', '125'), {
    kind: 'valid', before: '100.00', after: '-25.00', signReversed: false,
  });
});

test('editing replaces only the outstanding portion and converting a deduction restores it to the gap', () => {
  const timing = { kind: 'timing', original_amount: '70.00', remaining_amount: '50.00' };
  const permanent = { kind: 'permanent', original_amount: '70.00', remaining_amount: '70.00' };
  assert.deepEqual(previewUnexplained('10.00', 'timing', '60', timing), {
    kind: 'valid', before: '10.00', after: '20.00', signReversed: false,
  });
  assert.deepEqual(previewUnexplained('10.00', 'permanent', '50', permanent), {
    kind: 'valid', before: '10.00', after: '30.00', signReversed: false,
  });
  assert.deepEqual(previewUnexplained('10.00', 'clue', '', permanent), { kind: 'clue', unchanged: '80.00' });
});

test('a missing cumulative gap stays unknown after either kind of entry', () => {
  assert.deepEqual(previewUnexplained(null, 'timing', '10'), {
    kind: 'valid', before: null, after: null, signReversed: false,
  });
  assert.deepEqual(previewUnexplained(null, 'clue', ''), { kind: 'clue', unchanged: null });
});

const submittedDetail = {
  warehouse: '甲', ym: '2026-10', category: 'zero', revision: 4, version: 1, error: '保存已中断',
  rows: [{ id: 'row-1', amount: '001.234500', rate: '', qty: '2e0', memo: '原输入', metadata: { file: '原报', line: 7 } }],
};
const persistedDetail = {
  warehouse: '甲', ym: '2026-10', category: 'zero', revision: 5,
  rows: [{ metadata: { line: 7, file: '原报' }, memo: '原输入', qty: '2', rate: null, amount: '1.2345', id: 'row-1', plateRequired: true, net: '1.10' }],
  issues: [], totals: { gross: '1.23', net: '1.10' },
};

test('detail problem filtering keeps malformed equipment names and plates visible', () => {
  const row = { id: 'row-1', amount: '1', tax: '普票', device: '挖机', plate: '甲123' };
  function problems(fields, category = 'zero', ym = '2026-06') {
    const [input] = readDetail({ ...persistedDetail, rows: [{ ...row, ...fields }] }).rows;
    return detailProblems(input, category, ym, ['炮锤']);
  }
  assert.deepEqual(problems({ device: {}, plate: {} }), ['设备名称', '车牌']);
  assert.deepEqual(problems({ device: ['炮锤'], plate: null }), ['设备名称', '车牌']);
  assert.deepEqual(problems({ plate: ['甲123'] }), ['车牌']);
  assert.deepEqual(problems({ device: '挖机炮锤', plate: null }), []);
  assert.deepEqual(problems({ plate: null }, 'monthly', '2026-05'), []);
  assert.deepEqual(problems({ plate: ' 无牌 ' }), ['车牌']);
  assert.deepEqual(problems({ plate: 123 }), []);
});

test('detail readback retires committed input despite decimal normalization and computed fields', () => {
  assert.equal(reconcileDetailDraft(submittedDetail, submittedDetail, persistedDetail), undefined);
  const later = { ...submittedDetail, version: 2, rows: [{ ...submittedDetail.rows[0], memo: '后续输入' }] };
  const recovered = reconcileDetailDraft(later, submittedDetail, persistedDetail);
  assert.strictEqual(recovered.rows, later.rows);
  assert.equal(recovered.version, 2);
  assert.equal(recovered.revision, 5);
  assert.equal(recovered.conflicted, false);
  assert.match(recovered.error, /可重试保存/);
});

test('detail readback at the submitted revision preserves the retryable draft', () => {
  const saved = { ...persistedDetail, revision: 4, rows: [{ id: 'row-1', amount: '9.00' }] };
  assert.strictEqual(reconcileDetailDraft(submittedDetail, submittedDetail, saved), submittedDetail);
  const first = { ...submittedDetail, revision: 0 };
  assert.strictEqual(reconcileDetailDraft(first, first, undefined), first);
});

test('changed detail revision with different persisted rows requires reconciliation', () => {
  const saved = { ...persistedDetail, rows: [{ ...persistedDetail.rows[0], amount: '1.2346' }] };
  const recovered = reconcileDetailDraft(submittedDetail, submittedDetail, saved);
  assert.equal(recovered.conflicted, true);
  assert.equal(recovered.revision, submittedDetail.revision);
  assert.strictEqual(recovered.rows, submittedDetail.rows);
  assert.match(recovered.error, /请核对已保存明细/);
});

const cell=(value,column=1,colspan=1)=>({value,column,colspan,rowspan:1});
function report(){return {ok:true,ym:'2026-10',projects:[{warehouse:'甲'}],sheets:[
  {name:'工程公司汇总表',rows:[[],[],[],[],[],[cell('甲项目')],[cell('合计',1,2)]],project_rows:[{warehouse:'甲',row:6}]},
  ...['零租设备月报表','包月外租设备月报'].map(name=>({name,rows:[[cell('甲项目')]],project_rows:[{warehouse:'甲',row:1}]})),
]};}

test('complete template notes stay separate from company project and total rows',()=>{
  const data=report();assert.equal(readMechanicalReport(data,'2026-10',['甲']).sheets[0].rows.length,7);
  data.sheets[0].rows.push([cell('原表说明',1,15)]);
  const result=readMechanicalReport(data,'2026-10',['甲']);
  assert.equal(result.sheets[0].rows.length,8);
  assert.equal(result.sheets[0].rows[6][0].value,'合计');
  assert.equal(result.sheets[0].rows[7][0].value,'原表说明');
});

test('only the three current sheets can be exported',()=>{
  const old=report();
  old.sheets.push({...old.sheets[2],name:'年度汇总'});
  assert.throws(()=>readMechanicalReport(old,'2026-10',['甲']));
});

const cycleMap={revision:0,verified:{},bills:{},cycle_keys:{}};
const reconciliation={ok:true,as_of_month:'2026-11',settings:{revision:0,shown_projects:[],plate_keywords:[]},
  projects:[],shown:[],warehouses:[],relations:[],reconciling_items:[],billDifferences:[],
  history_bases:[],monthly:{},i8_diffs:{},cycle_map:cycleMap};
test('reconciliation distinguishes empty data from missing financial evidence',()=>{
  assert.equal(readReconciliationState(reconciliation),reconciliation);
  for(const missing of Object.keys(reconciliation)){
    const corrupt={...reconciliation};delete corrupt[missing];
    assert.throws(()=>readReconciliationState(corrupt));
  }
  assert.throws(()=>readReconciliationState({...reconciliation,monthly:{甲:{months:[]}}}));
  assert.throws(()=>readReconciliationState({...reconciliation,shown:['甲']}));
});

test('reconciliation reads document labels and dates while retaining older receipts', () => {
  const diff = { id:'t', warehouse:'甲', document_id:'t', fact:'t:3:4', settlement:'3.00', approval:'4.00',
    difference:'1.00', ignored:false, revision:0 };
  const current = { ...reconciliation, billDifferences:[{...diff,title:'吊车班组审批',month:'2026-09'}] };
  assert.equal(readReconciliationState(current), current);
  assert.doesNotThrow(() => readReconciliationState({...reconciliation, billDifferences:[diff]}));
  assert.throws(() => readReconciliationState({...current, billDifferences:[{...diff, month:'2026-13'}]}));
  assert.throws(() => readReconciliationState({...current, billDifferences:[{...diff, title:12}]}));
});

test('notice queue reads cumulative supervision signals without monthly difference rows', () => {
  const warehouse = '甲';
  const ordinary = {
    warehouse, revision: 0, i8_revision: 0, left: '100.00', right: '0.00', pending: '-100.00',
    raw: '-100.00', unexplained: '-100.00', recorded_total: null, i8_usage: null, i6: null,
    ignored: '0.00', open_timing_total: '0.00', permanent_total: '0.00', fetched_at: null,
    i8_checked_at: null, i8_source_status: null, recorded_months: [], missing_reasons: [], needs_clearing_review: false,
  };
  const notice = {
    ...ordinary, relation: 'notice', clue_count: 0, notice_tier: 3, due_cutoff: '2026-09', due_report_total: '0.00',
    grace_report_total: '100.00', overdue_amount: '0.00', over_invoiced: false,
  };
  const bills = { usage: [], project: [], team: [] };
  const breakdown = {
    months: [], month_offsets: [], outside_months: { report: '0.00', internal: '0.00' }, i6_history: { cutoff_month: '2025-11', opening_remainder: null, report_total: null, i6: null, diff: null, months: [] },
    unmapped_bills: { ...bills, usage_total: null, settlement_plus_approval_total: null, undetailed_totals: {} },
    notice: {
      unmatched_reports: [{ item_key: 'month:2026-10', month: '2026-10', kind: 'month_total',
        label: '整月外租报表', supplier: null, amount: '100.00', remaining_amount: '100.00',
        is_grace_period: true, status_tag: '宽限内', details: [] }],
      unmatched_notices: [], matched_groups: [], stale_manual_matches: [], excluded_notices: [],
    },
  };
  const project = { warehouse, name: '甲项目', phid: null, has_data: true, tier: 1, tier_label: 'unexplained' };
  const snapshot = (relation) => readReconciliationState({
    ...reconciliation, shown: [warehouse], settings: { ...reconciliation.settings, shown_projects: [warehouse] },
    warehouses: [warehouse], projects: [project], monthly: { [warehouse]: breakdown },
    relations: [{ ...ordinary, relation: 'report' }, { ...ordinary, relation: 'internal' }, relation],
  });
  const waiting = snapshot(notice);
  const waitingQueue = projectQueue(waiting, 'notice');
  assert.equal(waitingQueue.entries[0].tier, 3);
  assert.equal(waitingQueue.entries[0].signals.text, '宽限内 -100.00');
  assert.equal(waitingQueue.groups[0].label, '宽限等待');
  assert.equal(waitingQueue.amountLabel, '待跟进差额');
  assert.deepEqual(waitingQueue.pending, { actionable: 1, unexplained: 0 });
  assert.deepEqual(countPendingByMode(waiting, 'notice'), { actionable: 1, unexplained: 0 });
  const overdue = snapshot({ ...notice, notice_tier: 1, overdue_amount: '100.00' });
  assert.equal(projectQueue(overdue, 'notice').entries[0].signals.text, '超期未出通知 100.00');
  assert.equal(noticeAction(notice, breakdown.notice).title, '宽限等待');
  assert.equal(noticeAction({ ...notice, notice_tier: 1, overdue_amount: '100.00' }, breakdown.notice).title, '需催通知书');
  const excess = { ...notice, raw: '25.00', pending: '25.00', unexplained: '25.00', notice_tier: 2, over_invoiced: true };
  assert.equal(projectQueue(snapshot(excess), 'notice').entries[0].signals.text, '多做 +25.00');
  assert.deepEqual(noticeAction(excess, breakdown.notice), {
    title: '核差', tone: 'pending', text: '多做 +25.00 元，请核对下方明细。',
  });
  assert.throws(() => readReconciliationState({ ...waiting, shown: [], settings: reconciliation.settings }));
  const report = breakdown.notice.unmatched_reports[0];
  const settlement = { id: 1, doc_no: '机械-1', doc_date: '2026-11-05', title: '外租', payee: '供应商',
    stat_settle: '100.00', approve_status: '已批' };
  const group = { group_id: '1', match_type: 'manual', evidence_label: '人工确认已对平', can_undo: true, partial: false,
    amount: '100.00', report_items: [report], notices: [settlement], note: '已核对' };
  const settled = readReconciliationState({ ...snapshot({ ...notice, notice_tier: 4, unexplained: '0.00' }), monthly: {
    [warehouse]: { ...breakdown, notice: { ...breakdown.notice, matched_groups: [group], unmatched_reports: [] } },
  } });
  const settledQueue = projectQueue(settled, 'notice');
  assert.equal(settledQueue.entries[0].tier, 4);
  assert.equal(settledQueue.entries[0].signals.text, '已对平');
  assert.throws(() => readReconciliationState({ ...waiting, monthly: { [warehouse]: {
    ...breakdown, notice: { ...breakdown.notice, matched_groups: [{ ...group, can_undo: false }] },
  } } }));
  const withMatches = comparison => readReconciliationState({ ...waiting, monthly: {
    [warehouse]: { ...breakdown, notice: { ...breakdown.notice, ...comparison } },
  } });
  const automatic = { ...group, can_undo: false, note: null };
  const partial = { ...automatic, match_type: 'auto_partial', evidence_label: '标题月份部分冲抵', partial: true };
  const suggestion = { suggestion_id: 'typo:supplier:2026-10:安徽茗泽:2', reason: '同月金额相等，供应商名称疑似笔误',
    month: report.month, amount: '25.00', report_keys: ['supplier:2026-10:安徽茗泽'], notice_ids: [2],
    report_supplier: '安徽茗泽', notice_payee: '安徽泽茗' };
  assert.throws(() => withMatches({ matched_groups: [{ ...partial, partial: false }] }));
  assert.throws(() => withMatches({ suggested_matches: [{ ...suggestion, notice_ids: ['2'] }] }));
  for (const match_type of ['same_month_total', 'title_month_total', 'next_month_total', 'multi_month_total', 'supplier_detail']) {
    const exact = { ...automatic, match_type, evidence_label: '同月整月相等' };
    assert.throws(() => withMatches({ matched_groups: [{ ...exact, partial: true }] }));
    assert.doesNotThrow(() => withMatches({ matched_groups: [{ ...exact, partial: undefined }] }));
  }
  const suggested = withMatches({
    suggested_matches: [suggestion],
    unmatched_reports: [{ ...report, item_key: suggestion.report_keys[0], kind: 'supplier_detail',
      supplier: suggestion.report_supplier, label: suggestion.report_supplier, amount: '25.00', remaining_amount: '25.00' }],
    unmatched_notices: [{ ...settlement, id: 2, title: '10月', payee: suggestion.notice_payee,
      stat_settle: '25.00', remaining_amount: '25.00' }],
    matched_groups: [partial,
      { ...automatic, group_id: '3', match_type: 'next_month_total', evidence_label: '次月开票整月相等' },
      { ...automatic, group_id: '4', match_type: 'multi_month_total', evidence_label: '多月合并相等' }],
  });
  const comparison = suggested.monthly[warehouse].notice;
  for (const query of [suggestion.month, '25.00', '茗泽', '泽茗', '笔误', '']) {
    assert.deepEqual(filterNoticeComparison(comparison, query).suggestions, [suggestion]);
  }
  assert.deepEqual(filterNoticeComparison(comparison, '无关').suggestions, []);
  const htmlWithSuggestions = renderToStaticMarkup(createElement(ProjectDesk, {
    data: suggested, project, mode: 'notice', disabled: false, write: () => {}, initialize: () => {},
    confirmDraftChange: change => change(), onDraftDirty: () => {}, drafts: new Map(), updateDraft: () => {},
  }));
  assert.match(htmlWithSuggestions, /recon-notice-suggestions.*安徽茗泽.*安徽泽茗.*同月金额相等，供应商名称疑似笔误.*确认对平/);
  assert.equal(htmlWithSuggestions.match(/recon-notice-entry-suggested/g)?.length, 2);
  assert.equal(htmlWithSuggestions.match(/>疑似笔误</g)?.length, 2);
  assert.match(htmlWithSuggestions, /标题月份部分冲抵.*抵消 .*次月开票整月相等.*多月合并相等/);
  assert.doesNotMatch(htmlWithSuggestions, /撤销抵消|撤销对平/);
  assert.throws(() => snapshot({ ...notice, notice_tier: undefined }));
  assert.equal(noticeAction({ ...notice, notice_tier: 4, unexplained: '0.00' },
    { ...breakdown.notice, unmatched_reports: [] }).title, '明细已处理完毕');
  for (const mode of ['report', 'internal', 'notice']) {
    const html = renderToStaticMarkup(createElement(ProjectDesk, {
      data: waiting, project, mode, disabled: false, write: () => {}, initialize: () => {},
      confirmDraftChange: change => change(), onDraftDirty: () => {}, drafts: new Map(), updateDraft: () => {},
    }));
    const header = html.match(/<header[^>]*>[\s\S]*?<\/header>/)?.[0];
    assert.ok(header);
    assert.doesNotMatch(header, /一键不再补平|记一条待核实/);
    const heading = mode === 'notice' ? '不再补平与待核实事项' : '已挂差异与待查';
    assert.match(html, new RegExp(`<h3>${heading}</h3><button[^>]*aria-expanded="false"[^>]*>.*?记一条待核实`));
  }
  const noticeHtml = renderToStaticMarkup(createElement(ProjectDesk, {
    data: { ...waiting, monthly: { [warehouse]: { ...breakdown, notice: { ...breakdown.notice,
      unmatched_reports: [{ ...report, remaining_amount: '75.00' }],
      unmatched_notices: [{ ...settlement, remaining_amount: '25.00' }],
    } } } },
    project, mode: 'notice', disabled: false, write: () => {}, initialize: () => {},
    confirmDraftChange: change => change(), onDraftDirty: () => {}, drafts: new Map(), updateDraft: () => {},
  }));
  assert.equal(noticeHtml.match(/>不再补平<\/span>/g)?.length, 2);
  assert.equal(noticeHtml.match(/原额 /g)?.length, 2);
  assert.match(noticeHtml, /剩余 .*?>75\.00<\/span>/);
  assert.match(noticeHtml, /剩余 .*?>25\.00<\/span>/);
});

test('projectQueue ranks, groups, counts and selects active project through the production interface', () => {
  const projects = ['甲', '乙', '丙', '丁', '戊', '己'].map(warehouse => ({
    warehouse, name: `${warehouse}项目`, has_data: warehouse !== '己', tier: 1,
  }));
  const relations = projects.flatMap(({ warehouse }) => [
    ...['report', 'internal'].map(relation => ({
      warehouse, relation, unexplained: '0.00', raw: '0.00', needs_clearing_review: false,
      i8_source_status: 'available', missing_reasons: [],
    })),
    {
      warehouse, relation: 'notice', unexplained: '0.00', raw: '0.00', needs_clearing_review: false,
      i8_source_status: null, missing_reasons: [], clue_count: 0,
      notice_tier: warehouse === '丙' ? 1 : warehouse === '乙' ? 2 : warehouse === '丁' ? 3 : 4,
      overdue_amount: warehouse === '丙' ? '50.00' : '0.00', over_invoiced: false,
    },
  ]);
  const relation = (warehouse, mode) => relations.find(r => r.warehouse === warehouse && r.relation === mode);
  Object.assign(relation('甲', 'report'), { unexplained: '-0.32' });
  Object.assign(relation('乙', 'report'), { unexplained: null, raw: null });
  Object.assign(relation('丙', 'internal'), { unexplained: '-1.00' });
  Object.assign(relation('己', 'report'), { unexplained: null, raw: null });
  const data = {
    projects, relations, monthly: {},
    billDifferences: [{ warehouse: '戊', ignored: false }, { warehouse: '己', ignored: true }],
    reconciling_items: [
      { warehouse: '丁', relation: 'report', kind: 'timing', status: 'open', overdue: false },
      { warehouse: '丁', relation: 'internal', kind: 'timing', status: 'open', overdue: true },
      { warehouse: '戊', relation: 'report', kind: 'clue', status: 'completed', overdue: false },
      { warehouse: '乙', relation: 'internal', kind: 'clue', status: 'open', overdue: false },
    ],
  };

  const reportQueue = projectQueue(data, 'report');
  assert.deepEqual(reportQueue.entries.map(e => [e.project.warehouse, e.tier]), [
    ['甲', 1], ['乙', 2], ['丁', 3], ['丙', 4], ['戊', 4], ['己', 4],
  ]);
  assert.deepEqual(reportQueue.groups.map(g => [g.tier, g.label, g.entries.map(e => e.project.warehouse)]), [
    [1, '有未解释差额', ['甲']],
    [2, '超期或待核实', ['乙']],
    [3, '历史待补平', ['丁']],
    [4, '已对平及其他', ['丙', '戊', '己']],
  ]);
  assert.deepEqual(reportQueue.pending, { actionable: 2, unexplained: 1 });
  assert.deepEqual(countPendingByMode(data, 'report'), { actionable: 2, unexplained: 1 });

  const internalQueue = projectQueue(data, 'internal');
  assert.deepEqual(internalQueue.entries.map(e => [e.project.warehouse, e.tier]), [
    ['丙', 1], ['乙', 2], ['丁', 2], ['戊', 2], ['甲', 4], ['己', 4],
  ]);
  assert.deepEqual(internalQueue.groups.map(g => [g.tier, g.entries.map(e => e.project.warehouse)]), [
    [1, ['丙']],
    [2, ['乙', '丁', '戊']],
    [4, ['甲', '己']],
  ]);
  assert.deepEqual(internalQueue.pending, { actionable: 4, unexplained: 1 });
  assert.deepEqual(countPendingByMode(data, 'internal'), { actionable: 4, unexplained: 1 });

  const noticeQueue = projectQueue(data, 'notice');
  assert.deepEqual(noticeQueue.entries.map(e => [e.project.warehouse, e.tier]), [
    ['丙', 1], ['乙', 2], ['丁', 3], ['甲', 4], ['戊', 4], ['己', 4],
  ]);
  assert.deepEqual(noticeQueue.groups.map(g => [g.tier, g.label, g.entries.map(e => e.project.warehouse)]), [
    [1, '催通知书', ['丙']],
    [2, '核差 / 待核实', ['乙']],
    [3, '宽限等待', ['丁']],
    [4, '已对平', ['甲', '戊', '己']],
  ]);
  assert.deepEqual(noticeQueue.pending, { actionable: 3, unexplained: 1 });
  assert.deepEqual(countPendingByMode(data, 'notice'), { actionable: 3, unexplained: 1 });

  const shown = ['丁', '乙', '甲'].map(warehouse => projects.find(p => p.warehouse === warehouse));
  const subset = { ...data, projects: shown };
  assert.deepEqual(projectQueue(subset, 'report').entries.map(e => e.project.warehouse), ['甲', '乙', '丁']);
  assert.deepEqual(projectQueue(subset, 'internal').entries.map(e => e.project.warehouse), ['丁', '乙', '甲']);
  const refreshed = {
    ...subset,
    relations: relations.map(r => r.warehouse === '丁' && r.relation === 'report' ? { ...r, unexplained: '5.00' } : r),
  };
  const refreshedQueue = projectQueue(refreshed, 'report');
  assert.deepEqual(refreshedQueue.entries.map(e => e.project.warehouse), ['丁', '甲', '乙']);
  assert.deepEqual(refreshedQueue.pending, { actionable: 3, unexplained: 2 });

  // Search filters visible/groups without altering full pending counts or active selection.
  const filtered = projectQueue(data, 'report', { query: '戊', current: '乙' });
  assert.deepEqual(filtered.visible.map(e => e.project.warehouse), ['戊']);
  assert.deepEqual(filtered.groups.map(g => [g.tier, g.entries.map(e => e.project.warehouse)]), [[4, ['戊']]]);
  assert.equal(filtered.active?.warehouse, '乙');
  assert.deepEqual(filtered.pending, { actionable: 2, unexplained: 1 });

  // Disappeared active project falls back to highest-urgency project; empty list degrades cleanly.
  assert.equal(projectQueue(data, 'report', { current: '已移除' }).active?.warehouse, '甲');
  assert.equal(projectQueue(data, 'internal', { current: '已移除' }).active?.warehouse, '丙');
  const empty = projectQueue({ ...data, projects: [] }, 'report', { current: '甲' });
  assert.deepEqual(empty.entries, []);
  assert.deepEqual(empty.visible, []);
  assert.deepEqual(empty.groups, []);
  assert.equal(empty.active, undefined);
  assert.deepEqual(empty.missingI8, []);
  assert.deepEqual(empty.pending, { actionable: 0, unexplained: 0 });
});

test('projectQueue resolves multi-anomaly tier precedence, missing-i8 order and renders queue groups', () => {
  const projects = [
    { warehouse: '甲', name: '甲项目', has_data: true, tier: 1 },
    { warehouse: '乙', name: '乙项目', has_data: true, tier: 1 },
  ];
  const data = {
    projects,
    relations: [
      {
        warehouse: '甲', relation: 'report', unexplained: '0.00', raw: '0.00',
        needs_clearing_review: true, i8_source_status: 'missing', missing_reasons: ['累计起点待补'],
      },
      { warehouse: '甲', relation: 'internal', unexplained: '0.00', raw: '0.00', needs_clearing_review: false, i8_source_status: 'missing', missing_reasons: [] },
      { warehouse: '甲', relation: 'notice', unexplained: '0.00', raw: '0.00', needs_clearing_review: false, i8_source_status: null, missing_reasons: [], clue_count: 0, notice_tier: 4, overdue_amount: '0.00', over_invoiced: false },
      {
        warehouse: '乙', relation: 'report', unexplained: '0.00', raw: '0.00',
        needs_clearing_review: false, i8_source_status: 'missing', missing_reasons: [],
      },
      { warehouse: '乙', relation: 'internal', unexplained: '0.00', raw: '0.00', needs_clearing_review: false, i8_source_status: 'available', missing_reasons: [] },
      { warehouse: '乙', relation: 'notice', unexplained: '0.00', raw: '0.00', needs_clearing_review: false, i8_source_status: null, missing_reasons: [], clue_count: 0, notice_tier: 4, overdue_amount: '0.00', over_invoiced: false },
    ],
    reconciling_items: [
      { warehouse: '甲', relation: 'report', kind: 'timing', status: 'open', overdue: true },
      { warehouse: '甲', relation: 'report', kind: 'clue', status: 'open', overdue: false },
    ],
    billDifferences: [],
    monthly: {
      甲: { month_offsets: [{ relation: 'report', stale: true }], months: [], notice: { excluded_notices: [] } },
      乙: { month_offsets: [], months: [], notice: { excluded_notices: [] } },
    },
  };
  const queue = projectQueue(data, 'report');
  assert.deepEqual(queue.entries.map(e => [e.project.warehouse, e.tier]), [['甲', 1], ['乙', 2]]);
  assert.equal(queue.entries[0].signals.full, '跨月抵消待复核，历史待补平需复核，待补平已超期，最近 i8 全量抓取未返回，累计起点待补，1 条待核实');
  assert.equal(queue.entries[0].signals.text, '跨月抵消待复核，历史待补平需复核 等 6 项');
  assert.deepEqual(queue.missingI8.map(p => p.warehouse), ['甲', '乙']);
  assert.deepEqual(projectQueue(data, 'notice').missingI8, []);

  const html = renderToStaticMarkup(createElement(ProjectQueue, {
    queue, current: '甲', choose: () => {}, disabled: false, query: '', onQuery: () => {},
  }));
  assert.match(html, /有未解释差额.*甲项目.*超期或待核实.*乙项目/);
});

test('queue signals deduplicate before shortening and keep the complete description', () => {
  const warehouse = '甲';
  const data = {
    projects: [{ warehouse, name: '甲项目', has_data: true, tier: 1 }],
    relations: [
      { warehouse, relation: 'report', unexplained: '0.00', raw: '0.00', needs_clearing_review: false, i8_source_status: 'no-records', missing_reasons: ['本次i8来源无记录', '累计起点待补'] },
      { warehouse, relation: 'internal', unexplained: '0.00', raw: '0.00', needs_clearing_review: false, missing_reasons: [] },
    ],
    reconciling_items: [], billDifferences: [],
    monthly: { 甲: { month_offsets: [], months: [{ report_remaining: '0.01' }] } },
  };
  assert.deepEqual(projectQueue(data, 'report').entries[0].signals, {
    text: '本次i8来源无记录，累计起点待补 等 3 项', full: '本次i8来源无记录，累计起点待补，1 个月有差',
  });
});

test('reconciliation receipts identify the exact revision, amount, clearing and mapped month',()=>{
  const item={ok:true,id:'i',kind:'timing',relation:'report',warehouse:'甲',revision:1,origin_month:'2026-09',
    expected_month:'2026-10',note:'核实',aging_months:2,overdue:true,original_amount:'-100.00',remaining_amount:'-100.00',status:'open',clearings:[]};
  const permanent = {...item,kind:'permanent',status:'permanent'};
  const save={revision:0,warehouse:'甲',relation:'report',kind:'permanent',origin_month:'2026-09',original_amount:'-100',note:'核实'};
  readWorkResult(permanent,'reconciling-item-save',save);
  assert.throws(()=>readWorkResult(permanent,'reconciling-item-save',{...save,original_amount:'100'}));
  const c={id:'c',amount:'-60.00',mode:'prospective',target_month:'2026-11',note:'补记',operator:'甲',created_at:'2026-11-02',undone_at:null,undone_by:null};
  const partial={...item,revision:2,remaining_amount:'-40.00',clearings:[c]};
  assert.throws(()=>readWorkResult(partial,'reconciling-item-unclear',{id:'i',revision:1,clearing_id:'c'}));
  readWorkResult({...item,revision:3,clearings:[{...c,undone_at:'2026-11-03',undone_by:'甲'}]},'reconciling-item-unclear',{id:'i',revision:2,clearing_id:'c'});
  readWorkResult({ok:true,id:'i',deleted:true,revision:4},'reconciling-item-delete',{id:'i',revision:3});
  const patch={revision:0,bills:{'甲:usage:1':'2026-09'}};
  readWorkResult({...cycleMap,ok:true,...patch,revision:1},'i8-period-map',patch);
  assert.throws(()=>readWorkResult({...cycleMap,ok:true,revision:1},'i8-period-map',patch));
});

test('missing total, misplaced project and unexplained extra financial row remain rejected',()=>{
  for(const corrupt of [data=>data.sheets[0].rows.pop(),data=>data.sheets[0].project_rows[0].row=5,data=>data.sheets[0].rows.push([cell('20.00',5)])]){
    const data=report();corrupt(data);assert.throws(()=>readMechanicalReport(data,'2026-10',['甲']));
  }
});

test('internal rent accepts explicit zero and preserves the nonnegative two-decimal boundary',()=>{
  assert.equal(internalAmount('0'),'0.00');
  assert.equal(internalAmount(' 125.5 '),'125.50');
  for(const value of ['', '-1', '12.345', 'NaN'])assert.equal(internalAmount(value),null);
});

test('internal rent acknowledges only the submitted project month field and amount',()=>{
  const receipt={ok:true,warehouse:'甲',ym:'2026-10',signature:'new-effective',values:{mech_0:'88.00',mech_1:'125.50'},sources:{}};
  assert.equal(readInternalSave(receipt,'甲','2026-10','mech_1','125.50'),receipt);
  for(const corrupt of [{...receipt,ok:false},{...receipt,warehouse:'乙'},{...receipt,ym:'2026-09'},{...receipt,signature:''},{...receipt,values:{mech_0:'125.50'}},{...receipt,values:{mech_1:'125.00'}}]){
    assert.throws(()=>readInternalSave(corrupt,'甲','2026-10','mech_1','125.50'),error=>error.code==='invalid_receipt');
  }
});

const base={warehouse:'甲',revision:0,signature:'captured-month-values',can_initialize:true,base_month:'',category_totals:{zero:null,monthly:null,internal:null},i6:null,note:''};
const draft={base_month:'2026-09',zero:'0',monthly:'0',internal:'0',i6:'0',note:'已核原汇总，前期费用及i6明确为0'};
test('history initialization requires explicit amounts and preserves unknown optional categories',()=>{
  const payload=historyInitialization(base,draft);
  assert.deepEqual(payload,{warehouse:'甲',revision:0,effective_signature:'captured-month-values',base_month:'2026-09',category_totals:{zero:'0.00',monthly:'0.00',internal:'0.00',weekly:null,company:null},i6:'0.00',note:draft.note});
  for(const field of ['zero','monthly','internal','i6','note','base_month'])assert.equal(historyInitialization(base,{...draft,[field]:''}),null);
  assert.equal(historyInitialization(base,{...draft,base_month:'2026-13'}),null);
  assert.equal(historyInitialization(base,{...draft,zero:'-1'}),null);
  assert.equal(historyInitialization({...base,can_initialize:false},draft),null);
  assert.equal(historyInitialization({...base,revision:1},draft),null);
});

test('history initialization acknowledges only the submitted project and first revision',()=>{
  const payload=historyInitialization(base,draft);
  assert.doesNotThrow(()=>readWorkResult({ok:true,warehouse:'甲',revision:1},'history-initialize',payload));
  for(const receipt of [{ok:true,warehouse:'乙',revision:1},{ok:true,warehouse:'甲',revision:0},{ok:true,warehouse:'甲',revision:2},{ok:false,warehouse:'甲',revision:1}])assert.throws(()=>readWorkResult(receipt,'history-initialize',payload),error=>error.code==='invalid_receipt');
});

function workbench(){return {ok:true,months:['2026-10'],settings:{shown_projects:['甲'],plate_keywords:[],revision:0},projects:[{warehouse:'甲'}],details:[],effective:[],reconciliations:[{warehouse:'甲',relation:'report',left:null,right:null,pending:null,raw:null,ignored:'0.00',revision:0,i8_revision:0,i6:null,recorded_total:'9600.00',recorded_months:['2026-10'],i8_usage:'9599.00',missing_reasons:['累计起点待补','固定i6待补'],i8_checked_at:'2026-11-02T00:00:00Z',i8_source_status:'no-records'}],billDifferences:[],i8:[],histories:[],summary:[],history_bases:[base]};}
function page(){return {...workbench(),
  company_rows:[{warehouse:'甲',values:['1','甲项目','2025','06',...Array(10).fill(null),'原备注']}],
  company_rental_alerts:{month_opened:true,rental_confirmed:true,has_draft_rental:false,pending_count:1,pending_by_warehouse:{甲:1},
    unlinked_positive:[{name:'待关联位置',amount:'20.00',line_count:1}]},
};}
test('page reads require one complete company row per project and only the requested financial month',()=>{
  const data=page();data.months.unshift('2026-09');
  const result=readWorkbenchPage(data,'2026-10');
  assert.deepEqual(result.months,['2026-09','2026-10']);
  assert.deepEqual(result.company_rental_alerts,data.company_rental_alerts);
  for(const corrupt of [
    value=>delete value.company_rows,
    value=>delete value.company_rental_alerts,
    value=>value.company_rental_alerts.unlinked_positive[0].amount='0.00',
    value=>value.company_rows[0].values.pop(),
    value=>value.company_rows[0].values[4]='NaN',
    value=>value.company_rows[0].values[2]=2025,
    value=>value.company_rows[0].warehouse='乙',
    value=>{value.projects.push({warehouse:'乙'});value.company_rows.push(structuredClone(value.company_rows[0]));},
    value=>value.summary.push({warehouse:'甲',ym:'2026-09',cumulative:{weekly:null}}),
  ]){const data=page();corrupt(data);assert.throws(()=>readWorkbenchPage(data,'2026-10'));}
});

test('company rows follow display selection and real project ids while preserving weekly and note overrides',()=>{
  const source=page();source.projects.push({warehouse:'乙'});
  source.company_rows[0].values[4]='125.125';
  source.company_rows.push({warehouse:'乙',values:['2','乙项目',null,null,'20.125',null,'999',null,null,null,null,'888',null,null,'旧备注']});
  source.histories=[{warehouse:'乙',original_months:{'2026-10':{weekly:'12.50'}}}];
  source.summary=[{warehouse:'乙',ym:'2026-10',cumulative:{weekly:'33.00'},note:'当前备注'}];
  source.effective=[{warehouse:'乙',ym:'2026-10',signature:'current',values:{weekly:'10.00'},sources:{}}];
  const data=readWorkbenchPage(source,'2026-10');
  const rows=companySummaryRows(data,'2026-10',[{warehouse:'乙',id:42},{warehouse:'甲',id:7}]);
  assert.deepEqual(rows.map(row=>[row.id,row.c0,row.c1]),[['42','1','乙项目'],['7','2','甲项目'],['total','合计',null]]);
  assert.equal(rows[0].c6,'33.00');assert.equal(rows[0].c11,'12.50');assert.equal(rows[0].c14,'当前备注');
  assert.equal(rows[2].c4,'145.25');assert.equal(rows[2].c5,null);assert.equal(rows[2].c6,'33.00');assert.equal(rows[2].c11,'10.00');
  assert.equal(source.company_rows[1].values[6],'999');
  assert.throws(()=>companySummaryRows(data,'2026-10',[{warehouse:'不存在',id:99}]));
});

test('company totals preserve explicit zero and empty display selection',()=>{
  const source=page();source.company_rows[0].values[4]='0.00';
  const data=readWorkbenchPage(source,'2026-10');
  assert.equal(companySummaryRows(data,'2026-10',[{warehouse:'甲',id:7}])[1].c4,'0.00');
  const empty=companySummaryRows(data,'2026-10',[]);
  assert.equal(empty.length,1);assert.equal(empty[0].c4,null);assert.equal(empty[0].c11,null);
});
test('workbench keeps recorded totals and checked source states separate from unknown cumulative amounts',()=>{
  const data=readWorkbench(workbench());
  assert.equal(data.relations[0].left,null);
  assert.equal(data.relations[0].recorded_total,'9600.00');
  assert.equal(data.relations[0].i8_usage,'9599.00');
  assert.deepEqual(data.relations[0].missing_reasons,['累计起点待补','固定i6待补']);
  assert.equal(data.relations[0].i8_source_status,'no-records');
  assert.equal(data.history_bases[0].signature,'captured-month-values');
  const legacy=workbench();delete legacy.history_bases;assert.deepEqual(readWorkbench(legacy).history_bases,[]);
  for(const corrupt of [value=>value.reconciliations[0].recorded_total='NaN',value=>value.reconciliations[0].missing_reasons=null,value=>value.history_bases[0]={...base,signature:''}]){
    const value=workbench();corrupt(value);assert.throws(()=>readWorkbench(value));
  }
});

const emptyDiff = { added:[], changed:[], removed:[], affected_months:[], unmapped_count:0, previous_fetched_at:null };
const unknownTotals = { usage:null, project:null, team:null };
const zeroCounts = { usage:0, project:0, team:0 };
const impact = { report:{ delta:null, needs_clearing_review:false }, internal:{ delta:null, needs_clearing_review:false } };

test('first empty i8 reads cannot masquerade as adoptable zero snapshots',()=>{
  const project={warehouse:'甲',totals:unknownTotals,before:{},complete:false,reduction:false,changed:false,
    source_status:'no-records',diff:emptyDiff,unmapped_bills:[],impact:null};
  const preview={ok:true,preview_id:'read-empty',projects:[project],unmapped_projects:[],missing_projects:[],counts:zeroCounts};
  assert.equal(readI8Preview(preview).projects[0].source_status,'no-records');
  for(const corrupt of [{...project,complete:true},{...project,totals:{...unknownTotals,usage:'0.00'}},{...project,source_status:'unknown'}])assert.throws(()=>readI8Preview({...preview,projects:[corrupt]}));
});

test('i8 previews read month moves, relation impact and both exceptions without discovery records', () => {
  const sources = { usage:[{id:'unmapped',amount:'2.00'}], project:[], team:[] };
  const totals = { usage:'10.00', project:'0.00', team:'0.00' };
  const diff = { ...emptyDiff, affected_months:['2026-11','2026-12','unmapped'], unmapped_count:1,
    changed:[{ kind:'usage', id:'moved', bill:'U1', title:'机械费', month:'2026-12', before_month:'2026-11',
      before_amount:'1.00', after_amount:'8.00', before_approval:null, after_approval:null }] };
  const row = { warehouse:'甲', totals, before:{warehouse:'甲',totals:{usage:'1.00'}},
    complete:true, reduction:false, changed:true, source_status:'available', diff, impact,
    unmapped_bills:[{...sources.usage[0],kind:'usage',title:'待核',month:'unmapped',periodName:'12月',periodKey:'待核键',cross_month_hint:''}] };
  const preview = { ok:true, preview_id:'test', counts:{...zeroCounts,usage:3}, projects:[row],
    missing_projects:[{warehouse:'乙',totals,fetched_at:null}],
    unmapped_projects:[{projectId:'no-match',projectName:'i8项目',totals,sources,candidate_warehouses:[],counts:{...zeroCounts,usage:1}}] };
  assert.deepEqual(readI8Preview(preview), preview);
  assert.throws(() => readI8Preview({...preview, missing_projects:undefined}));
  assert.throws(() => readI8Preview({...preview, projects:[{...row, unmapped_bills:[]}]}));
  assert.throws(() => readI8Preview({...preview, projects:[{...row, impact:null}]}));
});

test('draft keys preserve project, relation and month', () => {
  assert.equal(new Set([
    monthDraftKey('甲','report','2026-11'), monthDraftKey('乙','report','2026-11'),
    monthDraftKey('甲','internal','2026-11'), monthDraftKey('甲','report','2026-12'),
  ]).size, 4);
});

test('signed differences use positive, negative and neutral classes', () => {
  assert.equal(gapClass('0.01'), 'recon-gap-pos');
  assert.equal(gapClass('-0.01'), 'recon-gap-neg');
  for (const zero of ['0.00','-0.00',null]) assert.equal(gapClass(zero), 'recon-gap-neutral');
  assert.equal(signedMoney('0.01'), '+0.01');
  assert.equal(signedMoney('-0.01'), '-0.01');
});

test('month offset previews only an opposite-signed pair and preserves exact cents', () => {
  const month = (ym, report_remaining, internal_remaining = null) => ({ ym, report_remaining, internal_remaining });
  const sep = month('2026-09', '-47800.00', '-4000.00');
  const oct = month('2026-10', '47799.67', '5300.00');
  assert.deepEqual(monthOffsetSelection([oct, sep], 'report'), {
    negative_ym: sep.ym, positive_ym: oct.ym, amount: '47799.67', negative_after: '-0.33', positive_after: '0.00',
  });
  assert.deepEqual(monthOffsetSelection([sep, oct], 'internal'), {
    negative_ym: sep.ym, positive_ym: oct.ym, amount: '4000.00', negative_after: '0.00', positive_after: '1300.00',
  });
  assert.equal(monthOffsetSelection([sep], 'report'), null);
  assert.equal(monthOffsetSelection([sep, month('2026-11', '-1.00')], 'report'), null);
  assert.equal(monthOffsetSelection([sep, month('2026-11', null)], 'report'), null);
});

test('month offset receipts match the selected pair and amount', () => {
  const payload = { relation: 'report', negative_ym: '2026-09', positive_ym: '2026-10', amount: '4000.00' };
  const receipt = { ok: true, offset_id: '42', ...payload };
  readWorkResult(receipt, 'month-offsets', payload);
  assert.throws(() => readWorkResult({ ...receipt, amount: '3.00' }, 'month-offsets', payload));
  readWorkResult(receipt, 'month-offset-undo', { offset_id: '42' });
  assert.throws(() => readWorkResult(receipt, 'month-offset-undo', { offset_id: '43' }));
});

test('notice offsets use selected remainders and require one row on the larger side', () => {
  const row = remaining_amount => ({ remaining_amount, amount: '100.00', stat_settle: '100.00' });
  assert.deepEqual(noticeSelection([row('0.10'), row('0.20')], [row('0.15'), row('0.15')]), {
    report: '0.30', notice: '0.30', difference: '0.00', error: '', offset: '0.30', partial: false,
  });
  assert.match(noticeSelection([row('10.00')], []).error, /两边/);
  assert.match(noticeSelection([row('0.00')], [row('0.00')]).error, /大于零/);
  assert.equal(noticeSelection([row('10.00')], [row('-2.00'), row('12.00')]).error, '');
  assert.deepEqual(noticeSelection([row('10.00')], [row('4.99'), row('5.00')]), {
    report: '10.00', notice: '9.99', difference: '-0.01', error: '', offset: '9.99', partial: true,
  });
  assert.equal(noticeSelection([row('5.00'), row('5.00')], [row('10.01')]).offset, '10.00');
  assert.match(noticeSelection([row('5.00'), row('5.00')], [row('9.99')]).error, /较大的一边只能选一项/);
  assert.match(noticeSelection([row('9.99')], [row('5.00'), row('5.00')]).error, /较大的一边只能选一项/);
  assert.doesNotThrow(() => readWorkResult({ ok: true, group_id: '12' }, 'notice-matches', {}));
  assert.throws(() => readWorkResult({ ok: true }, 'notice-matches', {}));
  assert.throws(() => readWorkResult({ ok: true, group_id: '13' }, 'notice-match-undo', { group_id: '12' }));
});

test('preview unmapped partitioning avoids duplicating diff rows and groups distinct cycle keys', () => {
  const diff = {
    added: [{ kind: 'usage', id: 'u1', bill: 'B1', title: '12月', month: 'unmapped', amount: '10.00', approval: null }],
    changed: [{ kind: 'team', id: 't1', bill: 'B2', title: '未知', month: 'unmapped', before_month: '2026-11',
      before_amount: '5.00', after_amount: '6.00', before_approval: '5.00', after_approval: '6.00' }],
    removed: [],
    previous_fetched_at: null,
    affected_months: ['2026-11', 'unmapped'],
    unmapped_count: 3,
  };
  const unmappedBills = [
    { kind: 'usage', id: 'u1', bill: 'B1', title: '12月', periodName: '12', periodKey: 'k1', amount: '10.00', approval: null },
    { kind: 'team', id: 't1', bill: 'B2', title: '未知', periodName: '', periodKey: 'k2', amount: '6.00', approval: '6.00' },
    { kind: 'usage', id: 'u2', bill: 'B3', title: '历史', periodName: 'Q1', periodKey: 'k1', amount: '3.00', approval: null },
  ];
  const partitioned = partitionPreviewUnmapped(diff, unmappedBills);
  assert.equal(partitioned.hasDiffUnmapped, true);
  assert.deepEqual(partitioned.remaining.map(r => `${r.kind}:${r.id}`), ['usage:u2']);
  assert.equal(partitioned.byKey.get('usage:u1')?.periodKey, 'k1');

  const groups = unmappedCycleGroups({
    usage: [
      { id: 'u1', bill: 'B1', title: '', periodName: '', periodKey: 'k2', amount: '1.00', approval: null, cross_month_hint: '' },
      { id: 'u2', bill: 'B2', title: '', periodName: 'Q1', periodKey: 'k1', amount: '2.00', approval: null, cross_month_hint: '' },
      { id: 'u3', bill: 'B3', title: '', periodName: '', periodKey: '', amount: '3.00', approval: null, cross_month_hint: '' },
    ],
    project: [],
    team: [
      { id: 't1', bill: 'B4', title: '', periodName: '01', periodKey: 'k2', amount: '4.00', approval: '4.00', cross_month_hint: '' },
    ],
  });
  assert.deepEqual(groups, [
    { periodKey: 'k1', periodName: 'Q1', count: 1 },
    { periodKey: 'k2', periodName: '01', count: 2 },
  ]);
});

test('missing i8 projects need attention even when adopted amounts still balance', () => {
  const project = { warehouse: '甲', name: '甲项目', has_data: true };
  const snapshot = status => ({
    projects: [project],
    relations: ['report', 'internal'].map(relation => ({
      warehouse: '甲', relation, raw: '0.00', unexplained: '0.00', missing_reasons: [], i8_source_status: status,
    })),
    monthly: { 甲: { months: [], month_offsets: [] } }, reconciling_items: [], billDifferences: [],
  });
  for (const mode of ['report', 'internal']) {
    const available = projectQueue(snapshot('available'), mode);
    const missing = projectQueue(snapshot('missing'), mode);
    assert.equal(available.entries[0].tier, 4);
    assert.deepEqual(available.missingI8, []);
    assert.equal(missing.entries[0].tier, 2);
    assert.equal(missing.entries[0].signals.text, '最近 i8 全量抓取未返回');
    assert.deepEqual(missing.missingI8.map(p => p.warehouse), ['甲']);
  }
});
