"""Real three-sheet workbook, independent export choices and current reconciliation."""
from datetime import date, timedelta
import json
import re
from io import BytesIO
from decimal import Decimal
from statistics import median
from urllib.parse import parse_qs,urlparse
import openpyxl
import pytest
from playwright.sync_api import expect
from test_preview import browser_page as browser_page
from test_preview import server as server
from test_mechanical_details import select_project, workbench_page
from test_grid_widths import resize, storage_key
from live_data import get,open_page,grid_row


def test_page_reads_current_month_without_building_excel(server,browser_page,api):
    page,_=browser_page
    requests=[]
    page.on('request',lambda request:requests.append(request.url) if '/api/m06/workbench' in request.url else None)
    open_page(page,server,'mechanical','机械费')
    grid=page.get_by_role('region',name='公司汇总',exact=True)
    expect(grid).to_have_attribute('data-layout-state','ready')
    ym=page.get_by_label('月份',exact=True).input_value()
    assert any('/workbench/page?ym='+ym in url for url in requests)
    assert not any('/workbench/export?' in url for url in requests)
    state=get(api,'/api/m06/workbench/page',ym=ym)
    assert state['company_rows']
    assert all(row['ym']==ym for name in ('details','effective','summary') for row in state[name])
    assert all('source' not in row for row in state['effective'])
    assert all(not {'baseline_rows','versions','source'} & set(row) for row in state['details'])
    for category in ('零租', '包月'):
        amount = grid.get_by_role('button',name=re.compile(category+'明细$')).first
        name = amount.get_attribute('aria-label').removesuffix(' '+category+'明细')
        amount.click()
        expect(page.get_by_role('heading',name=name,exact=True)).to_be_visible()
        expect(page.get_by_role('complementary',name='项目队列').get_by_role('button',name=re.compile('^'+re.escape(name)))).to_have_attribute('aria-current','true')
        expect(page.get_by_text('临时筛选',exact=False)).to_have_count(0)
        page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='表1 公司汇总').click()
        expect(grid).to_have_attribute('data-layout-state','ready')
    page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='核对工作台').click()
    expect(page.get_by_role('button',name='i6历史数据',exact=True)).to_be_visible()
    expect(page.get_by_label('月份',exact=True)).to_be_visible()
    expect(page.get_by_label('月份',exact=True)).to_be_disabled()
    assert any(url.endswith('/workbench/reconciliation') for url in requests)
    assert not any('/workbench/export?' in url for url in requests)


