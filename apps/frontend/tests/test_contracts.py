"""Existing contract real field write, corrupted receipt and unified search."""
import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from preview_select import pick_option, pick_popup_option
from test_preview import server as server, browser_page as browser_page
from live_data import get,open_page,contract_sample,grid_row


def inline_trigger(page, label, field):
    return page.get_by_role('button', name=re.compile(r'^' + re.escape(f'编辑{label} {field}') + r'( |$)'))


def open_inline(page, label, field):
    inline_trigger(page, label, field).click()
    editor = page.get_by_label(f'{label} {field}', exact=True)
    expect(editor).to_be_focused()
    return editor


def test_fetch_receipt_handles_pending_items_in_its_window(server, browser_page, api, disposable):
    page, _ = browser_page
    suffix = uuid4().hex
    small = next(row for row in get(api, '/api/m01/projects', status='all') if row['project_type'] == 'small')
    shell = small['name_full']
    keyword = 'QA-' + suffix
    other_project = '测试剔除项目-' + suffix
    pending = [
        {'contract_no': 'QA-1-' + suffix, 'project_name': shell, 'doc_name': keyword, 'kind': 'needs_keyword'},
        {'contract_no': 'QA-2-' + suffix, 'project_name': other_project, 'doc_name': '按号处理合同', 'kind': 'not_archived'},
        {'contract_no': 'QA-3-' + suffix, 'project_name': other_project, 'doc_name': '按项目处理合同', 'kind': 'not_archived'},
        {'contract_no': 'QA-4-' + suffix, 'project_name': '暂未处理项目', 'doc_name': '暂未处理合同', 'kind': 'not_archived'},
    ]
    written = []
    receipt = {
        'id': 12, 'started_at': '2026-11-12T10:06:00', 'status': 'success', 'matched': 4,
        'scope': '全部合同', 'unsettled_count': 4, 'ignored_count': 0,
        'unsettled': pending, 'ignored': [],
        'summary': {'source_count': 8, 'identified_count': 8, 'inserted': 0, 'changed': 1, 'unchanged': 3},
        'matched_items_total': 4,
        'matched_items': [
            {'contract_no': f'FETCHED-{index}', 'project_name': shell, 'bill_name': '测试采购单据',
             'material_name': '测试材料', 'supplier_name': '测试供应商', 'contract_date': '2026-11-12',
             'i8_amount': '1234.56', 'status': 'updated' if index == 0 else 'unchanged'}
            for index in range(4)
        ],
    }

    def save(route):
        response = route.fetch()
        assert response.ok and response.json()['ok']
        written.append(route.request.post_data_json)
        route.fulfill(response=response)

    me = get(api, '/api/m15/users')['me']
    page.route('**/api/m02/config', lambda route: route.fulfill(json={
        'ready': True, 'account': me['account'], 'i8_user': 'offline-test', 'message': '',
    }))
    ledger_available = True
    fetch_payloads = []

    def fetch_contracts(route):
        nonlocal ledger_available
        fetch_payloads.append(route.request.post_data_json)
        ledger_available = False
        route.fulfill(json={'ok': True, 'receipt': receipt})

    def read_ledger(route):
        if ledger_available:
            route.continue_()
        else:
            route.fulfill(status=503, json={'message': '台账读取暂时失败'})

    page.route('**/api/m11/fetch', fetch_contracts)
    page.route('**/api/m11/list', read_ledger)
    pending_available = True

    def read_pending(route):
        if pending_available:
            route.fulfill(json={'items': pending[len(written):]})
        else:
            route.fulfill(status=503, json={'message': '待办读取暂时失败'})

    page.route('**/api/m11/unsettled?run_id=12', read_pending)
    page.route('**/api/m01/ownership', lambda route: route.fulfill(json={
        'kind': 'needs_keyword', 'reason': '缺少识别词', 'shell_id': small['parent_shell_id'], 'candidates': [
            {'id': small['id'], 'key': small['warehouse_name'], 'display': small['disp'], 'archived': False},
        ],
    }))
    page.route('**/api/m03/notices/ownership-assign', save)
    page.route('**/api/m14/jc-ignore', save)
    page.set_viewport_size({'width': 900, 'height': 760})
    default_since = get(api, '/api/m11/list')['fetch_default_since']
    assert default_since, '测试副本没有可用于回填的合同日期'
    open_page(page, server, 'i8', 'i8 接入层')
    direct = page.locator('.i8-relay .ant-segmented-item').filter(has_text='工作台直连')
    direct.click()
    expect(direct).to_have_class(re.compile('ant-segmented-item-selected'))
    page.locator('a[href="/preview/contracts"]').click()
    expect(page.locator('#page-title')).to_have_text('集采台账')
    page.get_by_role('button', name='抓取采购合同信息').click()
    dialog = page.get_by_role('dialog', name='抓取采购合同', exact=True)
    expect(dialog.get_by_label('合同日期起点')).to_have_value(default_since)
    dialog.get_by_role('button', name='确认抓取').click()
    expect(dialog.get_by_text('抓取已完成，台账暂未刷新。', exact=False)).to_be_visible()
    expect(dialog.get_by_text('结果待核实', exact=False)).to_have_count(0)
    assert [payload['since'] for payload in fetch_payloads] == [default_since]
    expect(dialog.get_by_text('i8 返回 8 条')).to_be_visible()
    expect(dialog.get_by_text('实际变更 1 条')).to_be_visible()
    table = dialog.get_by_role('region', name='匹配合同明细', exact=True)
    changed = table.get_by_role('row').filter(has_text='FETCHED-0')
    expect(changed).to_contain_text('实际变更')
    expect(changed).to_contain_text('测试材料')
    expect(changed).to_contain_text('测试供应商')
    expect(changed).to_contain_text('1,234.56')
    expect(table.get_by_role('row').filter(has_text='FETCHED-3')).to_contain_text('无变更')
    ledger_available = True
    dialog.get_by_role('button', name='重读台账').click()
    expect(dialog.get_by_text('抓取已完成，台账暂未刷新。', exact=False)).to_have_count(0)
    dialog.get_by_role('button', name='补归属关键词').click()
    editor = page.get_by_role('dialog', name='指定项目归属')
    editor.get_by_label('归属项目').select_option(str(small['id']))
    editor.get_by_role('link', name='到项目档案核对').click()
    return_link = page.get_by_role('link', name=f"返回集采台账核对合同 {pending[0]['contract_no']}")
    expect(return_link).to_have_attribute('href', '/preview/contracts')
    return_link.click()
    expect(editor.get_by_label('归属项目')).to_have_value(str(small['id']))
    editor.get_by_label('关键词', exact=True).fill('不在单据名中的词')
    expect(editor.get_by_role('button', name='确认补充档案')).to_be_disabled()
    editor.get_by_label('关键词', exact=True).fill(keyword)
    pending_available = False
    editor.get_by_role('button', name='确认补充档案').click()
    expect(editor.get_by_role('alert')).to_contain_text('档案已保存，但重读失败')
    expect(editor.get_by_role('button', name='确认补充档案')).to_have_count(0)
    pending_available = True
    editor.get_by_role('button', name='重读核对').click()
    expect(editor).not_to_be_visible()
    expect(dialog.get_by_text(pending[0]['contract_no'], exact=True)).not_to_be_visible()

    number = dialog.get_by_role('listitem').filter(has_text=pending[1]['contract_no'])
    number.get_by_role('button', name='仅剔除这份合同').click()
    number.get_by_role('button', name='确认加入剔除规则').click()
    expect(number).not_to_be_visible()
    project = dialog.get_by_role('listitem').filter(has_text=pending[2]['contract_no'])
    project.get_by_role('button', name='剔除这个项目').click()
    project.get_by_role('button', name='确认加入剔除规则').click()
    expect(project).not_to_be_visible()
    assert written == [
        {'doc_name': keyword, 'keyword': keyword, 'small_id': small['id']},
        {'kind': 'contract', 'contract_no': pending[1]['contract_no']},
        {'kind': 'project', 'name_full': other_project},
    ]
    expect(dialog.get_by_text(pending[3]['contract_no'], exact=True)).to_be_visible()
    dialog.get_by_role('button', name='关闭', exact=True).click()
    page.get_by_role('button', name='抓取采购合同信息').click()
    expect(dialog.get_by_role('button', name='确认抓取')).to_be_visible()
    expect(dialog.get_by_label('合同日期起点')).to_have_value(default_since)
    expect(dialog.get_by_text(pending[3]['contract_no'], exact=True)).to_have_count(0)


