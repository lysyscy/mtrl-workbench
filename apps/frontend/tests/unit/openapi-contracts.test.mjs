import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import * as v from 'valibot';
import {
  WHITELIST_OPERATIONS,
  generateOpenApiTypes,
} from '../../scripts/generate-openapi-types.mjs';
import {
  jcDetailResponseSchema,
  jcListResponseSchema,
  mechScreenResponseSchema,
  moneyStrSchema,
  noticeAmountActionResponseSchema,
  noticeListResponseSchema,
  nullableMoneyStrSchema,
  oilLedgerResponseSchema,
  oilReconciliationResponseSchema,
} from '../../src/shared/api/generated/contracts.valibot.ts';

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const specPath = path.join(frontendDir, 'openapi.json');
const generatedTypesPath = path.join(frontendDir, 'src/shared/api/generated/contracts.types.ts');

test('openapi generator: whitelist-only output, zero export *, zero any, 100% idempotent', () => {
  const spec = JSON.parse(fs.readFileSync(specPath, 'utf8'));
  const firstRun = generateOpenApiTypes(spec);
  const secondRun = generateOpenApiTypes(spec);

  assert.equal(firstRun, secondRun, 'repeated generation must produce 0-byte diff');
  const onDisk = fs.readFileSync(generatedTypesPath, 'utf8');
  assert.equal(onDisk, firstRun, 'committed contracts.types.ts must match generator output');

  assert.equal(WHITELIST_OPERATIONS.length, 14);
  for (const opKey of WHITELIST_OPERATIONS) {
    assert.ok(firstRun.includes(JSON.stringify(opKey)), `missing whitelisted op ${opKey}`);
  }

  assert.ok(!firstRun.includes('/api/m03/settings/printer'));
  assert.ok(!firstRun.includes('/api/m03/notices/unresolved'));
  assert.ok(!firstRun.includes('export *'));
  assert.ok(!firstRun.includes(': any'));
  assert.ok(!firstRun.includes('@ts-ignore'));
});

test('valibot moneyStrSchema: 100% rejects numeric money and malformed strings, preserves null without zero-fill', () => {
  const validValues = ['0.00', '12345.67', '-0.01', '-999999.99'];
  for (const val of validValues) {
    assert.equal(v.parse(moneyStrSchema, val), val);
    assert.equal(v.parse(nullableMoneyStrSchema, val), val);
  }

  const invalidValues = [123.45, 0, -10.5, 100, Number.NaN, '12.3', '12.345', '', '12,345.67', 'abc', true];
  for (const bad of invalidValues) {
    const res = v.safeParse(moneyStrSchema, bad);
    assert.equal(res.success, false, `expected moneyStrSchema to reject ${String(bad)}`);
    const nullRes = v.safeParse(nullableMoneyStrSchema, bad);
    assert.equal(nullRes.success, false, `expected nullableMoneyStrSchema to reject ${String(bad)}`);
  }

  assert.equal(v.parse(nullableMoneyStrSchema, null), null);
});

test('valibot mod03_notice schemas: preserve undeclared keys, preserve null, reject numeric money', () => {
  const validList = {
    filters: {
      period: '2026-12',
      project_ids: ['1'],
      category: '',
      approve_status: '',
      pay_status: '',
      extra_filter: 'keep',
    },
    counters: {
      shown: 1,
      effective: 1,
      excluded: 0,
      revoked: 0,
      excluded_by: {},
      text: '共 1 条',
    },
    payment_methods: ['网银'],
    items: [
      {
        notice_id: 101,
        doc_date: '2026-12-12',
        bill_no: 'FKTZS2026120001',
        project_display: '项目A',
        project_name: '项目A全称',
        ownership_id: null,
        category: 'material',
        category_label: '辅材',
        bill_name: '材料款',
        biz_type: '材料付款',
        payee: '供应商A',
        jc_supplier: '',
        input_by: '张三',
        amount_approved_text: '100.00',
        pay_amount_text: '100.00',
        amount_paid_text: '0.00',
        stat_settle_text: '100.00',
        stat_paid_text: '0.00',
        approve_status: '已审批',
        pay_status: '未付清',
        pay_block_reason: '',
        is_excluded: false,
        exclude_source: '',
        exclude_rule_hint: '',
        jc_contract_warning: '',
        is_revoked: false,
        is_manual: false,
        edited_fields: [],
        amount_approved: '100.00',
        amount_paid: '0.00',
        pay_amount: '100.00',
        stat_settle: '100.00',
        stat_paid: '0.00',
        planned_pay_method: '网银',
        has_effective_flow: false,
        has_any_flow: false,
        has_link: false,
        is_overpaid: false,
        undeclared_row_field: 'row-extra',
      },
    ],
    undeclared_top_field: 42,
  };

  const parsed = v.parse(noticeListResponseSchema, validList);
  assert.equal(parsed.undeclared_top_field, 42);
  assert.equal(parsed.filters.extra_filter, 'keep');
  assert.equal(parsed.items[0].undeclared_row_field, 'row-extra');
  assert.equal(parsed.items[0].ownership_id, null);

  const badList = structuredClone(validList);
  badList.items[0].amount_approved = 100.0;
  assert.equal(v.safeParse(noticeListResponseSchema, badList).success, false);

  const action = v.parse(noticeAmountActionResponseSchema, {
    ok: true,
    changed: false,
    before: null,
    after: null,
    message: '无变化',
    extra_flag: true,
  });
  assert.equal(action.before, null);
  assert.equal(action.after, null);
  assert.equal(action.extra_flag, true);
});

