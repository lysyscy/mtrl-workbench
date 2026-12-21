"""Build, cookie, real read and permission wiring on the single registered preview."""
from pathlib import Path
import re
import httpx
import pytest
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[3]


class PreviewAddress(str):
    def __new__(cls,base,owner):
        value=super().__new__(cls,base)
        value.owner=owner
        return value


@pytest.fixture(scope='session')
def server(real_preview):
    return PreviewAddress(real_preview[2],real_preview[1])


@pytest.fixture
def browser_page(server, preview_browser, request):
    from tools.dev.frontend_preview_runtime import registered_preview,assert_same_preview
    assert_same_preview(server.owner,registered_preview()[1])
    context = preview_browser.new_context(viewport={'width':1920, 'height':1080})
    page=None
    try:
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('console', lambda message: errors.append(message.text) if message.type in {'error','warning'} and 'AG Grid' in message.text and ('error #' in message.text or 'missingModule' in message.text) else None)
        yield page, context
        assert not errors, errors
    finally:
        if page is not None and not page.is_closed():
            report=getattr(request.node,'preview_report_call',None)
            if errors or report is not None and report.failed:
                try:
                    from tools.dev.frontend_capture import capture_preview
                    capture_preview(page, server.owner, request.node.nodeid)
                except Exception as exc:
                    request.node.add_report_section('teardown','screenshot',type(exc).__name__)
            # A failed loading assertion can leave an intentionally held request.
            # Closing that failed context must not wait forever for its handler.
            page.unroute_all(behavior='ignoreErrors' if report is not None and report.failed else 'wait')
        context.close()


def login(page, server, account=None):
    from tools.dev.frontend_preview_runtime import registered_preview,assert_same_preview
    owner = registered_preview()[1]
    assert_same_preview(server.owner,owner)
    account = account or owner['preview_account']
    page.goto(server + '/login?next=%2Fpreview%2Fprojects')
    page.locator('[name=account]').fill(account)
    page.locator('[name=password]').fill('')
    page.locator('button[type=submit]').click()
    expect(page).to_have_url(server + '/preview/projects')
    expect(page.get_by_role('heading', name='项目档案', exact=True)).to_be_visible()
    me = page.request.get(server + '/api/m15/users').json()['me']
    assert me
    assert me['account'] == account
    return me


def logout(page, server):
    assert page.request.post(server + '/api/m15/logout').json()['ok']


def test_disposable_preview_signs_in_on_navigation_and_honors_logout(server, browser_page, disposable):
    page, context = browser_page
    users_url = server + '/api/m15/users'
    oilcard_url = server + '/preview/oilcard'
    assert context.cookies() == []
    assert page.request.get(users_url).json()['me'] is None
    assert page.request.get(oilcard_url).ok
    assert context.cookies() == []
    with page.expect_response(lambda response: response.url == users_url) as first_users:
        page.goto(oilcard_url)
    assert first_users.value.json()['me']['account'] == 'preview-admin'
    expect(page.get_by_role('button', name='预览管理员（管理员）', exact=True)).to_be_visible()
    expect(page.locator('#page-title')).to_have_text('油卡管理')

    page.get_by_role('button', name='预览管理员（管理员）', exact=True).click()
    page.get_by_role('menuitem', name='退出登录', exact=True).click()
    expect(page).to_have_url(re.compile(r'/login\?'))
    page.goto(oilcard_url)
    expect(page.get_by_text('未登录，只读', exact=True)).to_be_visible()
    assert page.request.post(server + '/api/m01/projects', data={}).status == 401

    login(page, server, 'preview-user')
    page.goto(oilcard_url)
    assert page.request.get(users_url).json()['me']['account'] == 'preview-user'


