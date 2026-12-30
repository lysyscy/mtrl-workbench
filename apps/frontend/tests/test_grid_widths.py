"""Native header resizing survives reload; reset keeps the reader's working state."""
import json
import re
from decimal import Decimal
import pytest
from playwright.sync_api import expect
from test_preview import server as server, browser_page as browser_page, login
from live_data import get, open_page, contract_sample
from test_contracts import open_inline


def header(page, grid, column):
    return page.locator(f'{grid} .ag-header-cell[col-id="{column}"]')


def resize(page, grid, column, delta=64):
    target = header(page, grid, column)
    target.scroll_into_view_if_needed()
    before = target.bounding_box()['width']
    handle = target.locator('.ag-header-cell-resize')
    expect(handle).to_be_visible()
    box = handle.bounding_box()
    x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + delta, y, steps=8)
    page.mouse.up()
    page.wait_for_function('([selector,width])=>Math.abs(document.querySelector(selector).getBoundingClientRect().width-width)<.6', arg=[f'{grid} .ag-header-cell[col-id="{column}"]', before + delta])
    return target.evaluate('e=>getComputedStyle(e).width')


def storage_key(me, table):
    return 'mtrl:grid-widths:v1:' + json.dumps([f'{me["id"]}:{me["account"]}', table], separators=(',', ':'))


@pytest.mark.parametrize('route,grid,endpoint', [
    ('notices','.notice-grid','**/api/m03/notice-list?*'),
    ('big','.big-month:not([hidden]) .big-grid[data-layout-state]','**/api/m07/big?*'),
])
def test_first_real_amounts_replace_placeholder_widths(server, browser_page, api, disposable, route, grid, endpoint):
    page, _ = browser_page
    original=api.get('/api/m15/theme?surface=react').json()
    scale=next(item for item in original['scales'] if item['css']=='1.12')
    assert api.post('/api/m15/ui-scale',json={'ui_scale':scale['key']}).is_success
    held=[]
    try:
        login(page, server)
        page.route(endpoint,lambda request:held.append(request))
        page.goto(server+'/preview/'+route,wait_until='domcontentloaded')
        page.wait_for_function("document.querySelector('.page-view:not([hidden]) [data-read-phase=reading]')!==null")
        assert held
        for request in held:request.continue_()
        page.unroute(endpoint)
        expect(page.locator(grid)).to_have_attribute('data-layout-state','ready',timeout=30000)
        page.evaluate('document.fonts.ready')
        result=page.locator(grid).evaluate('''root=>{let checked=0,bad=[];for(const cell of root.querySelectorAll('[role=gridcell]')){
          const value=cell.querySelector('.ag-cell-value')||cell,text=value.textContent.trim();
          if(!/^-?[\\d,]+\\.\\d{2}$/.test(text)||!value.clientWidth)continue;
          checked++;if(value.scrollWidth>value.clientWidth+1)bad.push({column:cell.getAttribute('col-id'),available:value.clientWidth,needed:value.scrollWidth});
        }return {checked,bad};}''')
        assert result['checked']>0,'真实副本没有金额代表'
        assert not result['bad'],result
        if route=='big':
            expect(page.locator(grid).locator('input')).to_have_count(0)
    finally:
        page.unroute_all(behavior='ignoreErrors')
        assert api.post('/api/m15/ui-scale',json={'ui_scale':original['ui_scale']}).is_success


