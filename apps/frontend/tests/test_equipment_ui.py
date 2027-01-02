"""Equipment ledger regressions against the registered real-copy preview."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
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


def rental_queue(page):
    queue = page.get_by_role('complementary', name='项目队列', exact=True)
    if not queue.is_visible():
        page.get_by_role('button', name=re.compile(r'^切换项目（')).click()
        queue = page.get_by_role('dialog', name='切换项目', exact=True)
    return queue


def select_rental_project(page, name):
    expect(grid(page, '月租赁明细')).to_be_visible(timeout=30000)
    queue = rental_queue(page)
    search = queue.get_by_label('搜索项目', exact=True)
    search.fill(name)
    queue.get_by_role('button').filter(has=page.get_by_text(name, exact=True)).first.click()
    if search.is_visible():
        search.fill('')
    expect(grid(page, '月租赁明细').get_by_role('heading', name=name, exact=True)).to_be_visible()


def writable_project_samples(groups):
    names = Counter(group['project_name'] for group in groups)
    return (group for group in groups if group['lines'] and names[group['project_name']] == 1)


def select_rental_project_for_write(page, project):
    name = project['project_name']
    select_rental_project(page, name)
    table = grid(grid(page, '月租赁明细'), name + '租赁明细')
    expect(table).to_have_attribute('aria-busy', 'false', timeout=30000)
    expect(row(table, project['lines'][0]['id'])).to_be_visible(timeout=30000)


def request_path(request):
    return urlparse(request.url).path


def test_equipment_tabs_and_fixed_workbook_downloads(server, browser_page, api):
    page, _ = browser_page
    open_page(page, server, 'equipment', '设备台账', authenticated=False)
    expect(page.get_by_text('未登录，只读', exact=True)).to_be_visible()
    for name in ('设备分布', '租赁表', '盘点表'):
        expect(tab(page, name)).to_be_visible()
    expect(tab(page, '设备分布')).to_have_attribute('aria-selected', 'true')
    segments = page.get_by_role('tabpanel').get_by_role('radiogroup')
    for name in ('工机具分布', '周转材料', '调拨记录', '报废记录'):
        expect(segments.get_by_text(name, exact=True)).to_be_visible()
    equipment = grid(page, '工机具分布')
    expect(equipment).to_have_attribute('aria-busy', 'false', timeout=30000)
    expect(equipment.get_by_role('columnheader', name='数量', exact=True)).to_have_count(0)
    segments.get_by_text('周转材料', exact=True).click()
    expect(grid(page, '周转材料').get_by_role('columnheader', name='数量', exact=True)).to_be_visible()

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
        filename = {
            '设备分布': '设备分布总表.xlsx',
            '盘点表': '流动资产盘点表.xlsx',
        }.get(name)
        if name == '租赁表':
            month_input = page.get_by_label('租赁月份', exact=True)
            month = month_input.input_value()
            rental = rental_data(api, month)
            if not rental['month_exists']:
                latest = rental.get('latest_month')
                assert latest, '真实副本至少需要一个已开账的租赁月份'
                month_input.fill(latest)
                month_input.press('Enter')
                expect(month_input).to_have_value(latest)
                month = latest
            filename = f'{month}分公司租赁费.xlsx'
        expect(export).to_be_enabled(timeout=30000)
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
    selected, other = items[-2:]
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
    expect(page.get_by_role('button', name=re.compile(r'^批量调拨'))).to_have_count(0)
    assert not requests


def test_equipment_distribution_inspector_autosave(server, browser_page, api, disposable):
    page, _ = browser_page
    sample = distribution_rows(api)[0]
    open_page(page, server, 'equipment', '设备台账')
    rail = page.get_by_role('navigation', name='分布范围')
    expect(rail.get_by_text('待核 / 待同步', exact=True)).to_be_visible()
    search = page.get_by_label('搜索设备或项目', exact=True)
    expect(search).to_be_visible()
    search.focus()
    expect(search).to_be_focused()
    search.fill(sample['code'])
    distribution = grid(page, '工机具分布')
    expect(distribution.get_by_role('grid', name='工机具分布', exact=True)).to_be_visible()
    equipment = row(distribution, sample['id'])
    equipment.locator('[col-id="code"]').click()
    inspector = page.get_by_role('complementary', name='设备详情')
    expect(inspector.get_by_text(sample['code'], exact=True)).to_be_visible()
    expect(button(page, '清空勾选')).to_have_count(0)
    equipment.get_by_role('checkbox').click()
    expect(button(page, '批量调拨 (1)')).to_be_enabled()
    button(page, '清空勾选').click()
    expect(button(page, '批量调拨 (1)')).to_have_count(0)
    remark = inspector.get_by_label('备注', exact=True)
    remark.fill('弃稿')
    remark.press('Escape')
    expect(remark).to_have_value(sample['remark'] or '')
    path = f"/api/m16/equipment/{sample['id']}"
    value = '自动保存验证' + uuid4().hex
    remark.fill(value)
    with page.expect_response(lambda response: request_path(response) == path and response.request.method == 'PATCH') as saved:
        remark.blur()
    assert saved.value.ok
    assert saved.value.request.post_data_json == {'remark': value}
    expect(inspector.locator('header [role=status]')).to_have_count(0)
    expect(remark).to_have_value(value)
    assert get(api, path)['equipment']['remark'] == value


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
    match = next(((line, key) for project in reversed(projects) for line in reversed(project['lines'])
                  for key in line['equipment_ids'] if key in equipment_by_id), None)
    target, key = match if match else (None, items[0]['id'])
    sample = equipment_by_id[key]
    distribution = grid(page, '工机具分布')
    select_only(page, distribution, 'code', '工机具编号', sample['code'])
    button(row(distribution, sample['id']), '更多').click()
    page.get_by_role('menuitem', name='去租赁表', exact=True).click()
    expect(tab(page, '租赁表')).to_have_attribute('aria-selected', 'true')
    expect(page.get_by_label('租赁月份', exact=True)).to_have_value(month)

    if target:
        project = next(group for group in projects if target in group['lines'])
        expect(grid(page, '月租赁明细').get_by_role('heading', name=project['project_name'], exact=True)).to_be_visible()
        expect(rental_rows(page, target['id']).locator('[col-id="name"]')).to_be_in_viewport(timeout=30000)
        expect(grid(page, '月租赁明细').locator('.business-grid')).to_have_count(1)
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


def test_grouped_rental_round_trip_highlights_each_distribution_unit(server, browser_page, api):
    page, _ = browser_page
    _, projects = open_rental(page, server, api)
    project, line = max(
        ((group, row) for group in projects for row in group['lines']
         if len(row['equipment_ids']) > 1 and row['category_label'] != '周转材料'),
        key=lambda match: len(match[1]['equipment_ids']),
    )
    ids = set(line['equipment_ids'])
    items = {item['id']: item for item in distribution_rows(api)}
    first, second, *_ = line['equipment_ids']
    tab(page, '设备分布').click()
    distribution = grid(page, '工机具分布')
    select_only(page, distribution, 'code', '工机具编号', items[second]['code'])
    button(row(distribution, second), '更多').click()
    page.get_by_role('menuitem', name='去租赁表', exact=True).click()
    rental = grid(page, '月租赁明细')
    expect(rental.get_by_role('heading', name=project['project_name'], exact=True)).to_be_visible()
    source = rental_rows(page, line['id'])
    expect(source.locator('[col-id="quantity"]')).to_have_text(str(len(ids)))
    button(source, line['name']).click()
    expect(tab(page, '设备分布')).to_have_attribute('aria-selected', 'true')
    expect(row(distribution, first).locator('[col-id="code"]')).to_be_in_viewport(timeout=30000)
    highlights = distribution.locator('.equipment-linked-row')
    expect(highlights.first).to_be_visible()
    rendered = set(highlights.evaluate_all('rows => rows.map(row => Number(row.getAttribute("row-id")))'))
    if rendered != ids:
        bounds = distribution.bounding_box()
        assert bounds
        page.mouse.move(bounds['x'] + bounds['width'] / 2, bounds['y'] + bounds['height'] / 2)
        page.mouse.wheel(0, bounds['height'] / 2)
        last = line['equipment_ids'][-1]
        expect(distribution.locator(f'.equipment-linked-row[row-id="{last}"]')).to_be_attached()
        rendered.update(highlights.evaluate_all('rows => rows.map(row => Number(row.getAttribute("row-id")))'))
    assert rendered == ids
    select_only(page, distribution, 'code', '工机具编号', items[second]['code'])
    button(row(distribution, second), '更多').click()
    page.get_by_role('menuitem', name='去租赁表', exact=True).click()
    expect(source.locator('[col-id="name"]')).to_be_in_viewport(timeout=30000)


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

    button(equipment, '更多').click()
    for label in ('调拨记录', '去租赁表', 'i8 同步与来源', '登记报废'):
        expect(page.get_by_role('menuitem', name=label, exact=True)).to_be_visible()
    page.get_by_role('menuitem', name='登记报废', exact=True).click()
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
    project = next((group for group in writable_project_samples(projects)
                    if group['lines'][0]['pending_action_type'] == 'none'), None)
    if project is None:
        pytest.skip('真实副本当前月没有可唯一定位且首行无需待定决议的项目')
    line = project['lines'][0]
    quantity_editable = line['category_label'] == '周转材料' or not line['equipment_ids']
    select_rental_project_for_write(page, project)
    line_id, original = line['id'], line['distribution_note']
    path = f'/api/m16/rental/lines/{line_id}'
    selected = rental_rows(page, line_id)
    note = selected.get_by_label(line['name'] + ' 分布', exact=True)
    writes = []
    page.on('request', lambda request: writes.append(request_path(request))
            if request.method == 'PATCH' and request_path(request).startswith('/api/m16/rental/lines/')
            else None)

    note_entry = button(selected, '编辑' + line['name'] + ' 分布')
    numeric_cells = selected.locator('[col-id="quantity"], [col-id="unit_price"]')
    expect(numeric_cells).to_have_count(2, timeout=30000)
    expect(numeric_cells.locator('button')).to_have_count(2 if quantity_editable else 1)
    expect(grid(page, '月租赁明细').locator('.business-grid :is(input, select)')).to_have_count(0)
    adjust = selected.locator('[col-id="quantity"] button' if quantity_editable else '[col-id="unit_price"] button')
    expect(adjust).to_have_count(1)
    expect(adjust).to_be_in_viewport(ratio=1)
    bounds = selected.bounding_box()
    button_bounds = adjust.bounding_box()
    assert bounds is not None
    assert button_bounds is not None
    assert bounds['y'] <= button_bounds['y']
    assert button_bounds['y'] + button_bounds['height'] <= bounds['y'] + bounds['height']
    adjust.click()
    dialog = page.get_by_role('dialog', name='调整单行数量与单价' if quantity_editable else '调整单行单价', exact=True)
    quantity = dialog.get_by_label('数量', exact=True)
    price = dialog.get_by_label('自定长期单价', exact=True)
    if quantity_editable:
        expect(quantity).to_be_editable()
        quantity.fill('0' + quantity.input_value())
    else:
        expect(quantity).not_to_be_editable()
    expect(price).to_be_editable()
    expect(button(dialog, '保存')).to_be_disabled()
    price.fill('1.001')
    button(dialog, '保存').click()
    expect(dialog.get_by_role('alert').filter(has_text='最多两位小数')).to_be_visible()
    expect(price).to_have_value('1.001')
    button(dialog, '关闭弹窗').click()
    discard = page.get_by_role('dialog', name='放弃未保存的修改？', exact=True)
    button(discard, '放弃并关闭').click()
    expect(discard).to_be_hidden()
    expect(adjust).to_be_visible()
    assert not writes
    select_rental_project_for_write(page, project)

    marker = 'QA-' + uuid4().hex
    try:
        note_entry.click()
        expect(note).to_have_value(original or '')
        note.fill(marker)
        with page.expect_response(lambda response: response.request.method == 'PATCH'
                                  and request_path(response.request) == path) as saved:
            note.blur()
        assert saved.value.ok
        assert saved.value.request.post_data_json == {'distribution_note': marker}
        assert saved.value.json()['distribution_note'] == marker
        expect(note_entry).to_have_text(marker)
        assert writes == [path]
        assert read_rental_note(api, month, line_id) == marker

        page.reload()
        tab(page, '租赁表').click()
        expect(page.get_by_label('租赁月份', exact=True)).to_have_value(month)
        select_rental_project_for_write(page, project)
        expect(note_entry).to_have_text(marker, timeout=30000)
    finally:
        if read_rental_note(api, month, line_id) != original:
            restored = api.patch(path, json={'distribution_note': original})
            restored.raise_for_status()
        assert read_rental_note(api, month, line_id) == original


def test_turnover_rental_quantity_remains_editable(server, browser_page, api):
    page, _ = browser_page
    _, projects = open_rental(page, server, api)
    group, line = next((group, row) for group in projects for row in group['lines']
                       if row['category_label'] == '周转材料' and row['pending_action_type'] == 'none')
    select_rental_project_for_write(page, group)
    selected = rental_rows(page, line['id'])
    button(selected, '编辑' + line['name'] + ' 本月计租').click()
    selected.locator('[col-id="quantity"] button').click()
    dialog = page.get_by_role('dialog', name='调整单行数量与单价', exact=True)
    expect(dialog.get_by_label('数量', exact=True)).to_be_editable()


PROJECT_ADJUSTMENT = '/api/m16/rental/project-adjustment'


def read_rental_project(api, month, project):
    return next(group for group in rental_data(api, month)['projects']
                if (group['project_id'], group['project_name']) == (project['project_id'], project['project_name']))


def monthly_menu(page, choice):
    button(grid(page, '月租赁明细'), '本月调整').click()
    page.get_by_role('menuitem', name=choice, exact=True).click()


def is_project_adjustment(response):
    return response.request.method == 'POST' and request_path(response.request) == PROJECT_ADJUSTMENT


def rental_values(project):
    return {
        line['id']: (line['billing_status'], line['monthly_discount_rate'], line['unit_price'], line['amount'])
        for line in project['lines']
    }


def rental_price_matches_baseline(line):
    cents = Decimal('0.01')
    base = line['custom_unit_price']
    original = line['original_value']
    price = Decimal(base) if base is not None else (
        (Decimal(original) * Decimal('0.05')).quantize(cents, rounding=ROUND_HALF_UP) if original is not None else None
    )
    amount = (price * Decimal(line['quantity'])).quantize(cents, rounding=ROUND_HALF_UP) if (
        price is not None and line['billing_status'] == 'normal'
    ) else None
    return (price, amount) == tuple(Decimal(line[key]) if line[key] is not None else None for key in ('unit_price', 'amount'))


def test_equipment_project_discount_and_restore_exact_subtotal(server, browser_page, api, disposable):
    page, _ = browser_page
    month, groups = open_rental(page, server, api)
    cents = Decimal('0.01')
    rate = Decimal('0.8')
    sample = next((
        (group, line, price)
        for group in writable_project_samples(groups)
        if Decimal(group['subtotal'] or '0') > 0 and all(
            row['monthly_discount_rate'] is None and rental_price_matches_baseline(row) for row in group['lines']
        )
        for line in group['lines']
        if line['billing_status'] == 'normal' and line['amount'] is not None and line['unit_price'] is not None
        and (price := (Decimal(line['unit_price']) * rate).quantize(cents, rounding=ROUND_HALF_UP)) < Decimal(line['unit_price'])
        and (price * Decimal(line['quantity'])).quantize(cents, rounding=ROUND_HALF_UP) < Decimal(line['amount'])
    ), None)
    if sample is None:
        pytest.skip('真实副本当前月没有采用原价的正额项目')
    project, changed_line, expected_price = sample
    select_rental_project_for_write(page, project)
    target = {'month': month, 'project_id': project['project_id'], 'project_name': project['project_name']}
    restore = target | {'action': 'set_discount', 'discount_rate': None}
    before = rental_values(project)
    summary = grid(page, '月租赁明细').locator('.equipment-project-summary strong')
    price = rental_rows(page, changed_line['id']).locator('[col-id="unit_price"]')

    try:
        monthly_menu(page, '本月按比例打折')
        dialog = page.get_by_role('dialog', name='本项目本月按比例打折', exact=True)
        dialog.get_by_label('折扣比例', exact=True).fill('0.8')
        with page.expect_response(is_project_adjustment) as saved:
            button(dialog, '保存').click()
        assert saved.value.ok
        assert saved.value.request.post_data_json == target | {'action': 'set_discount', 'discount_rate': '0.8'}
        discounted = read_rental_project(api, month, project)
        line = next(line for line in discounted['lines'] if line['id'] == changed_line['id'])
        assert Decimal(line['unit_price']) == expected_price
        assert line['custom_unit_price'] == changed_line['custom_unit_price']
        assert Decimal(discounted['subtotal']) < Decimal(project['subtotal'])
        if price.is_visible():
            expect(price).to_have_text(f'{expected_price:,.2f}')
        expect(summary).to_have_text(f"{Decimal(discounted['subtotal']):,.2f} 元")

        with page.expect_response(is_project_adjustment) as restored:
            monthly_menu(page, '恢复原价')
        assert restored.value.ok
        assert restored.value.request.post_data_json == restore
        expect(summary).to_have_text(f"{Decimal(project['subtotal']):,.2f} 元")
        assert rental_values(read_rental_project(api, month, project)) == before
    finally:
        current = read_rental_project(api, month, project)
        if any(line['monthly_discount_rate'] is not None for line in current['lines']):
            api.post(PROJECT_ADJUSTMENT, json=restore).raise_for_status()
        assert rental_values(read_rental_project(api, month, project)) == before


def test_equipment_project_skip_and_restore_this_month(server, browser_page, api, disposable):
    page, _ = browser_page
    month, groups = open_rental(page, server, api)
    chargeable = {None}
    for category in ('equipment', 'turnover'):
        chargeable.update(item['id'] for item in get(api, '/api/m16/equipment', item_category=category)['items']
                          if item['in_rental'] == 'yes')
    project = next((group for group in writable_project_samples(groups) if group['subtotal'] is not None
                    and all(line['billing_status'] != 'skip_month' for line in group['lines'])
                    and all(line['equipment_id'] in chargeable and line['pending_action_type'] != 'new_purchase_start'
                            and line['monthly_discount_rate'] is None and rental_price_matches_baseline(line)
                            for line in group['lines'] if line['billing_status'] == 'normal')), None)
    if project is None:
        pytest.skip('真实副本当前月没有可完整暂停并恢复的项目')
    select_rental_project_for_write(page, project)
    target = {'month': month, 'project_id': project['project_id'], 'project_name': project['project_name']}
    restore = target | {'action': 'restore_billing'}
    before = rental_values(project)
    summary = grid(page, '月租赁明细').locator('.equipment-project-summary strong')

    def current_values():
        return rental_values(read_rental_project(api, month, project))

    try:
        monthly_menu(page, '本月不计租')
        dialog = page.get_by_role('dialog', name='本项目本月不计租', exact=True)
        with page.expect_response(is_project_adjustment) as skipped:
            button(dialog, '确认本月不计租').click()
        assert skipped.value.ok
        assert skipped.value.request.post_data_json == target | {'action': 'skip_month'}
        assert current_values() == {
            key: ('skip_month', rate, price, None) if status == 'normal' else (status, rate, price, amount)
            for key, (status, rate, price, amount) in before.items()
        }
        expect(summary).to_have_text('未计租')

        with page.expect_response(is_project_adjustment) as restored:
            monthly_menu(page, '恢复本月计租')
        assert restored.value.ok
        assert restored.value.request.post_data_json == restore
        expect(summary).to_have_text(f"{Decimal(project['subtotal']):,.2f} 元")
        assert current_values() == before
    finally:
        if current_values() != before:
            api.post(PROJECT_ADJUSTMENT, json=restore).raise_for_status()
        assert current_values() == before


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
    expect(grid(page, '月租赁明细')).to_be_visible(timeout=30000)
    queue = rental_queue(page)
    queue.get_by_text('调整顺序', exact=True).click()
    items = queue.get_by_role('navigation', name='项目导出顺序', exact=True).get_by_role('button')
    expect(items).to_have_count(len(original))
    first, second = items.nth(0), items.nth(1)
    expect(first.get_by_text(original[0]['project_name'], exact=True)).to_be_visible()
    expect(second.get_by_text(original[1]['project_name'], exact=True)).to_be_visible()
    expect(first).to_have_attribute('draggable', 'true')
    expect(second).to_have_attribute('draggable', 'true')
    bounds = second.bounding_box()
    assert bounds
    drag = {
        'dataTransfer': page.evaluate_handle('new DataTransfer()'),
        'clientX': bounds['x'] + bounds['width'] / 2,
        'clientY': bounds['y'] + bounds['height'] * 0.75,
    }

    try:
        with page.expect_response(lambda response: response.request.method == 'PUT'
                                  and request_path(response.request) == path) as saved:
            first.dispatch_event('dragstart', drag)
            second.dispatch_event('dragover', drag)
            second.dispatch_event('drop', drag)
        assert saved.value.ok
        assert saved.value.request.post_data_json == {'month': month, 'projects': reordered}
        expect(first.get_by_text(original[1]['project_name'], exact=True)).to_be_visible()
        expect(second.get_by_text(original[0]['project_name'], exact=True)).to_be_visible()
        assert project_order(rental_data(api, month)['projects']) == reordered
    finally:
        if project_order(rental_data(api, month)['projects']) != original:
            restored = api.put(path, json={'month': month, 'projects': original})
            restored.raise_for_status()
            assert project_order(rental_data(api, month)['projects']) == original


def test_equipment_rental_wheel_scrolls_over_project_grid(server, browser_page, api):
    page, _ = browser_page
    _, groups = open_rental(page, server, api)
    longest = max(groups, key=lambda group: len(group['lines']), default=None)
    if not longest or not longest['lines']:
        pytest.skip('真实副本当前月没有租赁明细')
    select_rental_project(page, longest['project_name'])
    region = grid(page, '月租赁明细')
    table = grid(region, longest['project_name'] + '租赁明细')
    expect(region.locator('.business-grid')).to_have_count(1)
    expect(table).to_have_attribute('aria-busy', 'false', timeout=30000)
    scroll = table.locator('.ag-grid-viewport')
    first_cell = table.locator('.ag-row[row-id] .ag-cell').first
    expect(first_cell).to_be_visible(timeout=30000)
    scrollable = scroll.evaluate('el => el.scrollHeight > el.clientHeight + 20')
    if not scrollable:
        pytest.skip('真实副本当前月最长项目不足一屏，无需滚动')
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
    expect(table.get_by_role('columnheader', name='金额(元)', exact=True)).to_be_in_viewport()
    expect(table.get_by_text('合计', exact=True)).to_be_in_viewport()
    expect(page.get_by_text(re.compile(r'^本月总计'))).to_be_in_viewport()
    page.mouse.wheel(0, -400)
    page.wait_for_function(
        '([el, peak]) => el.scrollTop < peak - 50',
        arg=[scroll.element_handle(), after_down],
        timeout=5000,
    )
