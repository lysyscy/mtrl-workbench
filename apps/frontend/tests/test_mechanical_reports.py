"""Real three-sheet workbook, independent export choices and current reconciliation."""
from datetime import date, timedelta
import json
from io import BytesIO
from decimal import Decimal
from urllib.parse import parse_qs,urlparse
import openpyxl
from playwright.sync_api import expect
from test_preview import browser_page as browser_page
from test_preview import server as server
from test_mechanical_details import workbench_page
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
    assert state['company_rows'] and all(row['ym']==ym for name in ('details','effective','summary') for row in state[name])
    assert all('source' not in row for row in state['effective'])
    assert all(not {'baseline_rows','versions','source'} & set(row) for row in state['details'])
    page.get_by_role('button',name='表2 零租明细',exact=True).click()
    expect(page.locator('.mechanical-detail-table .business-grid')).to_have_attribute('data-layout-state','ready')
    page.get_by_role('button',name='核对工作台',exact=True).click()
    expect(page.get_by_role('button',name='i6历史数据',exact=True)).to_be_visible()
    expect(page.get_by_label('月份',exact=True)).to_have_count(0)
    assert any(url.endswith('/workbench/reconciliation') for url in requests)
    assert not any('/workbench/export?' in url for url in requests)


def test_reconciliation_queue_and_desk_geometry(server, browser_page, disposable):
    page, _ = browser_page
    open_page(page, server, 'mechanical', '机械费')
    page.get_by_role('button', name='核对工作台', exact=True).click()
    expect(page.get_by_role('table', name='月度对账')).to_be_visible()
    for name in ('更新i8', '＋ 挂项'):
        expect(page.get_by_role('button', name=name, exact=True)).to_have_count(0)
    expect(page.get_by_role('button', name='来源发现')).to_have_count(0)
    queue = page.locator('.recon-shell > aside .recon-queue')
    if queue.locator('.recon-project').count() < 2:
        queue.get_by_text('全部项目', exact=True).click()
        for tier in queue.locator('.recon-tier').all():
            if tier.get_attribute('aria-expanded') == 'false':
                tier.click()
    expect(queue.locator('.recon-project').nth(1)).to_be_visible()
    project = queue.locator('.recon-project').filter(has=page.get_by_text('兰考金不换', exact=True))
    if not project.count():
        queue.get_by_role('textbox', name='搜索项目').fill('兰考金不换')
    project.click()
    month = page.locator('.recon-month-row[data-month="2026-11"]')
    disclose = month.locator('.recon-disclose')
    if disclose.get_attribute('aria-expanded') == 'false':
        disclose.click()
    hang = month.get_by_role('button', name='挂项', exact=True)
    hang.click()
    editor = page.get_by_role('form', name='挂项', exact=True)
    expect(editor.get_by_role('button', name='填入当前未解释差额', exact=True)).to_have_count(0)
    labels = ['发生月份', '预计补平月', '差异金额（元）']
    for label in labels:
        expect(editor.get_by_role('textbox', name=label, exact=True)).to_be_visible()
    page.evaluate('document.fonts.ready')

    issues = page.evaluate('''labels => {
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
      const fields = work.querySelector('.recon-item-editor .recon-fields');
      const tops = labels.map(label => {
        const caption = Array.from(fields.querySelectorAll('label')).find(el => el.textContent.replace('*', '') === label);
        const input = document.getElementById(caption.htmlFor);
        return box(input.closest('.ant-picker') ?? input).top;
      });
      if (Math.max(...tops) - Math.min(...tops) > 2) {
        issues.push(`misaligned editor input tops: ${tops.join(', ')}`);
      }
      for (const group of [fields, ...fields.querySelectorAll('.recon-field, .recon-field-head, .recon-field-control')]) {
        const parent = box(group);
        const children = Array.from(group.children).filter(visible).map(box);
        for (const [index, child] of children.entries()) {
          if (child.top < parent.top - 1 || child.bottom > parent.bottom + 1 ||
              child.left < parent.left - 1 || child.right > parent.right + 1) {
            issues.push(`${group.className}: child outside field`);
          }
          if (children.slice(index + 1).some(other =>
            Math.min(child.right, other.right) - Math.max(child.left, other.left) > 1 &&
            Math.min(child.bottom, other.bottom) - Math.max(child.top, other.top) > 1
          )) {
            issues.push(`${group.className}: overlapping controls`);
          }
        }
      }
      return issues;
    }''', labels)
    assert not issues, issues
    note = editor.get_by_role('textbox', name='原因 / 说明')
    expect(hang).to_have_attribute('aria-expanded', 'true')
    note.fill('验证按月保留临时草稿')
    hang.click()
    expect(hang).to_have_attribute('aria-expanded', 'false')
    expect(disclose).to_have_attribute('aria-expanded', 'false')
    expect(month.get_by_text('草稿', exact=True)).to_be_visible()
    expect(editor).to_have_count(0)
    hang.click()
    expect(note).to_have_value('验证按月保留临时草稿')

    other_hang = page.locator('.recon-month-row[data-month]:not([data-month="2026-11"])').get_by_role('button', name='挂项', exact=True)
    assert other_hang.count(), '真实副本没有第二个可挂项的月份'
    other_hang.first.click()
    expect(disclose).to_have_attribute('aria-expanded', 'false')
    expect(note).to_have_value('')
    note.fill('另一个月份的临时草稿')
    hang.click()
    expect(note).to_have_value('验证按月保留临时草稿')
    expect(other_hang.first).to_have_attribute('aria-expanded', 'false')
    expect(other_hang.first.locator('xpath=ancestor::tr').get_by_text('草稿', exact=True)).to_be_visible()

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