@pytest.mark.parametrize('category', ['zero', 'monthly'])
def test_detail_desk_sticky_columns_and_interactions(server, browser_page, api, projects, disposable,
                                                     preview_screenshot, category):
    details = [item for ym in workbench_page(api)['months'] for item in workbench_page(api, ym)['details']
               if item['category'] == category]
    detail = max(details, key=lambda item: (len(item['rows']) == 97, len(item['rows'])))
    name = next(p['disp'] for p in projects if p['warehouse_name'] == detail['warehouse'])
    month = workbench_page(api, detail['ym'])
    with_rows = {d['warehouse'] for d in month['details'] if d['category'] == category and d['rows']}
    allowed = {item['warehouse'] for item in month['projects']}
    other = next(p['disp'] for p in projects if p['warehouse_name'] in allowed - with_rows)
    page, _ = browser_page
    open_page(page, server, 'mechanical', '机械费')
    select_project(page, name, detail['ym'], category, other=other)
    queue = page.get_by_role('complementary', name='项目队列')
    search = queue.get_by_role('textbox', name='搜索项目', exact=True)
    grid_selector = '.mechanical-detail-table .business-grid'
    grid = page.locator(grid_selector)
    pref = storage_key(get(api, '/api/m15/users')['me'], 'mechanical-details-' + category)
    full_row = next(index for index, row in enumerate(detail['rows'], 1) if row.get('plate'))

    page.evaluate("""() => {
      window.detailTimings = { input: [], switch: [] };
      for (const [eventName, key, selector] of [
        ['input', 'input', '.mechanical-detail-table input'],
        ['click', 'switch', '.detail-project-queue .recon-project'],
      ]) {
        document.addEventListener(eventName, event => {
          if (!event.target.closest(selector)) return;
          const started = performance.now();
          if (key === 'input') {
            requestAnimationFrame(() => requestAnimationFrame(() => window.detailTimings.input.push(performance.now() - started)));
          } else {
            const project = event.target.closest(selector).querySelector('strong').textContent;
            const ready = () => {
              if (document.querySelector('.mechanical-details .recon-desk h2')?.textContent !== project ||
                document.querySelector('.mechanical-detail-table:not([hidden]) [aria-busy=true]')) requestAnimationFrame(ready);
              else window.detailTimings.switch.push(performance.now() - started);
            };
            requestAnimationFrame(ready);
          }
        }, true);
      }
    }""")
    def set_scale(label, scale):
        page.locator('.account-pill').click()
        page.get_by_role('menuitem', name='外观与字号', exact=True).click()
        page.get_by_role('radio', name=label+'字号', exact=True).click()
        page.wait_for_function("""scale => Number(getComputedStyle(document.documentElement)
            .getPropertyValue('--fscale')) === scale""", arg=scale)
        page.get_by_role('button', name='收起外观面板', exact=True).click()

    for width, height, scale, label in ((1920, 1080, 1, '标准'), (2560, 1440, 1.12, '大一点')):
        page.set_viewport_size({'width': width, 'height': height})
        set_scale(label, scale)
        page.evaluate('window.detailTimings = { input: [], switch: [] }')
        for project in (other, name) * 4:
            search.fill(project)
            queue.get_by_role('button', name=re.compile('^' + re.escape(project))).click()
            expect(page.get_by_role('heading', name=project, exact=True)).to_be_visible()
        search.clear()
        expect(grid).to_have_attribute('data-layout-state', 'ready')
        expect(grid.get_by_role('columnheader')).to_have_count(17)
        expect(grid.locator('input')).to_have_count(0)
        geometry = grid.evaluate("""async box => {
          const measure = selector => box.querySelector(selector).getBoundingClientRect();
          const frame = () => new Promise(requestAnimationFrame);
          const scroll = box.querySelector('.ag-grid-viewport');
          scroll.scrollLeft = 0;
          await frame();
          const before = ['sequence', 'device', 'actions'].map(id => measure('.ag-header-cell[col-id=' + id + ']').left);
          scroll.scrollLeft = scroll.scrollWidth;
          await frame();
          await frame();
          const sequence = measure('.ag-header .ag-grid-pinned-left-cells [col-id=sequence]');
          const device = measure('.ag-header .ag-grid-pinned-left-cells [col-id=device]');
          const action = measure('.ag-header .ag-grid-pinned-right-cells [col-id=actions]');
          const viewport = scroll.getBoundingClientRect();
          const headers = [...box.querySelectorAll('.ag-header-cell')];
          const columnWidth = headers.reduce((sum, header) => sum + header.getBoundingClientRect().width, 0);
          const viewportWidth = action.right - sequence.left;
          const keyCells = box.querySelectorAll('.ag-cell:is([col-id=unit],[col-id=qty],[col-id=plan],[col-id=used],'
            +'[col-id=rate],[col-id=amount],[col-id=tax],[col-id=net],[col-id=reviewer],[col-id=plate]) .ag-cell-value');
          const result = {
            width: box.getBoundingClientRect().width, viewportWidth, columnWidth,
            gap: Math.max(0, viewportWidth - columnWidth), scroll: scroll.scrollLeft,
            height: box.getBoundingClientRect().height, rowHeight: measure('.ag-grid-scrolling-rows .ag-row[row-id]').height,
            documentOverflow: document.documentElement.scrollWidth - innerWidth,
            pinnedDrift: Math.max(...[sequence, device, action].map((cell, i) => Math.abs(before[i] - cell.left))),
            leftSeam: Math.abs(sequence.right - device.left), rightSeam: viewport.right - action.right,
            clippedKeyFields: [...keyCells].filter(cell => cell.scrollWidth > cell.clientWidth + 1).length,
            idleInputs: box.querySelectorAll('input').length,
            visibleRows: box.querySelectorAll('.ag-grid-scrolling-rows .ag-row[row-id]').length,
          };
          scroll.scrollLeft = 0;
          return result;
        }""")
        assert geometry['documentOverflow'] <= 1, geometry
        assert geometry['pinnedDrift'] <= 1, geometry
        assert geometry['leftSeam'] <= 1, geometry
        assert 0 <= geometry['rightSeam'] <= 20, geometry
        assert abs(geometry['rowHeight'] - 36 * scale) <= .1, geometry
        assert geometry['clippedKeyFields'] == 0, geometry
        assert geometry['height'] <= height * .64 + 1, geometry
        assert geometry['gap'] <= 1, geometry
        if width == 2560:
            assert abs(geometry['columnWidth'] - geometry['viewportWidth']) <= 1, geometry
            assert geometry['scroll'] == 0, geometry
        preview_screenshot(f'{category}-detail-desk-{width}')
        if category == 'zero' and width == 2560:
            clipped = grid.locator('[col-id=vendor] .grid-ellipsis').first
            assert clipped.evaluate('label => label.scrollWidth > label.clientWidth')
            clipped.hover()
            preview = page.locator('.grid-full-text').filter(has_text=clipped.inner_text())
            expect(preview).to_be_visible()
            expect(preview).to_have_css('user-select', 'text')
        device_button = page.get_by_role('button', name=f'编辑{name} 第{full_row}行 设备名称', exact=True)
        if not device_button.count():
            grid.locator('.ag-grid-viewport').evaluate('(box, top) => { box.scrollTop = top; }', (full_row - 1) * geometry['rowHeight'])
        device_button.click()
        device = page.get_by_role('textbox', name=f'{name} 第{full_row}行 设备名称', exact=True)
        expect(device).to_be_focused()
        expect(grid.locator('input')).to_have_count(14)
        edited_row_ids = grid.locator('input').evaluate_all("cells => [...new Set(cells.map(cell => cell.closest('[row-id]').getAttribute('row-id')))]")
        assert len(edited_row_ids) == 1
        widths = grid.get_by_role('columnheader').evaluate_all('headers => headers.map(header => header.offsetWidth)')
        original = device.input_value()
        page.keyboard.press('End')
        page.keyboard.type('123456789012', delay=25)
        expect(device).to_have_value(original + '123456789012')
        page.wait_for_function('window.detailTimings.input.length === 12 && window.detailTimings.switch.length === 8')
        timings = page.evaluate('window.detailTimings')
        print(json.dumps({'category': category, 'viewport': [width, height], 'scale': scale,
                          **geometry, 'rows': len(detail['rows']), 'activeInputs': 14,
                          'inputMedianMs': round(median(timings['input']), 1),
                          'switchMedianMs': round(median(timings['switch']), 1),
                          'switchMs': [round(n, 1) for n in timings['switch']],
                          'inputMs': [round(n, 1) for n in timings['input']]}, ensure_ascii=False))
        assert grid.get_by_role('columnheader').evaluate_all('headers => headers.map(header => header.offsetWidth)') == widths
        assert median(timings['input']) < 30, timings['input']
        device.fill(original)
        with page.expect_response('**/api/m06/workbench/details-save') as response:
            device.press('Enter')
        assert response.value.ok
        expect(grid.locator('input')).to_have_count(0)
        expect(page.get_by_role('button', name='导出台账…', exact=True)).to_be_enabled()
        spec = grid.locator('.ag-header-cell[col-id=spec]')
        manual_width = resize(page, grid_selector, 'spec', 40)
        saved = page.evaluate('(key) => JSON.parse(localStorage.getItem(key))', pref)
        assert set(saved['widths']) == {'spec'}
        for project in (other, name):
            search.fill(project)
            queue.get_by_role('button', name=re.compile('^' + re.escape(project))).click()
        search.clear()
        if width == 2560:
            page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='表1 公司汇总').click()
            page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='表2 零租明细' if category == 'zero' else '表3 包月明细').click()
            expect(page.get_by_role('heading', name=name, exact=True)).to_be_visible()
        expect(grid).to_have_attribute('data-layout-state', 'ready')
        expect(spec).to_have_css('width', manual_width)
        grid.locator('.grid-col-settings-trigger').click()
        reset = page.locator('.grid-col-settings-panel .gcs-width-reset-btn')
        assert reset.locator('svg').bounding_box()['width'] >= 12
        reset.click()
        expect(reset).to_be_disabled()
        page.keyboard.press('Escape')
        expect(spec).not_to_have_css('width', manual_width)
        assert page.evaluate('(key) => localStorage.getItem(key)', pref) is None

    if category == 'zero':
        page.get_by_role('button', name='增行', exact=True).click()
        tail_editor = grid.get_by_role('textbox', name=f'{name} 第{len(detail["rows"]) + 1}行 设备名称', exact=True)
        expect(tail_editor).to_be_focused()
        assert grid.locator('.ag-grid-viewport').evaluate('box => box.scrollTop > 0')
        tail = tail_editor.locator('xpath=ancestor::*[@row-id][1]')
        tail_id = tail.get_attribute('row-id')
        tail_row = grid.locator(f'.ag-row[row-id={json.dumps(tail_id)}]')
        tail_editor.fill('长表增行验证')
        with page.expect_response('**/api/m06/workbench/details-save') as response:
            tail_editor.press('Enter')
        assert response.value.ok
        with page.expect_response('**/api/m06/workbench/details-save') as response:
            tail_row.get_by_role('button', name='移除', exact=True).click()
        assert response.value.ok
        expect(tail_row).to_have_count(0)

    set_scale('标准', 1)
    page.set_viewport_size({'width': 840, 'height': 900})
    expect(queue).to_be_hidden()
    page.get_by_role('button', name=re.compile('^切换项目')).click()
    dialog = page.get_by_role('dialog', name='切换项目', exact=True)
    dialog.get_by_role('textbox', name='搜索项目', exact=True).fill(other)
    dialog.get_by_role('button', name=re.compile('^' + re.escape(other))).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role('heading', name=other, exact=True)).to_be_visible()


