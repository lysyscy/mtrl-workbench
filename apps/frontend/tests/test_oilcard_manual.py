"""Manual invoice recovery keeps one real row after a lost receipt."""
from uuid import uuid4

from playwright.sync_api import expect
from live_data import get, open_page, grid_row
from preview_select import pick_popup_option, pick_option
from test_preview import browser_page as browser_page
from test_preview import server as server


def test_manual_invoice_lost_reply_and_same_row_number(server, browser_page, api, disposable, projects):
    page, _ = browser_page
    archives = get(api, '/api/m13/archives')
    account = next(a for a in archives['accounts'] if a['status'] == 'active')
    project = next(p for p in projects if p['id'] == account['project_id'])
    mark = 'QA-' + uuid4().hex
    writes = []

    def lose_reply(route):
        response = route.fetch()
        assert response.ok
        assert response.json()['ok']
        writes.append(response.json()['item'])
        route.fulfill(response=response, body='{')

    open_page(page, server, 'oilcard', '油卡管理')
    page.locator('.oilcard-activity-bar .ant-segmented-item').filter(has_text='发票明细').click()
    page.get_by_role('button', name='手动增行', exact=True).click()
    dialog = page.get_by_role('dialog', name='手动增行', exact=True)
    dialog.get_by_label('手工登记价税合计').fill('1.23')
    dialog.get_by_label('手工登记日期或原标记', exact=True).fill('2026-11-12')
    dialog.get_by_label('手工登记备注').fill(mark)
    picker = dialog.get_by_label('分配项目 1', exact=True)
    picker.fill(project['disp'])
    pick_popup_option(page, project['disp'])
    if sum(a['project_id'] == account['project_id'] for a in archives['accounts']) > 1:
        pick_option(page, '分配账户 1', account['name'])
    expect(dialog.get_by_label('分配账户 1').locator('xpath=ancestor::div[contains(@class,"ant-select")][last()]')).to_contain_text(account['name'])
    page.route('**/api/m13/invoices/manual', lose_reply)
    dialog.get_by_role('button', name='登记已开金额', exact=True).click()
    expect(dialog).not_to_be_visible()
    expect(page.get_by_role('button', name='手动增行', exact=True)).to_be_disabled()
    page.locator('.oilcard-activity-bar .ant-segmented-item').filter(has_text='充值流水').click()
    expect(page.get_by_role('button', name='新增充值', exact=True)).to_be_disabled()
    page.get_by_role('tab', name='账户与油卡', exact=True).click()
    expect(page.get_by_role('button', name='新增主卡', exact=True)).to_be_disabled()
    archives_panel = page.get_by_role('tabpanel', name='账户与油卡', exact=True)
    expect(archives_panel.get_by_role('button', name='新增副卡', exact=True).first).to_be_disabled()
    expect(archives_panel.locator('.oilcard-order-handle').first).to_have_attribute('aria-disabled', 'true')
    expect(archives_panel.get_by_role('button', name='调整顺序', exact=True)).to_have_count(0)
    page.get_by_role('button', name='核对保存结果', exact=True).click()
    expect(page.get_by_role('radiogroup', name='账务明细类型').get_by_role('radio', name='发票明细')).to_be_checked()
    confirm = page.get_by_role('button', name='已核对，保留输入继续', exact=True)
    expect(confirm).to_be_disabled()
    page.get_by_role('button', name='重读核对', exact=True).click()
    expect(confirm).to_be_enabled()
    confirm.click()
    expect(page.get_by_role('button', name='手动增行', exact=True)).to_be_enabled()
    assert len(writes) == 1
    saved = writes[0]
    matches = [r for r in get(api, '/api/m13/invoices')['invoices'] if r['manual_request_id'] == saved['manual_request_id']]
    assert len(matches) == 1
    assert matches[0]['amount'] == '1.23'
    row = grid_row(page, '.oilcard-grid-frame', saved['id'])
    row.get_by_role('button', name='修改', exact=True).click()
    edit = page.get_by_role('dialog', name='修改手工登记', exact=True)
    number = str(uuid4().int)[:20]
    edit.get_by_label('手工登记发票号码').fill(number)
    edit.get_by_role('button', name='保存修改', exact=True).click()
    expect(edit).not_to_be_visible()
    expect(page.get_by_role('button', name='手动增行', exact=True)).to_be_enabled()
    matches = [r for r in get(api, '/api/m13/invoices')['invoices'] if r['manual_request_id'] == saved['manual_request_id']]
    assert len(matches) == 1
    assert matches[0]['id'] == saved['id']
    assert matches[0]['invoice_no'] == number
    assert matches[0]['amount'] == '1.23'
    assert matches[0]['remark'] == mark