def test_fastapi_build_assets_cookie_and_real_read(server, browser_page, real_preview, projects):
    page, context = browser_page
    html = httpx.get(server + '/preview/projects')
    assert html.status_code == 200
    assert html.headers['cache-control'] == 'no-cache'
    assets = re.findall(r'(?:src|href)="(/preview/assets/[^" ]+)"', html.text)
    assert assets
    assert any(asset.endswith('.js') for asset in assets)
    assert any(asset.endswith('.css') for asset in assets)
    assert all(httpx.get(server + asset).status_code == 200 for asset in assets)
    assert httpx.get(server + '/preview/assets/missing.js').status_code == 404
    assert httpx.get(server + '/app').status_code == 404  # Preview deliberately leaves the formal React entry unconfigured.
    me = login(page, server)
    owner = real_preview[1]
    cookies = {c['name']:c for c in context.cookies()}
    assert cookies[owner['cookie_name']]['httpOnly']
    assert cookies[owner['cookie_name']]['sameSite'] == 'Lax'
    assert 'mw_session' not in cookies
    row = next(p for p in projects if p['status'] == 'active')
    expect(page.get_by_label('展示名：' + row['disp'], exact=True)).to_have_value(row['disp'])
    page.reload()
    assert page.request.get(server + '/api/m15/users').json()['me']['account'] == me['account']
    expect(page.locator('#page-title')).to_have_text('项目档案')
    family = page.locator('#page-title').evaluate('e => getComputedStyle(e).fontFamily')
    assert family.split(',')[0].strip().strip('"\'') == 'Microsoft YaHei UI'
    assert page.evaluate('document.fonts.size') == 0


def test_real_read_failure_retry_and_session_expiry(server, browser_page, projects):
    page, context = browser_page
    login(page, server)
    page.route('**/api/m01/projects?status=all', lambda route: route.abort('failed'))
    page.reload()
    expect(page.get_by_role('alert')).to_be_visible()
    page.unroute('**/api/m01/projects?status=all')
    page.get_by_role('button', name='重试读取', exact=True).click()
    row = next(p for p in projects if p['status'] == 'active')
    expect(page.get_by_label('展示名：' + row['disp'], exact=True)).to_have_value(row['disp'])
    pending = []
    page.route('**/api/m15/users', lambda route: pending.append(route))
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.locator('a[href="/preview/i8"]').click()
    expect(page.locator('#page-title')).to_have_text('i8 接入层')
    assert len(pending) == 1, 'The first click must navigate while identity is still pending'
    route = pending.pop()
    response = route.fetch()
    assert response.ok
    route.fulfill(response=response)
    page.unroute('**/api/m15/users')
    page.wait_for_load_state('networkidle')
    page.route('**/api/m15/users', lambda route: route.abort('failed'))
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.get_by_role('alert').filter(has_text='账号暂时无法核实')).to_be_visible()
    page.unroute('**/api/m15/users')
    page.get_by_role('button', name='重试', exact=True).click()
    expect(page.locator('#page-title')).to_have_text('i8 接入层')
    expect(page.get_by_role('alert').filter(has_text='账号暂时无法核实')).to_have_count(0)
    page.locator('a[href="/preview/projects"]').click()
    expect(page.get_by_label('展示名：' + row['disp'], exact=True)).to_be_visible()
    context.clear_cookies()
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.get_by_text('未登录，只读', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='手工建档', exact=True)).to_be_disabled()


def test_actual_permission_rejection_and_invalid_cookie(server, real_preview):
    owner = real_preview[1]
    with httpx.Client(base_url=server) as client:
        assert client.post('/api/m01/projects', json={}).status_code == 401
        client.cookies.set(owner['cookie_name'], 'invalid')
        assert client.get('/api/m15/users').json()['me'] is None
        assert client.post('/api/m01/projects', json={}).status_code == 401


def test_project_inline_write_readback_and_unknown_result(server, browser_page, projects, disposable):
    page, _ = browser_page
    login(page, server)
    row = next(p for p in projects if p['status'] == 'active' and p['project_type'] == 'normal')
    value = row['name_full'] + '（校验）'
    writes = []
    def lose_receipt(route):
        response = route.fetch()
        assert response.ok
        writes.append(route.request.post_data_json)
        route.abort('failed')
    page.route(f'**/api/m01/projects/{row["id"]}', lose_receipt)
    field = page.get_by_label('项目全名：' + row['disp'], exact=True)
    field.fill(value)
    field.press('Enter')
    expect(page.get_by_role('alert').filter(has_text='保存结果待核实')).to_be_visible()
    expect(field).not_to_be_editable()
    field.press('Escape')
    expect(field).to_have_value(value)
    page.get_by_role('button', name='重读核对：项目全名：' + row['disp'], exact=True).click()
    expect(field).to_be_editable()
    expect(field).to_have_value(value)
    assert len(writes) == 1
    current = page.request.get(server + '/api/m01/projects?status=all').json()
    assert next(p for p in current if p['id'] == row['id'])['name_full'] == value
    expect(page.get_by_title('纠正项目类型', exact=True)).to_have_count(0)
    expect(page.get_by_role('button', name='编辑', exact=True)).to_have_count(0)