def test_reconciliation_queue_and_desk_geometry(server, browser_page, disposable):
    page, _ = browser_page
    open_page(page, server, 'mechanical', '机械费')
    page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='核对工作台').click()
    expect(page.get_by_role('table', name='月度对账')).to_be_visible()
    for name in ('更新i8', '＋ 挂项'):
        expect(page.get_by_role('button', name=name, exact=True)).to_have_count(0)
    expect(page.get_by_role('button', name='来源发现')).to_have_count(0)
    queue = page.locator('.recon-shell > aside .recon-queue')
    for tier in queue.locator('.recon-tier').all():
        if tier.get_attribute('aria-expanded') == 'false':
            tier.click()
    projects = queue.locator('.recon-project')
    expect(projects.nth(1)).to_be_visible()
    hang_button = page.get_by_role('button', name='不再补平', exact=True)
    hangable = page.locator('.recon-month-row[data-month]').filter(has=hang_button)
    for project in projects.all():
        project.click()
        if hangable.count() >= 2:
            break
    else:
        pytest.fail('显示名单内没有包含两个未对平月份的项目')
    month = hangable.first
    disclose = month.locator('.recon-disclose')
    hang = month.get_by_role('button', name='不再补平', exact=True)
    hang.click()
    editor = page.get_by_role('form', name=re.compile(r'^202[0-9]-[0-9]{2} 不再补平$'))
    expect(editor.get_by_role('group', name='常用原因')).to_be_visible()
    expect(editor.get_by_role('textbox', name='自定义原因')).to_be_visible()
    page.evaluate('document.fonts.ready')

    issues = page.evaluate('''() => {
      const work = document.querySelector('.mechanical-work');
      const box = element => element.getBoundingClientRect();
      const visible = element => element.getClientRects().length > 0;
      const issues = [];
      for (const button of work.querySelectorAll('.recon-project, .recon-disclose, .ant-btn')) {
        if (!visible(button)) continue;
        const parent = box(button);
        for (const child of button.querySelectorAll('*')) {
          if (!visible(child)) continue;
          const bounds = box(child);
          if (bounds.top < parent.top - 1.5 || bounds.bottom > parent.bottom + 1.5 ||
              bounds.left < parent.left - 1.5 || bounds.right > parent.right + 1.5) {
            issues.push(`${button.textContent.trim()}: ${child.tagName} outside button`);
          }
        }
      }
      const rows = Array.from(work.querySelectorAll('.recon-project')).filter(visible);
      for (let i = 1; i < rows.length; i++) {
        if (box(rows[i - 1]).bottom > box(rows[i]).top + 1) {
          issues.push(`${rows[i].textContent.trim()}: overlaps previous project`);
        }
      }
      const months = box(work.querySelector('.recon-months'));
      for (const selector of ['.recon-header', '.recon-header-top', '.recon-header-equation']) {
        const band = box(work.querySelector(selector));
        if (Math.abs(band.left - months.left) > 2 || Math.abs(band.right - months.right) > 2) {
          issues.push(`${selector}: edges differ from monthly table`);
        }
      }
      const toolbar = box(work.querySelector('.recon-toolbar'));
      if (Math.abs(toolbar.right - months.right) > 2) issues.push('toolbar right edge differs from monthly table');
      for (const element of [document.documentElement, ...work.querySelectorAll('.recon-shell, .recon-main, .recon-desk')]) {
        if (element.scrollWidth > element.clientWidth + 1) issues.push(`${element.className}: horizontal overflow`);
      }
      const form = work.querySelector('.recon-reason-form');
      const bounds = box(form);
      for (const control of form.querySelectorAll('button, input')) {
        const child = box(control);
        if (child.left < bounds.left || child.right > bounds.right) {
          issues.push(`${control.textContent || control.placeholder}: outside reason form`);
        }
      }
      return issues;
    }''')
    assert not issues, issues
    note = editor.get_by_role('textbox', name='自定义原因')
    expect(hang).to_have_attribute('aria-expanded', 'true')
    note.fill('验证按月保留临时草稿')
    hang.click()
    expect(hang).to_have_attribute('aria-expanded', 'false')
    expect(disclose).to_have_attribute('aria-expanded', 'false')
    expect(month.get_by_text('草稿', exact=True)).to_be_visible()
    expect(editor).to_have_count(0)
    hang.click()
    expect(note).to_have_value('验证按月保留临时草稿')

    other_hang = hangable.nth(1).get_by_role('button', name='不再补平', exact=True)
    other_hang.click()
    expect(disclose).to_have_attribute('aria-expanded', 'false')
    expect(note).to_have_value('')
    note.fill('另一个月份的临时草稿')
    hang.click()
    expect(note).to_have_value('验证按月保留临时草稿')
    expect(other_hang).to_have_attribute('aria-expanded', 'false')
    expect(other_hang.locator('xpath=ancestor::tr').get_by_text('草稿', exact=True)).to_be_visible()

    queue.locator('.recon-project:not([aria-current="true"])').first.click()
    project.click()
    expect(month.get_by_text('草稿', exact=True)).to_be_visible()
    hang.click()
    expect(note).to_have_value('验证按月保留临时草稿')
    editor.get_by_role('button', name='取消', exact=True).click()
    expect(month.get_by_text('草稿', exact=True)).to_have_count(0)
    expect(editor).to_have_count(0)

    colors = page.evaluate('''() => {
      const colors = {};
      for (const [sign, token] of [['pos', '--dg-d'], ['neg', '--bl-d']]) {
        const sample = document.createElement('span');
        sample.style.color = `var(${token})`;
        document.querySelector('.mechanical-work').append(sample);
        const expected = getComputedStyle(sample).color;
        sample.remove();
        colors[sign] = [...document.querySelectorAll('.mechanical-work .recon-gap-' + sign)]
          .map(node => ({ text:node.textContent, matches:getComputedStyle(node).color === expected }));
      }
      return colors;
    }''')
    for sign, prefix in [('pos', '+'), ('neg', '-')]:
        assert colors[sign], f'真实副本没有 {prefix} 差额'
        assert all(item['matches'] and item['text'].startswith(prefix) for item in colors[sign]), colors[sign]