@pytest.mark.parametrize('route,title,grid,column,endpoint,widths',[
    ('contracts','集采台账','.contracts-grid','remark','**/api/m11/fields',{'arch':50,'arch_no':50,'material':160}),
    ('notices','付款通知书','.notice-grid','stat_settle','**/api/m03/actions/amount',{'project_display':60,'amount_approved':65,'stat_settle':70}),
])
def test_save_preserves_narrow_manual_columns_on_full_list(server,browser_page,api,disposable,route,title,grid,column,endpoint,widths):
    page,context=browser_page
    me=api.get('/api/m15/users').json()['me'];preferences=api.get('/api/m15/theme?surface=react').json()
    scale=next(item for item in preferences['scales'] if item['css']=='1.12')
    assert api.post('/api/m15/ui-scale',json={'ui_scale':scale['key']}).is_success
    context.add_init_script('localStorage.setItem('+json.dumps(storage_key(me,route))+','+json.dumps(json.dumps({'version':1,'widths':widths}))+')')
    try:
        open_page(page,server,route,title);table=page.locator(grid)
        if route == 'contracts':
            cell = table.locator('.ag-row:not(.ag-row-pinned) [col-id="remark"]').first
            cell.get_by_role('button').click()
            field = cell.locator('input')
        else:
            expect(table).to_have_attribute('data-layout-state', 'ready', timeout=30000)
            eligible={r['bill_no'] for r in api.get('/api/m03/notice-list?period=').json()['items']
                      if r['category'] == 'material' and Decimal(r['amount_approved']) > 0}
            triggers=table.get_by_role('button', name=re.compile('调整统计口径$'))
            trigger=next((candidate for candidate in triggers.all()
                          if candidate.get_attribute('aria-label').removesuffix('调整统计口径') in eligible),None)
            assert trigger is not None,'真实副本当前窗口缺少审批额为正的辅材保存代表'
            page.get_by_role('switch', name='显示统计列', exact=True).click()
            trigger.click()
            field=page.get_by_role('dialog', name='调整统计口径').get_by_role('textbox', name=re.compile('统计结算金额$'))
        field.scroll_into_view_if_needed();field.click()
        for col,width in widths.items():
            page.wait_for_function('([selector,width])=>Math.abs(document.querySelector(selector).getBoundingClientRect().width-width)<1',arg=[grid+' .ag-header-cell[col-id="'+col+'"]',width*1.12])
        page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
        old=field.input_value();value=old[:230]+'核验' if column=='remark' else '0.00' if Decimal(old.replace(',','') or '0') else '0.01'
        page.evaluate('''selector=>{window.saveWidths=[];const g=document.querySelector(selector);const sample=()=>{const h=g.querySelector('.ag-body-horizontal-scroll-viewport');window.saveWidths.push({left:h.scrollLeft,scrollWidth:h.scrollWidth,columns:[...g.querySelectorAll('.ag-header-cell[col-id]')].map(e=>({id:e.getAttribute('col-id'),width:e.getBoundingClientRect().width}))})};window.saveWidthTrace=true;const tick=()=>{if(window.saveWidthTrace){sample();requestAnimationFrame(tick)}};window.saveWidthObserver=new MutationObserver(sample);window.saveWidthObserver.observe(g,{subtree:true,attributes:true,attributeFilter:['style'],childList:true});tick()}''',grid)
        held=[];page.route(endpoint,lambda request:held.append(request))
        with page.expect_request(endpoint):field.fill(value);field.blur()
        request=held.pop();response=request.fetch();assert response.ok and response.json()['ok'];request.fulfill(response=response)
        page.wait_for_load_state('networkidle')
        page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
        page.evaluate('window.saveWidthTrace=false;window.saveWidthObserver.disconnect()')
        frames=page.evaluate('window.saveWidths');baseline={item['id']:item['width'] for item in frames[0]['columns']}
        bad=[frame for frame in frames if frame['left']!=frames[0]['left'] or frame['scrollWidth']!=frames[0]['scrollWidth'] or any(abs(item['width']-baseline[item['id']])>=1 for item in frame['columns'])]
        assert not bad,{'baseline':frames[0],'transient_changes':bad[:3]}
    finally:
        assert api.post('/api/m15/ui-scale',json={'ui_scale':preferences['ui_scale']}).is_success