def test_real_unified_search_and_no_supplier_or_amount_control(server,browser_page,api):
    page,_=browser_page;row,label=contract_sample(api);open_page(page,server,'contracts','集采台账')
    search=page.get_by_label('搜索',exact=True);search.fill(label)
    expect(grid_row(page,'.contracts-grid',row['id'])).to_be_visible()
    expect(page.get_by_label('供应商',exact=True)).to_have_count(0)
    expect(page.get_by_label('合同金额筛选',exact=True)).to_have_count(0)
    page.locator('.contract-search-field .ant-input-clear-icon').click();expect(search).to_have_value('')


def test_contract_native_checkboxes_select_rows_and_all(server, browser_page):
    page, _ = browser_page
    open_page(page, server, 'contracts', '集采台账')
    grid = page.locator('.contracts-grid')
    select_all = grid.get_by_role('checkbox', name='选择当前合同', exact=True)
    checks = grid.locator('.ag-row [col-id="select"] input[type="checkbox"]')
    first = checks.first
    count = page.locator('.contract-selection-count')
    shown = int(page.locator('.contract-filter-count b').last.inner_text())
    assert shown > 1

    expect(select_all).to_have_attribute('type', 'checkbox')
    for box in (grid.locator('.ag-header-cell[col-id="select"] .ant-checkbox'), first):
        expect(box).to_be_visible()
        assert box.evaluate("""box => {
          const control = box.getBoundingClientRect();
          const cell = box.closest('[col-id="select"]').getBoundingClientRect();
          return control.width >= 10 && Math.abs(control.width - control.height) <= 1
            && control.left >= cell.left && control.right <= cell.right
            && control.top >= cell.top && control.bottom <= cell.bottom;
        }""")
    row = first.locator('xpath=ancestor::*[@role="row"]')
    background = row.evaluate('row => getComputedStyle(row).backgroundColor')
    cell = first.locator('xpath=ancestor::*[@role="gridcell"]')
    outside_input = cell.evaluate("""cell => {
      const box = cell.getBoundingClientRect(), input = cell.querySelector('input').getBoundingClientRect();
      return {cell: [box.width, box.height], input: [input.width, input.height], outside: box.left + 2 < input.left};
    }""")
    assert outside_input['outside'], outside_input
    cell.click(position={'x': 2, 'y': 2})
    expect(first).to_be_checked()
    expect(count).to_have_text('已勾选 1 行')
    expect(select_all).to_have_js_property('indeterminate', True)
    expect(row).not_to_have_css('background-color', background)
    expect(checks.nth(1)).not_to_be_checked()

    select_all.check()
    expect(count).to_have_text(f'已勾选 {shown} 行')
    expect(checks.nth(1)).to_be_checked()
    expect(grid.locator('.ag-row [col-id="select"] input:not(:checked)')).to_have_count(0)

    select_all.uncheck()
    expect(count).to_have_text('已勾选 0 行')
    expect(first).not_to_be_checked()
    expect(row).to_have_css('background-color', background)