def test_report_month_offset_quick_exception_and_cent_residuals(server, browser_page, api, disposable):
    page, _ = browser_page
    open_page(page, server, 'mechanical', '机械费')
    page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='核对工作台').click()
    queue = page.locator('.recon-shell > aside .recon-queue')
    active = queue.get_by_role('button', name=re.compile(r'^有未解释差额')).locator('xpath=..')
    for name, amount in [('兰考金不换', '-1.00'), ('内蒙宜化项目', '-0.32')]:
        expect(active.locator('.recon-project').filter(has=page.get_by_text(name, exact=True))).to_contain_text(amount)

    def select(name):
        queue.get_by_role('textbox', name='搜索项目').fill(name)
        queue.locator('.recon-project').filter(has=page.get_by_text(name, exact=True)).click()
        expect(page.get_by_role('heading', name=name, exact=True)).to_be_visible()

    table = page.get_by_role('table', name='月度对账', exact=True)
    select('龙源纸业项目')
    september = table.locator('[data-month="2026-09"]')
    october = table.locator('[data-month="2026-10"]')
    expect(table.get_by_role('checkbox')).to_have_count(2)
    expect(september).to_contain_text('-4,000.00')
    expect(october).to_contain_text('+5,300.00')
    for month in (september, october):
        month.get_by_role('checkbox').check()
    expect(page.get_by_role('status').filter(has_text='可跨月抵消 4,000.00 元')).to_contain_text('2026-10 余 +1,300.00')
    with page.expect_response('**/api/m06/workbench/month-offsets') as created:
        page.get_by_role('button', name='跨月抵消', exact=True).click()
    assert created.value.ok
    assert created.value.json()['amount'] == '4000.00'
    expect(september).to_have_count(0)
    expect(october).to_contain_text('+1,300.00')
    drawer = page.get_by_text(re.compile(r'^已对平 / 已抵消月份')).locator('xpath=..')
    expect(drawer).not_to_have_attribute('open', '')
    drawer.locator('summary').click()
    expect(drawer.locator('[data-month="2026-09"]')).to_contain_text('0.00')
    with page.expect_response(lambda response: response.request.method == 'DELETE'
                              and '/api/m06/workbench/month-offsets/' in response.url) as undone:
        drawer.get_by_role('button', name='撤销抵消', exact=True).click()
    assert undone.value.ok
    expect(september).to_contain_text('-4,000.00')
    expect(october).to_contain_text('+5,300.00')

    select('广东茂名项目')
    october = table.locator('[data-month="2026-10"]')
    expect(october).to_contain_text('-1,500.00')
    expect(table.locator('[data-month="2026-11"]')).to_contain_text('+4,500.00')
    october.get_by_role('button', name='不再补平', exact=True).click()
    with page.expect_response('**/api/m06/workbench/reconciling-item-save') as saved:
        page.get_by_role('form', name='2026-10 不再补平').get_by_role('button', name='个人报销', exact=True).click()
    receipt = saved.value.json()
    assert saved.value.ok
    assert (receipt['origin_month'], receipt['original_amount'], receipt['note']) == (
        '2026-10', '-1500.00', '个人报销')
    expect(october).to_have_count(0)
    expect(table.locator('[data-month="2026-11"]')).to_contain_text('+4,500.00')
    ledger = page.get_by_role('region', name='已挂差异与待查')
    entry = ledger.locator('.recon-entry').filter(has_text='个人报销')
    entry.get_by_role('button', name='撤回', exact=True).click()
    entry.get_by_role('button', name='确认撤回', exact=True).click()
    expect(october).to_contain_text('-1,500.00')

    select('内蒙宜化项目')
    expect(table.get_by_role('checkbox')).to_have_count(4)
    expect(page.get_by_role('button', name=re.compile(r'^一键不再补平'))).to_have_count(0)
    ledger.get_by_role('button', name='记一条待核实', exact=True).click()
    editor = ledger.get_by_role('form', name='待核实事项', exact=True)
    expect(editor).to_be_visible()
    editor.get_by_role('button', name='取消', exact=True).click()
    expect(editor).to_have_count(0)


