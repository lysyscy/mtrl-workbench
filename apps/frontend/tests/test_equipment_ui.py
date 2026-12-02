"""Equipment ledger regressions against the registered real-copy preview."""
import re
from urllib.parse import urlparse
from uuid import uuid4
from zipfile import ZipFile

import pytest
from playwright.sync_api import expect

from live_data import get, open_page
from test_preview import browser_page as browser_page, server as server


def tab(page, name):
    return page.get_by_role('tab', name=name, exact=True)


def button(container, name):
    return container.get_by_role('button', name=name, exact=True)


def grid(portal, name):
    return portal.get_by_role('region', name=name, exact=True)


def row(grid_region, row_id):
    return grid_region.locator(f'[row-id="{row_id}"]')


def select_only(page, grid_region, field, header, value):
    expect(grid_region).to_have_attribute('aria-busy', 'false', timeout=30000)
    grid_region.locator(f'.ag-header-cell[col-id="{field}"] .ag-header-cell-filter-button').click()
    popup = page.get_by_role('group', name=header + '筛选', exact=True)
    expect(popup).to_be_visible()
    popup.get_by_label('搜索筛选候选', exact=True).fill(value)
    popup.get_by_text(value, exact=True).hover()
    button(popup, '仅筛选此项：' + value).click()
    expect(popup).to_be_hidden()


def distribution_rows(api):
    return get(api, '/api/m16/equipment', item_category='equipment')['items']


def rental_data(api, month):
    return get(api, '/api/m16/rental', month=month)


def open_rental(page, server, api):
    open_page(page, server, 'equipment', '设备台账')
    tab(page, '租赁表').click()
    month = page.get_by_label('租赁月份', exact=True).input_value()
    return month, rental_data(api, month)['projects']


def rental_rows(page, line_id):
    return row(grid(page, '月租赁明细'), line_id)


def request_path(request):
    return urlparse(request.url).path


def test_equipment_tabs_and_fixed_workbook_downloads(server, browser_page):
    page, _ = browser_page
    open_page(page, server, 'equipment', '设备台账', authenticated=False)
    expect(page.get_by_text('未登录，只读', exact=True)).to_be_visible()
    for name in ('设备分布', '租赁表', '盘点表'):
        expect(tab(page, name)).to_be_visible()
    expect(tab(page, '设备分布')).to_have_attribute('aria-selected', 'true')
    segments = page.get_by_role('tabpanel').get_by_role('radiogroup')
    for name in ('工机具分布', '调拨记录', '报废记录', '周转材料'):
        expect(segments.get_by_text(name, exact=True)).to_be_visible()

    for name, label in (
        ('设备分布', '导出分布 Excel'),
        ('租赁表', '导出租赁 Excel'),
        ('盘点表', '导出盘点 Excel'),
    ):
        tab(page, name).click()
        expect(tab(page, name)).to_have_attribute('aria-selected', 'true')
        for role in ('button', 'tab'):
            expect(page.get_by_role(role, name=re.compile('对账'))).to_have_count(0)
        export = button(page.get_by_role('tabpanel'), label)
        expect(export).to_be_visible()
        expect(export).to_be_enabled(timeout=30000)
        filename = {
            '设备分布': '设备分布总表.xlsx',
            '盘点表': '流动资产盘点表.xlsx',
        }.get(name)
        if name == '租赁表':
            month = page.get_by_label('租赁月份', exact=True).input_value()
            filename = f'{month}分公司租赁费.xlsx'
        with page.expect_download(timeout=60000) as event:
            export.click()
        download = event.value
        assert download.suggested_filename == filename
        with ZipFile(download.path()) as workbook:
            assert 'xl/workbook.xml' in workbook.namelist()


def test_equipment_header_filter_is_local_and_excludes_hidden_selection(server, browser_page, api):
    page, _ = browser_page
    items = distribution_rows(api)
    assert len(items) >= 2, '真实副本至少需要两台在账工机具'
    selected, other = items[:2]
    open_page(page, server, 'equipment', '设备台账')
    distribution = grid(page, '工机具分布')
    codes = distribution.locator('[row-id] [col-id="code"]')
    expect(row(distribution, selected['id']).locator('[col-id="code"]')).to_have_text(selected['code'])
    expect(row(distribution, other['id']).locator('[col-id="code"]')).to_have_text(other['code'])
    requests = []
    page.on('request', lambda request: requests.append(request.url)
            if request_path(request) == '/api/m16/equipment' else None)

    select_only(page, distribution, 'code', '工机具编号', selected['code'])
    expect(codes).to_have_text([selected['code']])
    row(distribution, selected['id']).get_by_role('checkbox').click()
    expect(button(page, '批量调拨 (1)')).to_be_enabled()

    select_only(page, distribution, 'code', '工机具编号', other['code'])
    expect(codes).to_have_text([other['code']])
    expect(row(distribution, selected['id'])).to_have_count(0)
    expect(button(page, '批量调拨')).to_be_disabled()
    assert not requests