def test_project_picker_archive_disclosure_keeps_filtered_select_all(server, browser_page, projects):
    archived = [p for p in projects if p['status'] == 'archived' and p['project_type'] != 'shell']
    if not archived:
        pytest.skip('此副本无归档候选，无法验证搜索后的归档全选')
    page, _ = browser_page
    open_page(page, server, 'contracts', '集采台账')
    picker = page.get_by_role('combobox', name='合同筛选项目')
    picker.click()
    popup = page.locator('.business-project-popup:visible')
    disclosure = popup.get_by_role('button', name=re.compile('归档项目'))
    expect(disclosure).to_have_attribute('aria-expanded', 'false')
    expect(disclosure).to_contain_text('已选 0')
    for _ in range(3):
        page.keyboard.press('Tab')
    expect(disclosure).to_be_focused()
    page.keyboard.press('Space')
    expect(disclosure).to_have_attribute('aria-expanded', 'true')
    page.keyboard.press('Escape')
    expect(picker).to_be_focused()
    picker.click()
    name = archived[0]['disp'].strip() or '未设置展示名'
    picker.fill(name)
    expect(popup.locator('.business-project-option').get_by_text(name, exact=True).first).to_be_visible()
    popup.get_by_role('button', name=re.compile(r'全\s*选')).click()
    picker.fill('')
    expect(disclosure).to_have_attribute('aria-expanded', 'false')
    expect(disclosure).to_contain_text(f'已选 {len(archived)}')