def test_notice_reconciliation_filters_references_and_saves_permanent_exception(server, browser_page, api, disposable):
    state = get(api, '/api/m06/workbench/reconciliation')
    comparisons = state['monthly']
    pending = {row['warehouse'] for row in state['relations'] if row['relation'] == 'notice'
               and Decimal(row['unexplained']) != 0}
    candidates = [(p, report, notice) for p in state['projects'] if p['warehouse'] in pending
                  for report in comparisons[p['warehouse']]['notice']['unmatched_reports']
                  for notice in comparisons[p['warehouse']]['notice']['unmatched_notices']
                  if Decimal(report['remaining_amount']) > 0 and Decimal(notice['remaining_amount']) > 0
                  and report['remaining_amount'] != notice['remaining_amount']]
    assert candidates, '真实副本没有可部分抵消的外租报表与机械付款通知书'
    project, month, notice = candidates[0]
    name, wh = project['name'], project['warehouse']
    relation = next(r for r in state['relations'] if r['relation'] == 'notice' and r['warehouse'] == wh)
    note = '隔离验证通知书核对不再补平'
    page, _ = browser_page
    mode_switch = page.locator('.recon-toolbar')

    def select_notice_project():
        page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='核对工作台').click()
        mode_switch.get_by_text('通知书核对').click()
        queue = page.locator('.recon-shell > aside .recon-queue')
        queue.get_by_role('textbox', name='搜索项目').fill(name)
        queue.locator('.recon-project').filter(has=page.get_by_text(name, exact=True)).click()
        expect(page.get_by_role('heading', name=name, exact=True)).to_be_visible()

    open_page(page, server, 'mechanical', '机械费')
    select_notice_project()
    expect(page.get_by_role('table', name='月度对账', exact=True)).to_have_count(0)
    reports = page.get_by_role('region', name='未对平外租报表', exact=True)
    notices = page.get_by_role('region', name='未对平机械通知书', exact=True)
    report_pick = reports.get_by_role('checkbox', name=f"选择报表 {month['month']} {month['label']}", exact=True)
    notice_pick = notices.get_by_role('checkbox', name=f"选择通知书 {notice['doc_no'] or notice['title'] or notice['id']}", exact=True)
    expect(report_pick).to_be_visible()
    expect(notice_pick).to_be_visible()
    metrics = page.get_by_label('通知书核对累计金额（元）')
    expect(metrics.locator('dd')).to_have_text([
        format(Decimal(relation[key]), '+,.2f' if key in ('permanent_total', 'unexplained') and Decimal(relation[key]) > 0
               else ',.2f') for key in ('left', 'right', 'permanent_total', 'unexplained')])
    drawer = page.locator('details.recon-notice-matched')
    expect(drawer).not_to_have_attribute('open', '')
    drawer.locator('summary').first.click()
    expect(drawer).to_have_attribute('open', '')
    drawer.locator('summary').first.click()
    report_pick.check()
    expect(page.get_by_role('button', name='确认已对平', exact=True)).to_be_disabled()
    page.get_by_role('button', name='清除选择', exact=True).click()

    keyword = page.get_by_role('textbox', name='筛选报表和通知书', exact=True)
    keyword.fill('隔离验证无匹配关键字')
    expect(reports.get_by_text('没有符合筛选条件的报表', exact=True)).to_be_visible()
    expect(notices.get_by_text('没有符合筛选条件的通知书', exact=True)).to_be_visible()
    keyword.fill('')
    expect(report_pick).to_be_visible()

    ledger = page.get_by_role('region', name='不再补平与待核实事项', exact=True)
    expect(ledger.get_by_role('button', name='记一条待核实', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name=re.compile(r'^一键不再补平'))).to_have_count(0)
    report_pick.check()
    notice_pick.check()
    page.get_by_role('textbox', name='对平备注', exact=True).fill('隔离验证部分抵消')
    with page.expect_response('**/api/m06/workbench/notice-matches') as offset:
        page.get_by_role('button', name='确认部分抵消', exact=True).click()
    assert offset.value.ok
    offset_group_id = offset.value.json()['group_id']
    gap = Decimal(notice['remaining_amount']) - Decimal(month['remaining_amount'])
    target_pick, removed_pick = (report_pick, notice_pick) if gap < 0 else (notice_pick, report_pick)
    expect(removed_pick).to_have_count(0)
    target = target_pick.locator('xpath=ancestor::div[contains(@class,"recon-notice-entry")]')
    expect(target).to_contain_text(f'剩余 {abs(gap):,.2f}')
    target.get_by_role('button', name='不再补平', exact=True).click()
    editor = target.get_by_role('form', name=re.compile(r'不再补平$'))
    expect(editor.get_by_role('button', name='个人报销', exact=True)).to_be_visible()
    editor.get_by_role('textbox', name='自定义原因').fill(note)
    with page.expect_response('**/api/m06/workbench/reconciling-item-save') as saved:
        editor.get_by_role('button', name='确认不再补平', exact=True).click()
    receipt = saved.value.json()
    assert saved.value.ok
    assert receipt['relation'] == 'notice'
    assert receipt['kind'] == 'permanent'
    assert Decimal(receipt['original_amount']) == gap
    assert receipt['notice_target'] == ({'kind': 'report', 'item_key': month['item_key']} if gap < 0
                                        else {'kind': 'notice', 'id': notice['id']})
    expect(target_pick).to_have_count(0)

    page.reload()
    select_notice_project()
    entry = ledger.locator('.recon-entry').filter(has_text=note)
    expect(entry).to_be_visible()
    for label in ('报表核对', 'i8 内部核对'):
        mode_switch.get_by_text(label).click()
        other = page.get_by_role('region', name='已挂差异与待查')
        expect(other.get_by_role('button', name='记一条待核实', exact=True)).to_be_visible()
        expect(other.get_by_text(note, exact=True)).to_have_count(0)
    mode_switch.get_by_text('通知书核对').click()
    entry.get_by_role('button', name='撤回', exact=True).click()
    ledger.get_by_role('button', name='确认撤回', exact=True).click()
    expect(entry).to_have_count(0)
    expect(target).to_contain_text(f'剩余 {abs(gap):,.2f}')
    drawer.locator('summary').first.click()
    with page.expect_response(lambda response: response.request.method == 'DELETE'
                              and urlparse(response.url).path.endswith('/notice-matches/' + offset_group_id)) as undone:
        drawer.get_by_role('region', name='人工部分抵消', exact=True).filter(has_text='隔离验证部分抵消').get_by_role(
            'button', name='撤销抵消').click()
    assert undone.value.ok
    expect(report_pick).to_be_visible()
    expect(notice_pick).to_be_visible()