def test_equipment_inventory_link_locates_distribution_row(server, browser_page, api):
    page, _ = browser_page
    for category in ('tool', 'turnover'):
        items = get(api, '/api/m16/inventory', category=category)['items']
        sample = max((item for item in items if item['linked_equipment_ids']),
                     key=lambda item: item['linked_equipment_ids'][0], default=None)
        if sample:
            break
    else:
        pytest.skip('真实副本的两类盘点表均无关联设备')

    label = '在用工具' if category == 'tool' else '周转材料'
    equipment_id = sample['linked_equipment_ids'][0]
    equipment_code = sample['linked_equipment_codes'][0]
    item = get(api, f'/api/m16/equipment/{equipment_id}')['equipment']
    open_page(page, server, 'equipment', '设备台账')
    tab(page, '盘点表').click()
    page.get_by_role('tabpanel').get_by_role('radiogroup').get_by_text(label, exact=True).click()
    inventory = grid(page, label + '盘点表')
    select_only(page, inventory, 'name', '名称', sample['name'])
    button(row(inventory, sample['id']), sample['name']).click()

    expect(tab(page, '设备分布')).to_have_attribute('aria-selected', 'true')
    distribution = grid(page, '周转材料' if item['item_category'] == 'turnover' else '工机具分布')
    code = row(distribution, equipment_id).locator('[col-id="code"]')
    expect(code).to_have_text(equipment_code, timeout=30000)
    expect(code).to_be_in_viewport()


def test_equipment_distribution_more_locates_rental(server, browser_page, api, disposable):
    page, _ = browser_page
    items = distribution_rows(api)
    assert items, '真实副本没有在账工机具'
    open_page(page, server, 'equipment', '设备台账')
    month = page.evaluate("""() => {
      const today = new Date();
      return today.getFullYear() + '-' + String(today.getMonth() + 1).padStart(2, '0');
    }""")
    projects = rental_data(api, month)['projects']
    equipment_by_id = {item['id']: item for item in items}
    target = next((line for project in reversed(projects) for line in reversed(project['lines'])
                   if line['equipment_id'] in equipment_by_id), None)
    sample = equipment_by_id[target['equipment_id']] if target else items[0]
    distribution = grid(page, '工机具分布')
    select_only(page, distribution, 'code', '工机具编号', sample['code'])
    button(row(distribution, sample['id']), '更多').click()
    page.get_by_role('menuitem', name='去租赁表', exact=True).click()
    expect(tab(page, '租赁表')).to_have_attribute('aria-selected', 'true')
    expect(page.get_by_label('租赁月份', exact=True)).to_have_value(month)

    if target:
        expect(rental_rows(page, target['id']).locator('[col-id="name"]')).to_be_in_viewport(timeout=30000)
        return
    project = next((group for group in projects if (
        group['project_id'] == sample['current_project_id'] if sample['current_project_id'] is not None
        else group['project_name'] == sample['current_project']
    )), None)
    if project:
        heading = grid(page, '月租赁明细').get_by_role('heading', name=project['project_name'], exact=True)
        expect(heading).to_be_in_viewport()
    else:
        expect(page.get_by_role('status').filter(has_text='本月租赁表未找到对应设备或项目。')).to_be_visible()


