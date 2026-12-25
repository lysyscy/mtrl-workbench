"""First display, system font metrics and independent page reads."""
import re
import pytest
from playwright.sync_api import expect
from test_preview import server as server, browser_page as browser_page, login


def test_system_font_metrics_on_first_display(server, browser_page):
    page, _ = browser_page
    login(page, server)
    response = page.request.get(server + '/static/theme.css?surface=react')
    assert response.ok
    css = response.text()
    assert "/static/fonts/" not in css
    assert "--fs:'Microsoft YaHei UI','Microsoft YaHei','PingFang SC','Segoe UI',system-ui,sans-serif" in css

    page.goto(server + '/preview/notices')
    table = page.get_by_role('region', name='付款通知书列表', exact=True)
    expect(table).to_be_visible()
    assert page.evaluate('document.fonts.size') == 0
    metrics = table.evaluate("""table => {
      const sample = document.createElement('div');
      sample.style.cssText = 'position:absolute;visibility:hidden;white-space:nowrap;font-size:13px';
      table.querySelector('.ag-root').append(sample);
      try {
        const numeric = getComputedStyle(sample).fontVariantNumeric;
        const widths = [400, 600].map(weight => {
          sample.style.fontWeight = weight;
          return Array.from('0123456789', digit => {
            const span = document.createElement('span');
            span.textContent = digit;
            sample.append(span);
            return span.getBoundingClientRect().width;
          });
        });
        return {numeric, widths};
      } finally { sample.remove(); }
    }""")
    assert metrics['numeric'] == 'tabular-nums', metrics
    for widths in metrics['widths']:
        assert min(widths) > 0 and max(widths) - min(widths) <= 0.1, metrics

    page.get_by_role('link', name='项目档案', exact=True).click()
    expect(page.locator('#page-title')).to_have_text('项目档案')
    page.get_by_role('link', name='付款通知书', exact=True).click()
    expect(table).to_be_visible()


def test_identity_applies_scale_without_reloading_initial_theme(server, browser_page):
    page, _ = browser_page
    me = login(page, server)
    theme = []
    page.on('request', lambda request: theme.append(request.url) if '/static/theme.css' in request.url else None)
    page.goto(server + '/preview/notices')
    expect(page.get_by_role('region', name='付款通知书列表', exact=True)).to_be_visible()
    assert len(theme) == 1, theme
    assert page.locator('html').evaluate("e=>getComputedStyle(e).getPropertyValue('--fscale').trim()") == me['ui_scale_css']


def test_shared_style_entry_and_first_display_cover_every_route(server, browser_page):
    page, _ = browser_page
    me = login(page, server)
    css_requests = []
    page.on('request', lambda request: css_requests.append(request.url) if '/preview/assets/' in request.url and request.url.endswith('.css') else None)
    for title in ['首页', 'i8 接入层', '付款通知书', '欠款台账', '付款流水', '集采台账', '过程资料', '收发结存与提取', '月度会大表', '库存单据与调整单', '特殊费用', '机械费', '规则配置', '用户管理', '项目档案']:
        page.get_by_role('link', name=title, exact=True).click()
        expect(page.locator('#page-title')).to_have_text(title)
        expect(page.locator('.page-view:not([hidden])')).to_be_visible(timeout=15000)
        expect(page.locator('.page-loading')).to_have_count(0)
        assert page.locator('html').evaluate("e=>getComputedStyle(e).getPropertyValue('--fscale').trim()") == me['ui_scale_css']
    assert not css_requests, css_requests


def test_debt_tables_publish_with_stable_geometry(server, browser_page):
    page, _ = browser_page
    login(page, server)
    page.goto(server + '/preview/debt')
    material = page.locator('[data-ledger-side=material] .ledger-grid')
    mechanical = page.locator('[data-ledger-side=mechanical] .ledger-grid')
    expect(material).to_be_visible()
    expect(mechanical).to_be_visible()
    frames = mechanical.evaluate("""node => new Promise(resolve => {
      const heights = [];
      function sample() {
        heights.push(node.getBoundingClientRect().height);
        if (heights.length < 4) requestAnimationFrame(sample);
        else resolve(heights);
      }
      requestAnimationFrame(sample);
    })""")
    assert max(frames) - min(frames) < 1, frames
    project = page.get_by_role('combobox', name='选择项目', exact=True)
    project.click()
    expect(project).to_be_focused()
    page.keyboard.press('Escape')