def test_cumulative_opening_saves_and_preserves_real_months(server,browser_page,api,projects,disposable,preview_screenshot):
    state = workbench_page(api, '2026-10')
    eligible={b['warehouse'] for b in state['history_bases'] if b['can_initialize']}
    relation=next((r for r in state['reconciliations'] if r['warehouse'] in eligible and r['relation']=='report'
                   and r['recorded_months'] and r['i8_usage'] is not None),None)
    assert relation,'真实副本没有已录入月值并已采用i8、累计起点待补的项目'
    wh=relation['warehouse']
    project=next(p for p in projects if p['warehouse_name']==wh)
    name=project['disp']
    recorded = relation['recorded_months']
    cutoff = (date.fromisoformat(min(recorded) + '-01') - timedelta(days=1)).strftime('%Y-%m')

    def read_monthly_facts():
        result = {}
        for ym in recorded:
            page_state = workbench_page(api, ym)
            result[ym] = {
                key: [item for item in page_state[key] if item['warehouse'] == wh]
                for key in ('details', 'effective')
            }
        return result

    before_monthly = read_monthly_facts()
    months = state['months']
    page,_=browser_page
    open_page(page,server,'mechanical','机械费')
    page.get_by_role('button',name='管理显示名单',exact=True).click()
    picker=page.get_by_role('dialog',name='选择显示项目及顺序',exact=True)
    picker.get_by_role('button',name='全不选',exact=True).click()
    picker.get_by_role('checkbox',name=name,exact=True).check()
    picker.get_by_role('button',name='应用项目选择',exact=True).click()
    page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='核对工作台').click()
    expect(page.get_by_text('累计起点待补',exact=True).first).to_be_visible()
    expect(page.get_by_text('已采用i8 '+format(Decimal(relation['i8_usage']),',.2f'),exact=False)).to_be_visible()
    preview_screenshot('cumulative-opening-missing')
    page.locator('.recon-header').get_by_role('button',name='补齐累计起点',exact=True).click()
    dialog=page.get_by_role('dialog',name='补齐累计起点，'+name,exact=True)
    save=dialog.get_by_role('button',name='保存累计起点',exact=True)
    expect(save).to_be_enabled()
    save.click()
    expect(dialog.get_by_text('请选择累计截止月',exact=True)).to_be_visible()
    month = dialog.get_by_label('累计截止月',exact=True)
    expect(month).to_be_focused()
    month.fill(cutoff)
    month.press('Enter')
    for label in ['零租累计（元）','包月累计（元）','租赁公司内租累计（元）','固定i6（元）']:
        field=dialog.get_by_label(label,exact=True)
        expect(field).to_have_value('')
        field.fill('0')
    expect(dialog.get_by_text('请填写来源说明',exact=True)).to_be_visible()
    dialog.get_by_label('累计起点来源说明',exact=True).fill('可丢弃真实副本的累计起点录入验证')
    preview_screenshot('cumulative-opening-form')
    with page.expect_response('**/api/m06/workbench/history-initialize') as response:
        save.click()
    assert response.value.ok
    expect(dialog).to_have_count(0)
    expect(page.get_by_role('button',name='补齐累计起点',exact=True)).to_have_count(0)
    after = workbench_page(api, '2026-10')
    report=next(r for r in after['reconciliations'] if r['warehouse']==wh and r['relation']=='report')
    assert report['left']==relation['recorded_total']
    assert report['right']==relation['i8_usage']
    assert Decimal(report['raw'])==Decimal(relation['recorded_total'])-Decimal(relation['i8_usage'])
    assert after['months'] == months
    assert report['recorded_months'] == relation['recorded_months']
    assert read_monthly_facts() == before_monthly
    page.reload()
    page.locator('.mechanical-toolbar .ant-segmented-item').filter(has_text='核对工作台').click()
    expect(page.get_by_text('累计起点待补',exact=True)).to_have_count(0)
    preview_screenshot('cumulative-opening-saved')