def test_project_filter_advance_empty_archive_after_number_edit(server, browser_page, api, projects, disposable):
    page, _ = browser_page
    project_by_key = {project['warehouse_name']: project for project in projects if project['warehouse_name'] and project['project_type'] != 'shell'}
    candidates = get(api, '/api/m11/list')['rows']
    row = next(row for row in candidates if row['project_key'] in project_by_key and (row['contract_no'] or row['material'])
               and row['tag'] == '纳入台账' and row['arch'] in ('', '未存档') and not row['arch_no'])
    project = project_by_key[row['project_key']]
    label = row['contract_no'] or row['material']
    writes = []

    def record_write(request):
        if request.url.endswith('/api/m11/fields'):
            writes.append(request.post_data_json)

    page.on('request', record_write)
    open_page(page, server, 'contracts', '集采台账')
    pick_option(page, '合同筛选项目', project['disp'])
    page.keyboard.press('Escape')
    page.get_by_label('合同存档筛选').click()
    page.get_by_title('未存档', exact=True).last.click()
    page.get_by_label('搜索', exact=True).fill(label)
    target = grid_row(page, '.contracts-grid', row['id'])
    expect(target).to_be_visible()
    expect(inline_trigger(target, label, '存档号')).to_have_text('')
    archive = open_inline(target, label, '存档号')
    expect(archive).to_have_value('')
    hint = archive.get_attribute('placeholder')
    assert hint
    archive.press('Enter')
    expect(archive).not_to_have_value('')
    assert archive.input_value() in hint
    assert not writes
    archive.fill('QA-123')
    target.get_by_role('button', name='推进存档').click()
    expect(target).not_to_be_visible()
    assert writes == [{'id': row['id'], 'fields': {'arch_no': 'QA-123'}}, {'id': row['id'], 'fields': {'arch': '资产处'}}]
    saved = get(api, '/api/m11/detail', id=row['id'])['data']
    assert (saved['arch'], saved['arch_no']) == ('资产处', 'QA-123')


def test_real_contract_field_bad_receipt_locks_until_readback(server,browser_page,api,disposable):
    page,_=browser_page;row,label=contract_sample(api);open_page(page,server,'contracts','集采台账')
    page.get_by_label('搜索',exact=True).fill(label)
    term=open_inline(page, label, '账期');writes=[]
    def damaged(route):
        response=route.fetch();assert response.ok and response.json()['ok'] is True
        writes.append(route.request.post_data);route.fulfill(response=response,body='{')
    page.route('**/api/m11/fields',damaged)
    value = '32天' if row['payment_term']=='31±0天' else '31天'
    term.fill(value);page.get_by_role('heading',name='集采台账',exact=True).click()
    trigger = inline_trigger(page, label, '账期')
    expect(page.get_by_role('alert').first).to_contain_text('待核实');expect(trigger).to_be_disabled();assert len(writes)==1
    cell = trigger.locator('xpath=ancestor::*[@role="gridcell"]')
    cell.get_by_role('button', name='取消', exact=True).click()
    expect(trigger).to_be_disabled()
    assert get(api,'/api/m11/detail',id=row['id'])['data']['payment_term']==value.replace('天','±0天')
    page.unroute('**/api/m11/fields');page.get_by_role('button',name='重读核对',exact=True).click()
    expect(trigger).to_be_enabled()
    expect(trigger).to_have_text(value.replace('天','±0天'))