def test_recharge_date_has_separate_text_and_calendar_targets(server, browser_page, api, disposable):
    page, _ = browser_page
    open_page(page, server, 'oilcard', '油卡管理')
    page.locator('.oilcard-activity-bar .ant-segmented-item').filter(has_text='充值流水').click()
    grid = page.get_by_role('region', name='油卡充值台账', exact=True)
    expect(grid).to_have_attribute('data-layout-state', 'ready')
    entries = get(api, '/api/m13/ledger')['entries']
    rendered = grid.locator('.ag-row[row-id]:not(.ag-row-pinned)').evaluate_all(
        "rows => rows.map(row => row.getAttribute('row-id'))"
    )
    entry = next(row for row in entries if row['request_id'] in rendered and row['kind'] in ('recharge', 'adjustment'))
    label = f'日期：充值记录 #{entry["id"]}'
    textbox = grid.get_by_role('textbox', name=label, exact=True)
    text = grid.get_by_role('button', name=f'编辑{label}', exact=True)
    calendar = grid.get_by_role('button', name=f'选择{label}', exact=True)
    panel = page.locator('.oilcard-cell-popup:not(.ant-picker-dropdown-hidden)')
    widths = "grid => [...grid.querySelectorAll('.ag-header-cell[col-id]')].map(c => c.offsetWidth)"
    before = grid.evaluate(widths)
    endpoint = f'/api/m13/ledger/entries/{entry["id"]}'
    viewport = grid.locator('.ag-body-vertical-scroll-viewport')
    writes = []
    page.on('request', lambda request: writes.append(request.post_data_json['date_text'])
            if request.url.endswith(endpoint) and request.method == 'PUT' else None)

    historical = '原凭证记为月中'
    for value in (historical, ''):
        text.click()
        expect(textbox).to_be_focused()
        expect(panel).to_have_count(0)
        assert grid.evaluate(widths) == before
        textbox.fill(value)
        with page.expect_response(lambda response: response.url.endswith(endpoint) and response.ok), \
                page.expect_response(lambda response: response.url.endswith('/api/m13/ledger') and response.ok):
            textbox.press('Enter')
        viewport.evaluate('element => { element.scrollTop = 0; }')
        expect(text).to_have_text(value)

    expect(calendar).to_be_visible()
    calendar.click()
    expect(panel).to_be_visible()
    assert grid.evaluate(widths) == before
    page.get_by_role('heading', name='油卡管理', exact=True).click()
    expect(text).to_have_text('')
    assert writes == [historical, '']

    calendar.click()
    expect(panel).to_be_visible()
    day = panel.locator('.ant-picker-cell-in-view[title]').first
    chosen = day.get_attribute('title')
    with page.expect_response(lambda response: response.url.endswith(endpoint) and response.ok), \
            page.expect_response(lambda response: response.url.endswith('/api/m13/ledger') and response.ok):
        day.click()
    viewport.evaluate('element => { element.scrollTop = element.scrollHeight; }')
    expect(text).to_have_text(chosen)
    assert writes == [historical, '', chosen]
    assert next(row for row in get(api, '/api/m13/ledger')['entries'] if row['id'] == entry['id'])['date_text'] == chosen
    assert grid.evaluate(widths) == before