def test_actual_three_sheet_download_and_independent_project_preferences(server,browser_page,api,projects,disposable,tmp_path):
    page,_=browser_page
    state=workbench_page(api)
    assert state['projects']
    eligible=[p for p in projects if p['project_type']=='normal' and p['status']=='active' and p['warehouse_name'] in [v['warehouse'] for v in state['projects']]]
    assert len(eligible)>=2,'真实副本缺少两个报表项目，导出顺序未覆盖'
    project,other=eligible[:2]
    open_page(page,server,'mechanical','机械费')
    page.get_by_role('button',name='管理显示名单',exact=True).click()
    dialog=page.get_by_role('dialog',name='选择显示项目及顺序',exact=True)
    dialog.get_by_role('button',name='全不选',exact=True).click()
    dialog.get_by_role('checkbox',name=project['disp'],exact=True).check()
    dialog.get_by_role('button',name='应用项目选择',exact=True).click()
    expect(page.get_by_role('region',name='公司汇总',exact=True)).to_be_visible()
    page.get_by_role('button',name='导出台账…',exact=True).click()
    dialog=page.get_by_role('dialog',name='导出台账',exact=True)
    expect(dialog.get_by_role('checkbox',name=project['disp'],exact=True)).to_be_checked()
    dialog.get_by_role('button',name='全不选',exact=True).click()
    for item in [project,other]:
        dialog.get_by_role('checkbox',name=item['disp'],exact=True).check()
    # The shared list moves every candidate; put the other chosen project first.
    up=dialog.get_by_role('button',name='上移'+other['disp'],exact=True)
    while up.is_enabled():
        up.click()
    ym=page.get_by_label('月份',exact=True).input_value()
    warehouses=[other['warehouse_name'],project['warehouse_name']]
    rows = {row['warehouse']: row['values'] for row in workbench_page(api, ym)['company_rows']}
    download=dialog.get_by_role('button',name='保存到本地',exact=True)
    expect(download).to_be_enabled(timeout=30000)
    requests=[]
    page.on('request',lambda request:requests.append(request.url) if '/workbench/export?' in request.url else None)
    with page.expect_download() as event:
        download.click()
    path=tmp_path/'mechanical.xlsx'
    event.value.save_as(path)
    params=parse_qs(urlparse(requests[-1]).query)
    assert json.loads(params['projects'][0])==warehouses
    workbook = openpyxl.load_workbook(path, data_only=True)
    try:
        assert workbook.sheetnames == ['工程公司汇总表', '零租设备月报表', '包月外租设备月报']
        assert all(sheet.print_area and sheet.print_title_rows for sheet in workbook)
        company = workbook.worksheets[0]
        checked = 0
        for position, item in enumerate([other, project], start=6):
            assert company.cell(position, 2).value == item['disp']
            for col, expected in enumerate(rows[item['warehouse_name']][3:14], start=4):
                actual = company.cell(position, col).value
                if expected is None:
                    assert actual is None
                else:
                    assert Decimal(str(actual)) == Decimal(expected)
                    checked += col >= 5
        assert checked, '真实报送项目没有金额格'
    finally:
        workbook.close()
    formulas = openpyxl.load_workbook(path, data_only=False)
    try:
        for sheet in formulas:
            for row in sheet:
                for cell in row:
                    assert '#REF!' not in str(cell.value)
                    if cell.data_type == 'f':
                        assert '年度汇总' not in cell.value
    finally:
        formulas.close()
    # Export choices never change the main display selection, and survive reload.
    assert workbench_page(api, ym)['settings']['shown_projects']==[project['warehouse_name']]
    page.reload()
    page.get_by_role('button',name='导出台账…',exact=True).click()
    expect(dialog.locator('.export-project-row').first.get_by_role('checkbox',name=other['disp'],exact=True)).to_be_checked()
    for item in [other,project]:
        expect(dialog.get_by_role('checkbox',name=item['disp'],exact=True)).to_be_checked()
    dialog.get_by_role('button',name='全不选',exact=True).click()
    dialog.get_by_role('button',name='关闭',exact=True).click()
    page.reload()
    page.get_by_role('button',name='导出台账…',exact=True).click()
    expect(dialog.get_by_role('checkbox',checked=True)).to_have_count(0)
    expect(dialog.get_by_role('button',name='保存到本地',exact=True)).to_be_disabled()
    dialog.get_by_role('button',name='关闭',exact=True).click()