def test_notice_tools_are_usable_while_first_data_is_pending(server, browser_page):
    page, _ = browser_page
    login(page, server)
    held = []
    page.route('**/api/m03/notice-list?*', lambda route: held.append(route))
    page.goto(server + '/preview/notices', wait_until='domcontentloaded')
    search = page.get_by_role('searchbox', name='通知书搜索', exact=True)
    search.click()
    expect(search).to_be_focused()
    assert held, 'The actual first data request was not held'
    expect(page.get_by_role('button', name='手动新增', exact=True)).to_be_disabled()
    expect(page.get_by_role('region', name='付款通知书列表', exact=True)).to_have_count(0)
    reserve = page.locator('.notice-read-reserve')
    expect(reserve).to_be_visible()
    before = reserve.bounding_box()
    for route in held:
        route.continue_()
    page.unroute('**/api/m03/notice-list?*')
    table = page.get_by_role('region', name='付款通知书列表', exact=True)
    expect(table).to_be_visible()
    assert table.bounding_box() == before, 'First table publication changed its reserved box'
    expect(search).to_be_focused()


def test_fee_tools_publish_while_first_fee_data_is_pending(server,browser_page):
    page,_=browser_page;login(page,server);held=[]
    table = page.get_by_label('特殊费用年度表', exact=True)
    page.route('**/api/m09/fee/year?*',lambda route:held.append(route))
    try:
        with page.expect_request('**/api/m09/fee/year?*'):
            page.get_by_role('link',name='特殊费用',exact=True).click()
        expect(page.get_by_label('费用年份',exact=True)).to_be_visible()
        expect(page.get_by_label('费用年份',exact=True)).to_be_enabled()
        assert held
        expect(page.locator('.fees-read-reserve')).to_be_visible()
        expect(table).to_have_count(0)
    finally:
        for route in held:route.continue_()
        page.unroute('**/api/m09/fee/year?*')
    expect(table).to_have_attribute('data-layout-state','ready')


def test_process_module_does_not_wait_for_retained_i8_read(server,browser_page):
    page,_=browser_page;login(page,server);held=[]
    page.route('**/api/m02/fetch/records*',lambda route:held.append(route))
    try:
        with page.expect_request('**/api/m02/fetch/records*'):
            page.get_by_role('link',name='i8 接入层',exact=True).click()
        page.get_by_role('link',name='过程资料',exact=True).click()
        expect(page.locator('.process-matrix')).to_be_visible()
        expect(page.get_by_label('过程资料项目',exact=True)).to_be_enabled()
        assert held
    finally:
        for route in held:route.continue_()
        page.unroute('**/api/m02/fetch/records*')


def test_inventory_does_not_wait_for_retained_i8_read(server,browser_page):
    page,_=browser_page;login(page,server);held=[]
    page.route('**/api/m02/fetch/records*',lambda route:held.append(route))
    try:
        with page.expect_request('**/api/m02/fetch/records*'):
            page.get_by_role('link',name='i8 接入层',exact=True).click()
        with page.expect_response('**/api/m08/inventory*') as inventory:
            page.get_by_role('link',name='库存单据与调整单',exact=True).click()
        assert inventory.value.ok
        assert held, 'The unrelated local records read was not held'
        expect(page.get_by_role('button',name=re.compile('^库存核算期间：'))).to_be_visible()
        expect(page.locator('.inventory-grid')).to_be_visible()
    finally:
        for route in held:route.continue_()
        page.unroute('**/api/m02/fetch/records*')


def test_inventory_tools_publish_while_its_own_first_read_is_pending(server,browser_page):
    page,_=browser_page;login(page,server);held=[]
    page.route('**/api/m08/inventory*',lambda route:held.append(route))
    try:
        with page.expect_request('**/api/m08/inventory*'):
            page.get_by_role('link',name='库存单据与调整单',exact=True).click()
        expect(page.locator('.inventory-read-status')).to_have_attribute('data-read-phase','reading')
        assert held
        # The page frame and its tools publish on their own; only the data area reports the read.
        expect(page.locator('.page-view:not([hidden])')).to_be_visible()
        expect(page.locator('.page-loading')).to_have_count(0)
        period=page.get_by_role('button',name=re.compile('^库存核算期间：'))
        expect(period).to_be_visible()
        expect(period).to_be_enabled()
        expect(page.get_by_role('button',name='按月抓取…',exact=True)).to_be_enabled()
        # The unread data area keeps its reserved box and never claims an empty list or a zero count.
        expect(page.locator('.inventory-grid.inventory-read-reserve')).to_be_visible()
        expect(page.locator('.inventory-grid [role="grid"]')).to_have_count(0)
        expect(page.locator('.inventory-count-feedback')).to_have_text('尚未读取')
        expect(page.locator('.inventory-read-status')).to_have_attribute('data-read-phase','reading')
        expect(page.locator('.inventory-read-status [role="status"]')).to_have_count(1)
    finally:
        for route in held:route.continue_()
        page.unroute('**/api/m08/inventory*')
    expect(page.locator('.inventory-read-status [role="status"]')).to_have_count(0)
    expect(page.locator('.inventory-read-reserve')).to_have_count(0)
    expect(page.locator('.inventory-grid')).to_have_attribute('aria-busy','false',timeout=30000)
    expect(page.locator('.inventory-grid .ag-header-cell[col-id="material"] .ag-header-cell-filter-button')).to_be_visible()
    expect(page.locator('.inventory-count-feedback')).to_have_text(re.compile(r'^\d+ / \d+ 行$'))
    heights=page.locator('.inventory-toolbar :is(.ant-select,.ant-btn,.ant-checkbox-wrapper)').evaluate_all('''
        controls => controls.map(control => control.getBoundingClientRect().height)
    ''')
    assert len(heights)==6 and max(heights)-min(heights)<1, heights