def test_real_contract_inline_typing_and_readback_keep_next_input_stable(server,browser_page,api,disposable):
    page,_=browser_page;row,label=contract_sample(api);open_page(page,server,'contracts','集采台账')
    page.get_by_label('搜索',exact=True).fill(label)
    term = open_inline(page, label, '账期')
    value='32天' if row['payment_term']=='31±0天' else '31天'
    node=term.element_handle()
    for text in (value[:1],value[:2],value):
        term.fill(text)
        assert node.evaluate('e=>e.isConnected&&document.activeElement===e')
    pending=[]
    page.route('**/api/m11/fields',lambda route:pending.append(route))
    grid=page.locator('.contracts-grid');before=grid.bounding_box()
    with page.expect_request('**/api/m11/fields'):
        remark = open_inline(page, label, '备注')
        remark.fill('保留下一格输入')
    expect(page.locator('.contract-feedback')).to_have_count(0)
    expect(page.locator('.ant-message-notice')).to_have_count(0)
    current=grid.bounding_box()
    assert all(abs(current[key]-before[key])<1 for key in ('y','height'))
    next_node=remark.element_handle();route=pending.pop();response=route.fetch()
    assert response.ok and response.json()['ok'];route.fulfill(response=response)
    expect(inline_trigger(page, label, '账期')).to_have_text(value.replace('天','±0天'))
    expect(remark).to_have_value('保留下一格输入')
    assert next_node.evaluate('e=>e.isConnected&&document.activeElement===e')
    expect(page.locator('.ant-message-notice')).to_have_count(0)
    page.unroute('**/api/m11/fields')
    with page.expect_response(lambda response: response.url.endswith('/api/m11/fields') and response.ok) as saved:
        remark.press('Enter')
    assert saved.value.json()['ok']
    expect(inline_trigger(page, label, '备注')).to_have_text('保留下一格输入')
    assert get(api, '/api/m11/detail', id=row['id'])['data']['remark'].endswith('保留下一格输入')
    expect(page.locator('.ant-message-notice')).to_have_count(0)


def test_contract_known_field_failure_retries_or_discards_in_the_cell(server, browser_page, api, disposable):
    page, _ = browser_page
    row, label = contract_sample(api)
    open_page(page, server, 'contracts', '集采台账')
    page.get_by_label('搜索', exact=True).fill(label)
    term = open_inline(page, label, '账期')
    term.fill('无效账期')
    term.press('Enter')
    trigger = inline_trigger(page, label, '账期')
    cell = trigger.locator('xpath=ancestor::*[@role="gridcell"]')
    expect(cell.get_by_role('alert')).to_contain_text('非负整数')
    expect(cell.get_by_role('button', name='重试', exact=True)).to_be_enabled()
    assert get(api, '/api/m11/detail', id=row['id'])['data']['payment_term'] == row['payment_term']
    cell.get_by_role('button', name='取消', exact=True).click()
    expect(cell.get_by_role('alert')).to_have_count(0)
    expect(trigger).to_have_text(row['payment_term'] or '')

    def reject_once(route):
        route.fulfill(json={'ok': False, 'message': '本次登记未保存'})

    page.route('**/api/m11/fields', reject_once, times=1)
    term = open_inline(page, label, '账期')
    value = '30天' if row['payment_term'] != '30±0天' else '31天'
    term.fill(value)
    term.press('Enter')
    expect(cell.get_by_role('alert')).to_have_text('本次登记未保存')
    cell.get_by_role('button', name='重试', exact=True).click()
    expect(trigger).to_have_text(value.replace('天', '±0天'))
    detail = get(api, '/api/m11/detail', id=row['id'])['data']
    assert detail['payment_term'] == value.replace('天', '±0天')
    assert detail['payment_method'] == row['payment_method']
    methods = get(api, '/api/m11/list')['payment_methods']
    method = next(candidate for candidate in methods if candidate != row['payment_method'])
    with page.expect_response(lambda response: response.url.endswith('/api/m11/fields') and response.ok) as write:
        pick_option(page, f'{label} 合同付款方式', method)
    assert write.value.json()['ok']
    assert write.value.request.post_data_json['fields'] == {'payment_method': method}
    detail = get(api, '/api/m11/detail', id=row['id'])['data']
    assert detail['payment_term'] == value.replace('天', '±0天')
    assert detail['payment_method'] == method