def test_actual_company_summary_layout_and_amounts_readonly(server,browser_page,api,projects):
    page,_=browser_page
    page.set_viewport_size({'width':2400,'height':1200})
    open_page(page,server,'mechanical','机械费')
    grid=page.get_by_role('region',name='公司汇总',exact=True)
    expect(grid).to_be_visible()
    ym=page.get_by_label('月份',exact=True).input_value()
    state=workbench_page(api, ym)
    warehouses=state['settings']['shown_projects']
    assert warehouses
    response = api.get('/api/m06/workbench/export', params={'ym': ym, 'projects': json.dumps(warehouses)})
    assert response.is_success
    workbook = openpyxl.load_workbook(BytesIO(response.content), data_only=True)
    count = len(warehouses)
    try:
        company = workbook.worksheets[0]
        assert company.cell(count + 6, 1).value == '合计'
        rows = [tuple(cell.value for cell in company[position]) for position in (6, count + 6)]
    finally:
        workbook.close()
    # Native scrollbar space may separate the body and pinned total; neither may cover the last row.
    page.wait_for_function("""count=>{const g=document.querySelector('.mechanical-grid');const last=g?.querySelector('[row-index="'+(count-1)+'"]');const total=g?.querySelector('.ag-row-pinned');return last&&total&&last.getBoundingClientRect().bottom<=total.getBoundingClientRect().top+1;}""",arg=count)
    scale=page.evaluate("Number(getComputedStyle(document.documentElement).getPropertyValue('--fscale'))")
    assert grid.locator('.ag-header-cell[col-id="c1"]').bounding_box()['width']<=200*scale+1
    assert grid.locator('.ag-header-cell[col-id="c14"]').bounding_box()['width']<=144*scale+1
    project=next(p for p in projects if p['warehouse_name']==warehouses[0])
    row = grid_row(page, '.mechanical-grid', project['id'])
    for dom, values in zip([row, grid.locator('.ag-row-pinned')], rows, strict=True):
        for column in [4, 5, 7, 8, 9, 10, 12, 13]:
            expected = values[column]
            cell = dom.locator(f'[col-id="c{column}"]')
            editable = bool(cell.locator('input').count())
            actual = (cell.locator('input').input_value() if editable else cell.inner_text()).replace(',', '')
            if expected is None:
                assert actual == ('' if editable else '—')
            else:
                assert Decimal(actual) == Decimal(str(expected))
    page.set_viewport_size({'width':2400,'height':500})
    page.wait_for_function("document.querySelector('.mechanical-grid').getBoundingClientRect().height<340")
    header=grid.locator('.ag-header').bounding_box()
    grid.locator('[row-index="'+str(count-1)+'"]').scroll_into_view_if_needed()
    assert abs(grid.locator('.ag-header').bounding_box()['y']-header['y'])<1
    # Same-scope reads retain the real internal editor, including its unsaved draft.
    field=grid.locator('[col-id=c12] input').first
    field.scroll_into_view_if_needed()
    field.fill('321.09')
    field.focus()
    label=field.get_attribute('aria-label')
    held=[]
    page.route('**/api/m06/workbench/page?*',lambda route:held.append(route))
    with page.expect_request('**/api/m06/workbench/page?*'):
        page.evaluate("window.dispatchEvent(new Event('offline'));window.dispatchEvent(new Event('online'))")
    try:
        expect(grid).to_be_visible()
        expect(field).to_be_focused()
        expect(field).to_have_value('321.09')
        assert held
    finally:
        for route in held:
            route.continue_()
        page.unroute('**/api/m06/workbench/page?*')
    page.wait_for_load_state('networkidle')
    expect(page.get_by_label(label,exact=True)).to_have_value('321.09')
    expect(page.get_by_label(label,exact=True)).to_be_focused()