def test_equipment_dialogs_close_without_writes(server, browser_page, api):
    page, _ = browser_page
    items = distribution_rows(api)
    assert items, '真实副本没有在账工机具'
    sample = items[0]
    open_page(page, server, 'equipment', '设备台账')
    distribution = grid(page, '工机具分布')
    select_only(page, distribution, 'code', '工机具编号', sample['code'])
    equipment = row(distribution, sample['id'])
    writes = []
    page.on('request', lambda request: writes.append(request.url)
            if request.method in {'POST', 'PATCH', 'PUT', 'DELETE'} and request_path(request).startswith('/api/m16/')
            else None)

    button(equipment, '调拨').click()
    transfer = page.get_by_role('dialog', name='设备调拨', exact=True)
    selected = grid(grid(transfer, '已选设备'), '调出设备')
    expect(row(selected, sample['id']).locator('[col-id="code"]')).to_have_text(sample['code'])
    expect(selected.get_by_role('textbox')).to_have_count(0)
    expect(transfer.get_by_label('调入项目系统项目', exact=True)).to_be_visible()
    expect(transfer.get_by_label('调入项目非系统项目', exact=True)).to_be_visible()
    expect(transfer.get_by_label('调拨日期', exact=True)).to_be_visible()
    transfer.get_by_label('调拨备注', exact=True).fill('测试关闭前保留输入')
    button(transfer, '关闭弹窗').click()
    discard = page.get_by_role('dialog', name='放弃未保存的修改？', exact=True)
    expect(discard).to_be_visible()
    button(discard, '放弃并关闭').click()
    expect(page.get_by_role('dialog')).to_have_count(0)

    button(equipment, '报废').click()
    scrap = page.get_by_role('dialog', name='登记报废', exact=True)
    expect(scrap.get_by_label('报废日期', exact=True)).to_be_visible()
    expect(scrap.get_by_label('报废原因', exact=True)).to_be_editable()
    button(scrap, '关闭弹窗').click()
    expect(page.get_by_role('dialog')).to_have_count(0)

    button(page, '非系统项目维护').click()
    locations = page.get_by_role('dialog', name='非系统项目维护', exact=True)
    expect(locations.locator('.wb-native-table').get_by_role('columnheader')).to_have_text(
        ['非系统项目名称', '默认归属系统项目', '状态', '操作']
    )
    button(locations, '关闭弹窗').click()
    expect(page.get_by_role('dialog')).to_have_count(0)

    button(equipment, '更多').click()
    page.get_by_role('menuitem', name='i8 同步与来源', exact=True).click()
    sync = page.get_by_role('dialog', name='i8 同步与来源', exact=True)
    expect(sync.get_by_text('历史接续来源', exact=True)).to_be_visible()
    button(sync, '关闭弹窗').click()
    expect(page.get_by_role('dialog')).to_have_count(0)
    assert not writes


def test_multi_unit_equipment_preview_uses_post_without_saving(server, browser_page):
    page, _ = browser_page
    open_page(page, server, 'equipment', '设备台账')
    page.get_by_role('button', name='新增设备', exact=True).click()
    dialog = page.get_by_role('dialog', name='新增设备', exact=True)
    name = '核验编号' + uuid4().hex[:8]
    dialog.get_by_label('数量', exact=True).fill('2')

    def preview_response(response):
        request = response.request
        return (request_path(request) == '/api/m16/equipment/preview' and request.method == 'POST'
                and request.post_data_json['quantity'] == '2')

    with page.expect_response(preview_response) as received:
        dialog.get_by_label('名称', exact=True).fill(name)
    response = received.value
    assert response.ok
    codes = response.json()['codes']
    assert len(set(codes)) == len(codes) == 2
    assert all(code.startswith(name + '-') for code in codes)
    expect(dialog.locator('.equipment-preview')).to_contain_text('、'.join(codes))


def read_rental_note(api, month, line_id):
    return next(line['distribution_note'] for group in rental_data(api, month)['projects']
                for line in group['lines'] if line['id'] == line_id)