def test_contract_failed_payment_method_can_be_replaced_in_place(server, browser_page, api, disposable):
    page, _ = browser_page
    row, label = contract_sample(api)
    methods = get(api, '/api/m11/list')['payment_methods']
    rejected, replacement = [method for method in methods if method != row['payment_method']][:2]
    open_page(page, server, 'contracts', '集采台账')
    page.get_by_label('搜索', exact=True).fill(label)
    control = page.get_by_role('combobox', name=f'{label} 合同付款方式', exact=True)
    cell = control.locator('xpath=ancestor::*[@role="gridcell"]')
    page.route('**/api/m11/fields', lambda route: route.fulfill(json={'ok': False, 'message': '本次方式未保存'}), times=1)
    pick_option(page, f'{label} 合同付款方式', rejected)
    expect(cell.get_by_role('alert')).to_have_text('本次方式未保存')
    control.click()
    expect(control).to_have_attribute('aria-expanded', 'true')
    expect(control).to_have_accessible_description('本次方式未保存')
    expect(page.get_by_role('alert').filter(has_text='本次方式未保存')).to_be_visible()
    with page.expect_response(lambda response: response.url.endswith('/api/m11/fields') and response.ok) as write:
        pick_popup_option(page, replacement)
    assert write.value.request.post_data_json['fields'] == {'payment_method': replacement}
    expect(cell.get_by_role('alert')).to_have_count(0)
    assert get(api, '/api/m11/detail', id=row['id'])['data']['payment_method'] == replacement


def test_contract_return_date_first_click_opens_native_calendar_and_saves_once(server, browser_page, api, disposable):
    page, _ = browser_page
    row, label = contract_sample(api)
    endpoint = '/api/m11/fields'
    assert api.post(endpoint, json={'id': row['id'], 'fields': {'ret_date': ''}}).json()['ok']
    open_page(page, server, 'contracts', '集采台账')
    page.get_by_label('搜索', exact=True).fill(label)
    trigger = inline_trigger(page, label, '寄回日期')
    heading = page.get_by_role('heading', name='集采台账', exact=True)
    writes = []
    page.on('request', lambda request: writes.append(request.post_data_json['fields']['ret_date'])
            if request.url.endswith(endpoint) else None)
    grid = page.locator('.contracts-grid')
    read_widths = "grid => [...grid.querySelectorAll('.ag-header-cell[col-id]')].map(c => c.offsetWidth)"
    expect(trigger).to_be_visible()
    before = grid.evaluate(read_widths)
    previous = ''
    for index in range(2):
        field = open_inline(page, label, '寄回日期')
        expect(field.and_(grid.locator('input:open'))).to_have_value(previous)
        assert grid.evaluate(read_widths) == before
        page.keyboard.press('Escape')
        heading.click()
        expect(trigger).to_be_visible()
        assert len(writes) == index
        assert get(api, '/api/m11/detail', id=row['id'])['data']['ret_date'] == previous

        field = open_inline(page, label, '寄回日期')
        expect(field.and_(grid.locator('input:open'))).to_have_value(previous)
        with page.expect_response(lambda response: response.url.endswith(endpoint) and response.ok):
            page.keyboard.press('ArrowRight')
        expect(trigger).to_be_visible()
        assert len(writes) == index + 1 and writes[-1] != previous
        previous = writes[-1]
        expect(trigger).to_have_text(previous)
        assert get(api, '/api/m11/detail', id=row['id'])['data']['ret_date'] == previous
        assert grid.evaluate(read_widths) == before
    expect(page.locator('.ant-message-notice')).to_have_count(0)


def test_contract_remark_still_opens_full_editor_with_double_click(server, browser_page, api):
    page, _ = browser_page
    _, label = contract_sample(api)
    open_page(page, server, 'contracts', '集采台账')
    page.get_by_label('搜索', exact=True).fill(label)
    inline_trigger(page, label, '备注').dblclick()
    expect(page.get_by_role('dialog', name='编辑合同备注').get_by_label('合同备注全文')).to_be_visible()
