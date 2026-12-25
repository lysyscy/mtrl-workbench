"""Statistics editing and settlement advisories through the registered real copy."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from playwright.sync_api import expect
import pytest

from live_data import get, money, open_page
from test_grid_widths import resize
from test_preview import server as server, browser_page as browser_page
from test_write_receipts import open_statistics


def test_hidden_notice_selection_instructions_match_the_active_search(server, browser_page):
    page, _ = browser_page
    open_page(page, server, 'notices', '付款通知书')
    selection = page.locator('.notice-selection')
    first = page.locator('.notice-grid .ag-row .notice-pick-box:enabled').first
    first.click()
    search = page.get_by_label('通知书搜索', exact=True)
    search.fill('验证无此通知书')
    expect(selection.get_by_text('当前列表外 1 条', exact=True)).to_be_visible()
    expect(selection.get_by_text('清空搜索或调整筛选查看，也可清空勾选', exact=True)).to_be_visible()
    selection.evaluate("""node => {
      window.noticeSelectionCopy = [];
      new MutationObserver(changes => {
        for (const change of changes) {
          if (change.type === 'characterData') window.noticeSelectionCopy.push(change.target.textContent);
          for (const added of change.addedNodes) window.noticeSelectionCopy.push(added.textContent);
        }
      }).observe(node, {childList: true, characterData: true, subtree: true});
    }""")
    search.clear()
    expect(selection.get_by_text('当前列表外 1 条', exact=True)).to_have_count(0)
    expect(first).to_be_checked()
    copy = page.evaluate('window.noticeSelectionCopy.join(" ")')
    assert '调整筛选查看，或清空勾选' in copy
    assert '清空搜索' not in copy


def test_notice_statistics_disclosure_and_manual_approval_widths(server, browser_page, api, disposable):
    page, _ = browser_page
    notices = get(api, '/api/m03/notice-list', period='')['items']
    counts = Counter(row['bill_no'] for row in notices)
    live = [r for r in notices if counts[r['bill_no']] == 1 and not r['is_excluded'] and not r['is_revoked']
            and r['pay_status'] == '未付清' and Decimal(r['amount_approved']) > 0]
    material = next(r for r in live if r['category'] == 'material' and not {'stat_settle', 'stat_paid'}.intersection(r['edited_fields']))
    jc = next(r for r in live if r['category'] == 'jc')
    manual = next(r for r in live if r['is_manual'])
    previous_scale = get(api, '/api/m15/theme', surface='react')
    scale = next(setting for setting in previous_scale['scales'] if float(setting['css']) == 1)
    assert api.post('/api/m15/ui-scale', json={'ui_scale': scale['key']}).is_success
    try:
        open_page(page, server, 'notices', '付款通知书')
        grid = page.locator('.notice-grid')
        expect(grid).to_have_attribute('data-layout-state', 'ready')
        stats = grid.locator('.ag-header-cell[col-id="stat_settle"], .ag-header-cell[col-id="stat_paid"]')
        expect(stats).to_have_count(0)
        editable_ids = [str(row['notice_id']) for row in notices if not row['is_excluded'] and not row['is_revoked']]
        observed = grid.evaluate('''(grid, ids) => {
            const viewport = grid.querySelector('.ag-grid-viewport, .ag-body-viewport').getBoundingClientRect();
            const editable = new Set(ids);
            const visible = [...grid.querySelectorAll('.ag-grid-scrolling-rows .ag-row[row-id]')].filter(row => {
                const rect = row.getBoundingClientRect();
                return rect.top < viewport.bottom && rect.bottom > viewport.top
                    && editable.has(row.getAttribute('row-id')) && row.querySelector('[col-id="pay_amount"]');
            }).length;
            return {width: innerWidth, height: innerHeight, scale: Number(getComputedStyle(document.documentElement).getPropertyValue('--fscale')),
                inputs: grid.querySelectorAll('input').length, visible, dom: document.querySelectorAll('*').length};
        }''', editable_ids)
        assert (observed['width'], observed['height'], observed['scale']) == (1920, 1080, 1)
        assert 0 < observed['inputs'] <= observed['visible'] and observed['dom'] < 5200, observed
        expect(grid.locator('input:not([data-pay-notice])')).to_have_count(0)
        toggle = page.get_by_role('switch', name='显示统计列', exact=True)
        expect(toggle).not_to_be_checked()
        toggle.click()
        expect(toggle).to_be_checked()
        expect(stats).to_have_count(2)
        expect(grid.locator('[col-id="stat_settle"] input, [col-id="stat_paid"] input')).to_have_count(0)
        toggle.click()
        expect(stats).to_have_count(0)

        search = page.get_by_label('通知书搜索', exact=True)
        search.fill(material['bill_no'])
        popup = open_statistics(page, material)
        approval = Decimal(material['amount_approved'])
        settlement = popup.get_by_label(material['bill_no']+'统计结算金额', exact=True)
        paid = popup.get_by_label(material['bill_no']+'统计付款金额', exact=True)
        expect(settlement).to_have_accessible_description('随审批金额')
        expect(paid).to_have_accessible_description('随有效流水')
        settlement.fill(str(approval + Decimal('0.01')))
        settlement.blur()
        expect(popup.get_by_role('alert')).to_be_visible()
        expect(popup.get_by_role('button', name='重试', exact=True)).to_be_enabled()
        popup.get_by_role('button', name='取消', exact=True).click()
        expect(settlement).to_have_value(material['stat_settle'])
        value = '0.00' if Decimal(material['stat_settle']) else str(approval)
        settlement.fill(value)
        settlement.press('Enter')
        popup.get_by_role('button', name='关闭', exact=True).click()
        badge = grid.get_by_role('button', name=material['bill_no']+'已调统计，调整统计口径', exact=True)
        expect(badge).to_be_visible()
        badge.click()
        expect(settlement).to_have_value(value)
        expect(settlement).to_have_accessible_description('人工覆盖，自动口径随审批金额')
        expect(popup.get_by_text('人工覆盖，自动口径随审批金额', exact=True)).to_be_visible()
        paid_override = '0.00' if Decimal(material['stat_paid']) else '0.01'
        paid.fill(paid_override)
        paid.press('Enter')
        expect(paid).to_have_accessible_description('人工覆盖，自动口径随有效流水')
        expect(popup.get_by_text('人工覆盖，自动口径随有效流水', exact=True)).to_be_visible()
        paid.fill('')
        paid.press('Enter')
        expect(popup.get_by_role('alert')).to_contain_text('金额不得为空字符串')
        popup.get_by_role('button', name='取消', exact=True).click()
        expect(paid).to_have_value(paid_override)
        popup.get_by_role('button', name='关闭', exact=True).click()

        search.fill(jc['bill_no'])
        popup = open_statistics(page, jc)
        expect(popup.get_by_text('不参与统计', exact=True)).to_be_visible()
        expect(popup.get_by_label(jc['bill_no']+'统计结算金额', exact=True)).to_have_count(0)
        expect(popup.get_by_label(jc['bill_no']+'统计付款金额', exact=True)).to_be_editable()
        page.keyboard.press('Escape')
        expect(popup).not_to_be_visible()

        search.fill(manual['bill_no'])
        trigger = grid.get_by_role('button', name=re.compile(f'^编辑{re.escape(manual["bill_no"])}审批金额'))
        editor = grid.get_by_role('textbox', name=manual['bill_no']+'审批金额', exact=True)
        expect(trigger).to_be_visible()
        expect(editor).to_have_count(0)
        resize(page, '.notice-grid', 'project_display')
        page.evaluate('''() => {
            const grid = document.querySelector('.notice-grid');
            const read = () => [...grid.querySelectorAll('.ag-header-cell[col-id]')].map(e => e.getBoundingClientRect().width);
            const before = read();
            window.noticeWidths = {running: true, frames: 0, drift: 0};
            const sample = () => {
                if (!window.noticeWidths.running) return;
                const current = read();
                window.noticeWidths.frames++;
                window.noticeWidths.drift = Math.max(window.noticeWidths.drift,
                    ...current.map((width, i) => Math.abs(width - before[i])));
                requestAnimationFrame(sample);
            };
            sample();
        }''')
        trigger.click()
        expect(editor).to_be_focused()
        updated = Decimal(manual['amount_approved']) + Decimal('0.01')
        editor.fill(str(updated))
        with page.expect_response('**/api/m03/actions/amount') as write, page.expect_response('**/api/m03/notice-list?*') as reread:
            editor.press('Enter')
        assert write.value.ok and write.value.json()['ok']
        actual = next(r for r in reread.value.json()['items'] if r['notice_id'] == manual['notice_id'])
        assert Decimal(actual['amount_approved']) == updated
        expect(editor).to_have_count(0)
        expect(trigger).to_contain_text(money(updated))
        drift = page.evaluate('''() => {window.noticeWidths.running = false; return window.noticeWidths}''')
        assert drift['frames'] > 2 and drift['drift'] == 0, drift
        print(f'PR-6 DOM {observed}, 列宽 {drift}')
    finally:
        assert api.post('/api/m15/ui-scale', json={'ui_scale': previous_scale['ui_scale']}).is_success


def selected_contracts(api):
    notices = get(api, '/api/m03/notice-list', period='')['items']
    counts = Counter(row['bill_no'] for row in notices)
    eligible = {r['notice_id']: r for r in notices if r['category'] == 'jc' and r['has_link'] and not r['pay_block_reason']
                and Decimal(r['pay_amount']) > 0 and counts[r['bill_no']] == 1}
    date = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    ids = list(eligible)
    for i in range(0, len(ids), 100):
        result = api.post('/api/m03/payment-context', json={'ids': ids[i:i+100], 'pay_date': date})
        result.raise_for_status()
        for context in result.json()['rows']:
            if context.get('contract_amounts'):
                yield eligible[context['notice_id']], context


def advisory_case(api, scenario):
    cent = Decimal('0.01')
    groups = defaultdict(list)
    for row, context in selected_contracts(api):
        amounts = context['contract_amounts']
        due = Decimal(row['pay_amount'])
        if scenario == 'missing' and amounts['settlement'] is None and not context['term_warning']:
            return [row], context, [cent]
        if amounts['settlement'] is None:
            continue
        remaining = Decimal(amounts['settlement']) - Decimal(amounts['paid'])
        if scenario == 'single' and remaining < due and not context['term_warning']:
            return [row], context, [max(remaining + cent, cent)]
        groups[context['contract_id']].append((row, context, due, remaining))
    if scenario == 'same-contract':
        for group in groups.values():
            if len(group) < 2:
                continue
            rows, proposed = [], []
            for row, context, due, remaining in sorted(group, key=lambda item: item[2], reverse=True):
                if remaining < cent:
                    break
                rows.append(row)
                proposed.append(min(due, remaining, remaining - sum(proposed) + cent))
                if len(rows) > 1 and sum(proposed) > remaining:
                    return rows, context, proposed
    raise AssertionError(f'真实副本没有 {scenario} 集采提醒样本')


@pytest.mark.parametrize('scenario', ['same-contract', 'single', 'missing'])
def test_notice_contract_warning_allows_real_payment(server, browser_page, api, disposable, scenario):
    page, _ = browser_page
    rows, context, amounts = advisory_case(api, scenario)
    open_page(page, server, 'notices', '付款通知书')
    page.get_by_role('button', name='粘贴单据号勾选', exact=True).click()
    page.get_by_label('单据号', exact=True).fill('\n'.join(row['bill_no'] for row in rows))
    page.get_by_role('button', name='匹配并勾选', exact=True).click()
    result = page.get_by_role('dialog', name='单据号勾选结果', exact=True)
    expect(result).to_contain_text(f'已勾选 {len(rows)} 条')
    result.get_by_role('button', name='完成', exact=True).click()
    page.locator('.notice-pay-action').click()
    dialog = page.get_by_role('dialog', name='批量付款', exact=True)
    confirm = dialog.get_by_role('button', name='确认付款', exact=True)
    expect(confirm).to_be_enabled()
    inputs = [dialog.get_by_label(row['bill_no']+'本次付款金额', exact=True) for row in rows]
    alert = dialog.locator('.notice-settlement-alerts p')
    if scenario == 'same-contract':
        for field in inputs:
            field.fill('0.00')
        expect(alert).to_have_count(0)
    for field, amount in zip(inputs, amounts, strict=True):
        field.fill(str(amount))
    expect(alert).to_have_count(1)
    settle = context['contract_amounts']['settlement']
    paid = Decimal(context['contract_amounts']['paid'])
    proposed = sum(amounts)
    expect(alert).to_contain_text(context['contract_no'] or str(context['contract_id']))
    expect(alert).to_contain_text(f'累计已付 {money(paid)} 元')
    expect(alert).to_contain_text(f'本次拟付 {money(proposed)} 元')
    if settle is None:
        expect(alert).to_contain_text('未填结算额')
    else:
        expect(alert).to_contain_text(f'结算额 {money(settle)} 元')
        expect(alert).to_contain_text(f'拟超结算 {money(paid + proposed - Decimal(settle))} 元')
    expect(confirm).to_be_enabled()
    dialog.get_by_label('本批付款备注', exact=True).fill('隔离副本付款验收')
    with page.expect_response('**/api/m03/actions/batch-pay') as write:
        confirm.click()
        if context['term_warning']:
            continue_button = dialog.get_by_role('button', name='继续付款', exact=True)
            expect(alert).to_be_visible()
            expect(continue_button).to_be_enabled()
            continue_button.click()
    receipt = write.value.json()
    assert write.value.ok and receipt['ok'] and set(receipt['created']) == {row['notice_id'] for row in rows}
    expect(page.get_by_role('dialog', name='付款结果', exact=True)).to_be_visible()
    actual = {r['notice_id']: r for r in get(api, '/api/m03/notice-list', period='')['items']}
    for row, amount in zip(rows, amounts, strict=True):
        assert Decimal(actual[row['notice_id']]['amount_paid']) == Decimal(row['amount_paid']) + amount