test('valibot mod11_jc / mod06_proc / mod13_oilcard schemas: looseObject + strict money + null preservation', () => {
  const jcList = v.parse(jcListResponseSchema, {
    rows: [
      {
        id: 1,
        contract_amt: null,
        settle: '500.00',
        debt: null,
        extra_jc_col: 'preserved',
      },
    ],
    count: 1,
    totals: { contract_amt: null, settle: '500.00' },
    columns: [],
    sum_keys: ['settle'],
    projects: [],
    tags: [],
    payment_methods: ['网银'],
    fetch_default_since: '2026-01-01',
    extra_meta: 'ok',
  });
  assert.equal(jcList.rows[0].contract_amt, null);
  assert.equal(jcList.rows[0].debt, null);
  assert.equal(jcList.rows[0].extra_jc_col, 'preserved');
  assert.equal(jcList.totals.contract_amt, null);
  assert.equal(jcList.extra_meta, 'ok');

  assert.equal(
    v.safeParse(jcDetailResponseSchema, {
      ok: true,
      kind: 'ok',
      message: '',
      data: {
        id: 1,
        contract_amt: 500.0,
        supplier_invoices: [],
        trade_invoices: [],
        payments: [],
        payment_display_rows: [],
      },
    }).success,
    false,
  );

  const mech = v.parse(mechScreenResponseSchema, {
    mech: { W1: { '2026-12': [null, 12.5] } },
    count: 1,
    columns: ['mech_0', 'mech_1'],
    sections: {},
    sources: {},
    effective_signatures: {},
    detail_signatures: {},
    effective_values: { W1: { '2026-12': { mech_0: null, mech_1: '12.50' } } },
    mech_0_source: {},
    manual_months: {},
    extra_mech: 'kept',
  });
  assert.equal(mech.extra_mech, 'kept');
  assert.equal(mech.effective_values.W1['2026-12'].mech_0, null);
  assert.equal(mech.effective_values.W1['2026-12'].mech_1, '12.50');

  assert.equal(
    v.safeParse(mechScreenResponseSchema, {
      mech: {},
      count: 0,
      columns: [],
      sections: {},
      sources: {},
      effective_signatures: {},
      detail_signatures: {},
      effective_values: { W1: { '2026-12': { mech_1: 12.5 } } },
      mech_0_source: {},
      manual_months: {},
    }).success,
    false,
  );

  const oilLedger = v.parse(oilLedgerResponseSchema, {
    entries: [
      {
        id: 9,
        kind: 'recharge',
        account_id: 2,
        project_id: 3,
        card_id: null,
        date_text: '2026-12-12',
        amount: '300.00',
        remark: '',
        version: 'v1',
        extra_oil: 'kept',
      },
    ],
    total_amount: '300.00',
  });
  assert.equal(oilLedger.entries[0].extra_oil, 'kept');

  assert.equal(
    v.safeParse(oilReconciliationResponseSchema, {
      rows: [],
      total_amount: 300,
      invoiced_amount: '0.00',
      difference_amount: '300.00',
    }).success,
    false,
  );
});