def test_equipment_rental_validates_cancels_and_saves_on_blur(server, browser_page, api, disposable):
    page, _ = browser_page
    month, projects = open_rental(page, server, api)
    assert any(group['lines'] for group in projects), '真实副本当前月没有租赁明细'
    line = next(line for group in projects for line in group['lines'])
    line_id, original = line['id'], line['distribution_note']
    path = f'/api/m16/rental/lines/{line_id}'
    selected = rental_rows(page, line_id)
    price = selected.get_by_label(line['name'] + ' 租赁单价', exact=True)
    note = selected.get_by_label(line['name'] + ' 分布', exact=True)
    error = selected.get_by_role('alert').filter(has_text='最多两位小数')
    writes = []
    page.on('request', lambda request: writes.append(request_path(request))
            if request.method == 'PATCH' and request_path(request).startswith('/api/m16/rental/lines/')
            else None)

    expect(price).to_be_editable(timeout=30000)
    old_price = price.input_value()
    price.click()
    price.fill('1.001')
    price.blur()
    expect(error).to_be_visible()
    expect(price).to_have_value('1.001')
    button(error, '取消修改').click()
    expect(error).to_have_count(0)
    expect(price).to_have_value(old_price)
    assert not writes

    marker = 'QA-' + uuid4().hex
    try:
        expect(note).to_have_value(original or '')
        note.click()
        note.fill(marker)
        with page.expect_response(lambda response: response.request.method == 'PATCH'
                                  and request_path(response.request) == path) as saved:
            note.blur()
        assert saved.value.ok
        assert saved.value.request.post_data_json == {'distribution_note': marker}
        assert saved.value.json()['distribution_note'] == marker
        expect(note).to_be_editable()
        assert writes == [path]
        assert read_rental_note(api, month, line_id) == marker

        page.reload()
        tab(page, '租赁表').click()
        expect(page.get_by_label('租赁月份', exact=True)).to_have_value(month)
        expect(note).to_have_value(marker, timeout=30000)
    finally:
        if read_rental_note(api, month, line_id) != original:
            restored = api.patch(path, json={'distribution_note': original})
            restored.raise_for_status()
            assert read_rental_note(api, month, line_id) == original


def project_order(groups):
    return [{key: group[key] for key in ('project_id', 'project_name')} for group in groups]


def test_equipment_rental_drags_and_persists_project_order(server, browser_page, api, disposable):
    page, _ = browser_page
    month, groups = open_rental(page, server, api)
    original = project_order(groups)
    if len(original) < 2:
        pytest.skip('真实副本当前月少于两个租赁项目')
    reordered = [original[1], original[0], *original[2:]]
    path = '/api/m16/rental/reorder-projects'
    pills = page.get_by_role('navigation', name='项目快速导航', exact=True).get_by_role('button')
    expect(pills).to_have_count(len(original))
    first, second = pills.nth(0), pills.nth(1)
    expect(first).to_have_attribute('draggable', 'true')
    expect(second).to_have_attribute('draggable', 'true')
    first_anchor, second_anchor = first.get_attribute('aria-controls'), second.get_attribute('aria-controls')
    assert first_anchor and second_anchor and first_anchor != second_anchor
    bounds = second.bounding_box()
    assert bounds
    drag = {
        'dataTransfer': page.evaluate_handle('new DataTransfer()'),
        'clientX': bounds['x'] + bounds['width'] * 0.75,
    }

    try:
        with page.expect_response(lambda response: response.request.method == 'PUT'
                                  and request_path(response.request) == path) as saved:
            first.dispatch_event('dragstart', drag)
            second.dispatch_event('dragover', drag)
            second.dispatch_event('drop', drag)
        assert saved.value.ok
        assert saved.value.request.post_data_json == {'month': month, 'projects': reordered}
        expect(first).to_have_attribute('aria-controls', second_anchor)
        expect(second).to_have_attribute('aria-controls', first_anchor)
        assert project_order(rental_data(api, month)['projects']) == reordered
    finally:
        if project_order(rental_data(api, month)['projects']) != original:
            restored = api.put(path, json={'month': month, 'projects': original})
            restored.raise_for_status()
            assert project_order(rental_data(api, month)['projects']) == original


def test_equipment_rental_wheel_scrolls_over_project_grid(server, browser_page, api):
    page, _ = browser_page
    open_rental(page, server, api)
    scroll = page.get_by_role('region', name='月租赁明细', exact=True)
    first_cell = scroll.locator('.equipment-project .ag-row[row-id] .ag-cell').first
    expect(first_cell).to_be_visible(timeout=30000)
    scrollable = scroll.evaluate('el => el.scrollHeight > el.clientHeight + 20')
    if not scrollable:
        pytest.skip('真实副本当前月租赁表不足一屏，无需滚动')
    bounds = first_cell.bounding_box()
    assert bounds
    before = scroll.evaluate('el => el.scrollTop')
    page.mouse.move(bounds['x'] + bounds['width'] / 2, bounds['y'] + bounds['height'] / 2)
    page.mouse.wheel(0, 400)
    page.wait_for_function(
        '([el, start]) => el.scrollTop > start + 50',
        arg=[scroll.element_handle(), before],
        timeout=5000,
    )
    after_down = scroll.evaluate('el => el.scrollTop')
    assert after_down > before + 50
    page.mouse.wheel(0, -400)
    page.wait_for_function(
        '([el, peak]) => el.scrollTop < peak - 50',
        arg=[scroll.element_handle(), after_down],
        timeout=5000,
    )