def test_saved_month_difference_elimination_keeps_drilldown_and_ledger(server, browser_page, api, disposable):
    state = get(api, '/api/m06/workbench/reconciliation')
    candidates = []
    for project in state['projects']:
        wh = project['warehouse']
        items = [item for item in state['reconciling_items'] if item['warehouse'] == wh and item['relation'] == 'report']
        for month in state['monthly'][wh]['months']:
            ym = month['ym']
            related = any(item['origin_month'] == ym or any(
                clearing['target_month'] == ym and not clearing['undone_at']
                for clearing in item.get('clearings', [])) for item in items)
            if month['has_diff'] and not related:
                candidates.append((project['name'], ym))
    assert candidates, '真实副本没有尚未挂项的报表差额月份'
    name, ym = candidates[0]
    page, _ = browser_page
    open_page(page, server, 'mechanical', '机械费')
    page.get_by_role('button', name='核对工作台', exact=True).click()
    queue = page.locator('.recon-shell > aside .recon-queue')
    queue.get_by_text('全部项目', exact=True).click()
    queue.get_by_role('textbox', name='搜索项目').fill(name)
    queue.locator('.recon-project').filter(has=page.get_by_text(name, exact=True)).click()
    month = page.locator(f'.recon-month-row[data-month="{ym}"]')
    month.get_by_role('button', name='挂项', exact=True).click()
    editor = page.get_by_role('form', name='挂项', exact=True)
    editor.get_by_role('radio', name='不再补平', exact=False).click()
    note = '隔离回归核对整月差额'
    editor.get_by_role('textbox', name='不再补平的原因', exact=False).fill(note)
    editor.get_by_role('button', name='保存不再补平项', exact=True).click()
    expect(month.get_by_text('已挂平', exact=True)).to_be_visible()
    expect(month.get_by_role('button', name='挂项', exact=True)).to_have_count(0)
    expect(month.locator('del').last).to_have_css('text-decoration-line', 'line-through')
    expect(month.locator('.recon-gap-pos, .recon-gap-neg')).to_have_count(0)
    month.get_by_role('button', name=ym, exact=True).click()
    expect(page.locator('.recon-elimination-note').get_by_text(note, exact=False)).to_be_visible()
    ledger = page.get_by_role('region',name='已挂差异与待查')
    ledger.locator('.recon-entry').filter(has_text=note).get_by_role('button', name='撤回', exact=True).click()
    ledger.get_by_role('button', name='确认撤回', exact=True).click()
    expect(month.get_by_role('button', name='挂项', exact=True)).to_be_visible()
    expect(month.locator('del')).to_have_count(0)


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
    page.get_by_role('button',name='核对工作台',exact=True).click()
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
    assert report['left']==relation['recorded_total'] and report['right']==relation['i8_usage']
    assert Decimal(report['raw'])==Decimal(relation['recorded_total'])-Decimal(relation['i8_usage'])
    assert after['months'] == months and report['recorded_months'] == relation['recorded_months']
    assert read_monthly_facts() == before_monthly
    page.reload()
    page.get_by_role('button',name='核对工作台',exact=True).click()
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