@pytest.mark.parametrize('route,title,grid,column,table', [
    ('contracts', '集采台账', '.contracts-grid', 'material', 'contracts'),
    ('notices', '付款通知书', '.notice-grid', 'project_display', 'notices'),
])
def test_native_resize_survives_reload_and_window_change(server, browser_page, route, title, grid, column, table):
    page, _ = browser_page
    open_page(page, server, route, title)
    page.wait_for_selector(grid + ' .ag-row')
    if route == 'notices':
        expect(page.locator(grid)).to_have_attribute('data-layout-state', 'ready')
    me = page.request.get(server + '/api/m15/users').json()['me']
    before_resize=header(page,grid,column).bounding_box()['width']
    width = resize(page, grid, column, 50-before_resize)
    saved = page.evaluate('key=>JSON.parse(localStorage.getItem(key))', storage_key(me, table))
    assert list(saved['widths']) == [column], 'Automatic widths must not become overrides'
    page.reload()
    expect(header(page, grid, column)).to_have_css('width', width)
    if route == 'notices':
        expect(page.locator(grid)).to_have_attribute('data-layout-state', 'ready')
    other = 'bill_name' if route == 'notices' else 'supplier'
    before = header(page, grid, other).bounding_box()['width']
    page.set_viewport_size({'width': 3840, 'height': 1080})
    expect(header(page, grid, column)).to_have_css('width', width)
    page.wait_for_function('([selector,width])=>document.querySelector(selector).getBoundingClientRect().width>width+1', arg=[f'{grid} .ag-header-cell[col-id="{other}"]', before])
    page.set_viewport_size({'width': 900, 'height': 900})
    expect(header(page, grid, column)).to_have_css('width', width)
    assert page.locator(grid + ' .ag-body-horizontal-scroll-viewport').evaluate('e=>e.scrollWidth>e.clientWidth')


def test_account_isolation_and_width_reset_preserve_filter_sort_and_selection(server, browser_page, api):
    page, _ = browser_page
    _, label = contract_sample(api)
    me = login(page, server)
    page.locator('a[href="/preview/contracts"]').click()
    page.get_by_label('搜索', exact=True).fill(label)
    expect(page.locator('.contracts-grid .ag-row:not(.ag-row-pinned)').first).to_be_visible()
    automatic_width = header(page, '.contracts-grid', 'material').evaluate('e=>getComputedStyle(e).width')
    width = resize(page, '.contracts-grid', 'material')
    login(page, server, 'preview-user')
    page.locator('a[href="/preview/contracts"]').click()
    page.locator('.contracts-grid .grid-col-settings-trigger').click()
    expect(page.locator('.grid-col-settings-panel .gcs-width-reset-btn')).to_be_disabled()
    page.keyboard.press('Escape')
    resize(page, '.contracts-grid', 'material', 96)
    login(page, server)
    page.locator('a[href="/preview/contracts"]').click()
    expect(header(page, '.contracts-grid', 'material')).to_have_css('width', width)
    search = page.get_by_label('搜索', exact=True)
    search.fill(label)
    selected = page.locator('.contracts-grid .ag-row:not(.ag-row-pinned)').get_by_role('checkbox').first
    selected.check()
    header(page, '.contracts-grid', 'material').get_by_text('材料名',exact=True).click()
    expect(header(page, '.contracts-grid', 'material')).to_have_attribute('aria-sort', 'ascending')
    page.locator('.contracts-grid .grid-col-settings-trigger').click()
    reset = page.locator('.grid-col-settings-panel .gcs-width-reset-btn')
    reset.click()
    expect(search).to_have_value(label)
    expect(selected).to_be_checked()
    expect(header(page, '.contracts-grid', 'material')).to_have_attribute('aria-sort', 'ascending')
    expect(reset).to_be_disabled()
    page.keyboard.press('Escape')
    expect(header(page, '.contracts-grid', 'material')).to_have_css('width', automatic_width)
    assert page.evaluate('key=>localStorage.getItem(key)', storage_key(me, 'contracts')) is None


def test_contract_trade_columns_default_hidden_and_toggle_preserves_work(server, browser_page):
    page, _ = browser_page
    grid = '.contracts-grid'
    open_page(page, server, 'contracts', '集采台账')
    headers = page.locator(grid + ' .ag-header-cell[col-id]')
    ids = "cells=>cells.map(cell=>cell.getAttribute('col-id'))"
    original = headers.evaluate_all(ids)
    trade_columns = {'trade_co', 'trade_contract_amt', 'trade_inv_sum'}
    assert trade_columns.isdisjoint(original)
    assert {'inv_sum', 'pay_sum', 'arch_no', 'ret_date'}.issubset(original)
    expect(page.get_by_role('group', name='台账列视图')).to_have_count(0)
    archive = resize(page, grid, 'arch_no', 38)
    amount = resize(page, grid, 'inv_sum', 42)
    selected = page.locator(grid + ' .ag-row:not(.ag-row-pinned)').get_by_role('checkbox').first
    selected.check()

    page.get_by_role('button', name='显示贸易公司列').click()
    for column in trade_columns:
        expect(header(page, grid, column)).to_be_visible()
    trade_amount = resize(page, grid, 'trade_inv_sum', 36)
    trade_header = header(page, grid, 'trade_inv_sum')
    trade_header.locator('.ag-header-cell-text').click()
    expect(trade_header).to_have_attribute('aria-sort', 'ascending')
    page.get_by_role('button', name='隐藏贸易公司列').click()
    for column in trade_columns:
        expect(header(page, grid, column)).to_have_count(0)
    assert headers.evaluate_all(ids) == original
    expect(header(page, grid, 'arch_no')).to_have_css('width', archive)
    expect(header(page, grid, 'inv_sum')).to_have_css('width', amount)
    expect(selected).to_be_checked()
    page.get_by_role('button', name='显示贸易公司列').click()
    expect(trade_header).to_have_css('width', trade_amount)
    assert trade_header.get_attribute('aria-sort') not in ('ascending', 'descending')