def test_inventory_tools_publish_while_the_project_list_is_pending(server,browser_page):
    page,_=browser_page;login(page,server);held=[]
    page.route('**/api/m01/projects',lambda route:held.append(route))
    try:
        with page.expect_request('**/api/m01/projects'):
            page.get_by_role('link',name='库存单据与调整单',exact=True).click()
        expect(page.locator('.inventory-toolbar .business-project-picker')).to_be_visible()
        assert held
        expect(page.locator('.page-loading')).to_have_count(0)
        expect(page.get_by_role('button',name=re.compile('^库存核算期间：'))).to_be_enabled()
        # The project list is a secondary dependency: the page says it is missing, gates only the
        # picker that needs it, and keeps the table usable.
        expect(page.locator('.inventory-toolbar .business-project-picker')).to_be_visible()
        expect(page.locator('.inventory-grid')).to_be_visible(timeout=30000)
    finally:
        for route in held:route.continue_()
        page.unroute('**/api/m01/projects')


def test_focus_burst_shares_verification_and_resumes_workspace(server,browser_page):
    page,_=browser_page
    login(page,server)
    expect(page.locator('.page-view:not([hidden])')).to_be_visible()
    held=[]
    page.route('**/api/m15/users',lambda route:held.append(route))
    try:
        with page.expect_request('**/api/m15/users'):
            page.evaluate("for(let i=0;i<5;i++)window.dispatchEvent(new Event('focus'))")
        expect(page.locator('.workspace')).not_to_have_attribute('inert','')
        page.get_by_label('项目搜索',exact=True).fill('本地搜索不等待账号核验')
        assert len(held)==1,'Overlapping focus events started duplicate identity verifications'
    finally:
        for route in held:route.continue_()
        page.unroute('**/api/m15/users')
    expect(page.locator('.workspace')).not_to_have_attribute('inert','')
    expect(page.get_by_role('heading',name='项目档案',exact=True)).to_be_visible()


@pytest.mark.parametrize('target,title',[('projects','项目档案'),('','首页'),('i8','i8 接入层'),('ledger','付款流水'),('contracts','集采台账'),('rules','规则配置'),('users','用户管理')])
def test_local_read_page_does_not_wait_for_unrelated_read(server,browser_page,target,title):
    page,_=browser_page;login(page,server);held=[]
    pattern='**/api/m01/trails?*' if target=='i8' else '**/api/m02/fetch/records*'
    page.route(pattern,lambda route:held.append(route))
    try:
        with page.expect_request(pattern):
            page.goto(server+'/preview/'+('projects' if target=='i8' else 'i8'),wait_until='domcontentloaded')
        page.get_by_role('link',name=title,exact=True).click()
        expect(page.locator('.page-view:not([hidden])')).to_be_visible()
        if target=='projects':expect(page.get_by_label('项目搜索',exact=True)).to_be_enabled()
        elif target=='i8':expect(page.get_by_role('region',name='各来源最近结果',exact=True)).to_be_visible()
        elif target=='ledger':expect(page.get_by_label('流水关键词',exact=True)).to_be_enabled()
        elif target=='contracts':expect(page.get_by_label('搜索',exact=True)).to_be_enabled()
        elif target=='rules':expect(page.get_by_role('region',name='剔除规则列表',exact=True)).to_be_visible()
        elif target=='users':expect(page.get_by_role('region',name='账号列表',exact=True)).to_be_visible()
        else:expect(page.locator('.home-todos')).to_be_visible()
        assert held
    finally:
        for route in held:route.continue_()
        page.unroute(pattern)