def test_contract_editor_inputs_and_column_widths_through_four_real_saves(server, browser_page, api, disposable):
    page, _ = browser_page
    original_scale = get(api, '/api/m15/theme', surface='react')
    unit_scale = next(scale['key'] for scale in original_scale['scales'] if scale['css'] == '1')
    assert api.post('/api/m15/ui-scale', json={'ui_scale': unit_scale}).is_success
    try:
        open_page(page, server, 'contracts', '集采台账')
        grid = page.locator('.contracts-grid')
        editors = grid.locator('input:not([type="checkbox"])')
        first = grid.locator('.ag-row[row-id]:not(.ag-row-pinned):has([col-id="payment_term"])').first
        row = get(api, '/api/m11/detail', id=first.get_attribute('row-id'))['data']
        label = row['contract_no'] or row['material']
        page.evaluate("()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
        before = page.evaluate("""() => ({
          width: innerWidth, height: innerHeight, scale: getComputedStyle(document.documentElement).getPropertyValue('--fscale').trim()
        })""")
        assert (before['width'], before['height'], before['scale']) == (1920, 1080, '1')
        expect(editors).to_have_count(0)
        expect(grid.get_by_text('可填', exact=True)).to_have_count(0)
        for key, title in [('payment_term', '账期'), ('remark', '备注'), ('arch_no', '存档号'), ('ret_date', '寄回日期')]:
            name = grid.get_by_role('columnheader', name=title, exact=True)
            expect(name.and_(header(page, '.contracts-grid', key))).to_have_count(1)
            expect(name.locator('svg[aria-hidden="true"]')).to_be_visible()
        blank = grid.locator('.read-mode-cell-trigger:empty:enabled').first
        geometry = "e=>[e.offsetWidth,e.offsetHeight,e.closest('.ag-row').offsetHeight]"
        expect(blank).to_have_text('')
        expect(blank).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
        original_box = blank.evaluate(geometry)
        blank.hover()
        assert blank.evaluate(geometry) == original_box
        expect(blank).to_have_css('border-top-width', '1px')
        assert blank.evaluate("""e => {
          const colors = document.createElement('span');
          colors.style.color = 'var(--pri-bd)';
          colors.style.backgroundColor = 'var(--pri-l)';
          e.append(colors);
          const actual = getComputedStyle(e), expected = getComputedStyle(colors);
          const matches = actual.borderTopColor === expected.color && actual.backgroundColor === expected.backgroundColor;
          colors.remove();
          return matches;
        }""")
        grid.evaluate("""root => {
          const samples = [];
          const sample = () => samples.push(Object.fromEntries([...root.querySelectorAll('.ag-header-cell[col-id]')]
            .map(cell => [cell.getAttribute('col-id'), cell.getBoundingClientRect().width])));
          const observer = new MutationObserver(sample);
          observer.observe(root, {childList: true, subtree: true, attributes: true, attributeFilter: ['style']});
          let stop = false;
          const frame = () => { if (!stop) { sample(); requestAnimationFrame(frame); } };
          root.stopWidthTrace = () => { stop = true; observer.disconnect(); sample(); return samples; };
          frame();
        }""")
        start_date = row['ret_date']
        date = '2026-12-06' if start_date != '2026-12-06' else '2026-12-07'
        term = '32天' if row['payment_term'] != '32±0天' else '31天'
        remark = '宽度回读核验' * 16
        archive = 'W' * 32
        for key, field, value, saved in [
            ('payment_term', '账期', term, term.replace('天', '±0天')),
            ('remark', '备注', remark, remark),
            ('arch_no', '存档号', archive, archive),
            ('ret_date', '寄回日期', date, date),
        ]:
            editor = open_inline(first, label, field)
            expect(editors).to_have_count(1)
            with page.expect_response(lambda r:r.url.endswith('/api/m11/list') and r.ok), \
                 page.expect_response(lambda r:r.url.endswith('/api/m11/fields') and r.ok) as write:
                editor.fill(value)
                if key != 'ret_date':
                    editor.press('Enter')
            assert write.value.json()['ok']
            assert write.value.request.post_data_json['fields'] == {key: value}
            expect(editors).to_have_count(0)
            expect(first.locator(f'[col-id="{key}"]')).to_have_text(saved)
            assert get(api, '/api/m11/detail', id=first.get_attribute('row-id'))['data'][key].endswith(saved)
        expect(page.locator('.ant-message-notice')).to_have_count(0)
        page.evaluate("()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
        frames = grid.evaluate('root=>root.stopWidthTrace()')
        baseline = frames[0]
        assert len(baseline) >= 20 and all(frame.keys() == baseline.keys() for frame in frames)
        drift = max(abs(width - baseline[col]) for frame in frames for col, width in frame.items())
        print(f'Contracts: 0 read-mode editors, 1 active editor, {drift:g} px maximum drift across {len(frames)} samples')
        assert drift == 0
    finally:
        assert api.post('/api/m15/ui-scale', json={'ui_scale': original_scale['ui_scale']}).is_success


def test_big_manual_width_survives_edit_reload_and_reset(server, browser_page):
    page, _ = browser_page
    grid = '.big-month:not([hidden]) .big-grid[data-layout-state]'
    open_page(page, server, 'big', '月度会大表')
    expect(page.locator(grid)).to_have_attribute('data-layout-state', 'ready')
    column = header(page, grid, 'mech_est')
    automatic = column.bounding_box()['width']
    manual = resize(page, grid, 'mech_est', 86-automatic)
    cell = page.locator(grid + ' .ag-row:not(.ag-row-pinned) [col-id="mech_est"] .read-mode-cell').first
    cell.locator('.read-mode-cell-trigger').click()
    field = cell.locator('input')
    expect(field).to_be_focused()
    expect(column).to_have_css('width', manual)
    field.press('Escape')
    page.reload()
    expect(page.locator(grid)).to_have_attribute('data-layout-state', 'ready')
    expect(column).to_have_css('width', manual)
    page.locator(grid).locator('.grid-col-settings-trigger').click()
    page.locator('.grid-col-settings-panel .gcs-width-reset-btn').click()
    page.keyboard.press('Escape')
    expect(column).to_have_css('width', f'{automatic:g}px')
    expect(page.locator(grid).locator('input')).to_have_count(0)


def test_notice_amount_click_keeps_automatic_and_manual_widths(server, browser_page, preview_screenshot):
    page, _ = browser_page
    open_page(page, server, 'notices', '付款通知书')
    grid = page.locator('.notice-grid')
    expect(grid).to_have_attribute('data-layout-state', 'ready')
    first = grid.locator('.ag-row:not(.ag-row-pinned) [col-id="pick"] [role="checkbox"]:not(:disabled)').first
    expect(first).to_be_visible()
    label = first.get_attribute('aria-label')
    assert label and label.startswith('勾选')
    page.get_by_label('通知书搜索', exact=True).fill(label[2:])
    checkbox = grid.get_by_label(label, exact=True).first
    row = grid.locator('.ag-row:not(.ag-row-pinned)').filter(has=page.get_by_label(label, exact=True)).first
    amount = row.locator('[col-id="pay_amount"] input:not(:disabled)')
    manual_width = resize(page, '.notice-grid', 'project_display')
    pay_header = header(page, '.notice-grid', 'pay_amount')
    before = pay_header.bounding_box()['width']
    before_css = pay_header.evaluate('e=>getComputedStyle(e).width')
    page.evaluate('''()=>{window.widthFrames=[];window.widthTrace=true;const tick=()=>{if(!window.widthTrace)return;window.widthFrames.push(document.querySelector('.notice-grid .ag-header-cell[col-id=pay_amount]').getBoundingClientRect().width);requestAnimationFrame(tick)};tick()}''')
    amount.fill('9876543210.12')
    # Ordinary input and blur keep the displayed geometry, even across digit counts.
    expect(pay_header).to_have_css('width', before_css)
    box = checkbox.bounding_box()
    assert box
    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    page.mouse.down()
    page.wait_for_timeout(80)
    page.mouse.up()
    expect(checkbox).to_be_checked()
    expect(amount).to_have_value('9876543210.12')
    page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
    page.evaluate('window.widthTrace=false')
    assert all(abs(width-before)<1 for width in page.evaluate('window.widthFrames'))
    expect(pay_header).to_have_css('width', before_css)
    expect(header(page, '.notice-grid', 'project_display')).to_have_css('width', manual_width)
    grid.locator('.grid-col-settings-trigger').click()
    page.locator('.grid-col-settings-panel .gcs-width-reset-btn').click()
    page.keyboard.press('Escape')
    expect(checkbox).to_be_checked()
    expect(page.get_by_label('通知书搜索', exact=True)).to_have_value(label[2:])
    preview_screenshot('notice-amount-selection-widths')

    page.get_by_role('button', name='手动新增', exact=True).click()
    draft_pick = grid.locator('.ag-row[row-id="-2"] [col-id="pick"]')
    expect(draft_pick).to_have_text('草稿')
    expect(draft_pick.get_by_role('checkbox')).to_have_count(0)
    page.get_by_role('button', name='取消草稿', exact=True).click()
    expect(draft_pick).to_have_count(0)


def test_scale_roundtrip_restores_automatic_widths_and_keeps_reader_state(server, browser_page, disposable):
    page,_=browser_page
    open_page(page,server,'notices','付款通知书')
    grid=page.locator('.notice-grid');expect(grid).to_have_attribute('data-layout-state','ready')
    me=page.request.get(server+'/api/m15/users').json()['me']
    original=page.request.get(server+'/api/m15/theme?surface=react').json()
    start_scale=next(s for s in original['scales'] if s['key']==original['ui_scale'])
    maximum=next(s for s in original['scales'] if float(s['css'])==1.4)
    manual=float(resize(page,'.notice-grid','project_display').removesuffix('px'))
    first=grid.locator('.ag-row:not(.ag-row-pinned) [col-id=pick] [role="checkbox"]:not(:disabled)').first
    label=first.get_attribute('aria-label');assert label
    page.get_by_label('通知书搜索',exact=True).fill(label[2:])
    selected=grid.get_by_label(label,exact=True).first;selected.check()
    header(page,'.notice-grid','bill_no').get_by_text('单据编码',exact=True).click()
    expect(grid).to_have_attribute('data-layout-state','ready')
    automatic=header(page,'.notice-grid','bill_no').bounding_box()['width']
    def scale_to(item):
        page.get_by_role('button',name=me['name']+'（管理员）',exact=True).click();page.get_by_role('menuitem',name='外观与字号',exact=True).click()
        panel=page.get_by_role('dialog',name='外观与字号',exact=True)
        panel.get_by_role('radio',name=item['label']+'字号',exact=True).click();expect(panel).to_have_attribute('aria-busy','false')
        panel.get_by_role('button',name='收起外观面板',exact=True).click()
        if grid.is_visible():expect(grid).to_have_attribute('data-layout-state','ready')
    try:
        scale_to(maximum)
        page.get_by_role('link',name='付款流水',exact=True).click()
        scale_to(start_scale)
        page.get_by_role('link',name='付款通知书',exact=True).click();expect(grid).to_have_attribute('data-layout-state','ready')
        page.wait_for_function('width=>Math.abs(document.querySelector(".notice-grid .ag-header-cell[col-id=bill_no]").getBoundingClientRect().width-width)<2',arg=automatic)
        assert abs(header(page,'.notice-grid','project_display').bounding_box()['width']-manual)<1
        expect(page.get_by_label('通知书搜索',exact=True)).to_have_value(label[2:]);expect(selected).to_be_checked()
        expect(header(page,'.notice-grid','bill_no')).to_have_attribute('aria-sort','ascending')
    finally:
        if page.request.get(server+'/api/m15/theme?surface=react').json()['ui_scale']!=original['ui_scale']:
            scale_to(start_scale)
