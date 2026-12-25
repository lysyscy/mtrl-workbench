"""Fee-item identities use actual copied records and a disposable real copy."""
import re
from datetime import datetime
from decimal import Decimal
from uuid import uuid4
from playwright.sync_api import expect
from preview_select import pick_option
from test_preview import server as server, browser_page as browser_page
from live_data import get,open_page


def sample(api,projects):
    for year in [str(datetime.now().year),str(datetime.now().year-1)]:
        for project in projects:
            if not project['warehouse_name'] or project['project_type']=='shell':continue
            data=get(api,'/api/m09/fee/year',year=year,pj=project['warehouse_name'])
            if data['records']:
                return project, data
    raise AssertionError('真实副本没有年度手填费用，逐条编辑保护未覆盖')


def open_sample(page,server,project,data):
    open_page(page,server,'fees','特殊费用')
    pick_option(page,'费用项目',project['disp'])
    field=page.get_by_label('费用年份',exact=True);field.fill(data['year']);field.press('Enter');field.press('Escape')
    expect(page.locator('.ant-picker-dropdown:visible')).to_have_count(0)
    expect(page.get_by_label('特殊费用年度表',exact=True)).to_be_visible()


def fee_trigger(page, label):
    return page.get_by_role('button', name=re.compile(rf'^编辑{re.escape(label)}(?: |$)'))


def edit_fee_cell(page, label):
    fee_trigger(page, label).click()
    field = page.get_by_role('textbox', name=label, exact=True)
    expect(field).to_be_focused()
    return field


def column_widths(grid):
    return grid.locator('.ag-header-cell[col-id]').evaluate_all("""cells => Object.fromEntries(
        cells.map(cell => [cell.getAttribute('col-id'), cell.getBoundingClientRect().width]))""")


def test_actual_annual_record_ids_and_readonly_totals(server,browser_page,api,projects):
    page,_=browser_page;project,data=sample(api,projects);open_sample(page,server,project,data)
    row=data['records'][0]
    month=int(row['ym'][-2:])
    grid=page.locator('.fees-grid');grid.locator('.ag-body-horizontal-scroll-viewport').evaluate('(e,m)=>e.scrollLeft=Math.max(0,(m-2)*170)',month)
    expect(grid.locator('input')).to_have_count(0)
    expect(grid.locator('[col-id="prior"], [col-id="total"], .fee-auto-amount').locator('.read-mode-cell-trigger')).to_have_count(0)
    expect(fee_trigger(page, f'{row["item"]}费用项名称')).to_be_visible()
    automatic=grid.locator('.ag-row').filter(has_text=data['auto_name'])
    assert not automatic.locator('.read-mode-cell-trigger').count()
    label = f'{row["ym"]} {row["item"]}金额'
    expect(fee_trigger(page, label)).to_have_text(f'{Decimal(row["amount"]):,.2f}')
    widths = column_widths(grid)
    assert len(widths) == 15
    page.evaluate("""() => {
        window.feeFocusMs = [];
        let clickTime;
        document.addEventListener('click', event => {
            if (event.target.closest('.fees-grid .read-mode-cell-trigger')) clickTime = event.timeStamp;
        }, true);
        document.addEventListener('focusin', event => {
            if (event.target.matches('.fees-grid .read-mode-cell-editor input')) {
                window.feeFocusMs.push(performance.now() - clickTime);
            }
        });
    }""")
    for _ in range(5):
        field = edit_fee_cell(page, label)
        expect(field).to_have_value(row['amount'])
        expect(grid.locator('input')).to_have_count(1)
        assert column_widths(grid) == widths
        geometry = field.evaluate("""input => {
            const editor = input.getBoundingClientRect();
            const row = input.closest('.ag-row').getBoundingClientRect();
            return { editor: editor.height, row: row.height, top: editor.top - row.top, bottom: row.bottom - editor.bottom };
        }""")
        assert geometry['editor'] == 28 and geometry['row'] == 35, geometry
        assert min(geometry['top'], geometry['bottom']) >= 3, geometry
        field.press('Escape')
        expect(grid.locator('input')).to_have_count(0)
    timings = page.evaluate('window.feeFocusMs')
    assert len(timings) == 5 and max(timings) <= 25, timings
    counts = grid.evaluate("grid => ({ grid: grid.querySelectorAll('*').length, page: grid.closest('.fees-page').querySelectorAll('*').length })")
    print(f'费用读态输入=0，DOM={counts}，点击获焦毫秒={timings}，编辑几何={geometry}，激活宽度漂移=0px')


def test_actual_fee_save_updates_only_original_id(server,browser_page,api,projects,disposable):
    page,_=browser_page;project,data=sample(api,projects);open_sample(page,server,project,data)
    row=data['records'][0];month=int(row['ym'][-2:]);page.locator('.fees-grid .ag-body-horizontal-scroll-viewport').evaluate('(e,m)=>e.scrollLeft=Math.max(0,(m-2)*170)',month)
    field=edit_fee_cell(page, f'{row["ym"]} {row["item"]}金额')
    changed=Decimal(row['amount'])+Decimal('1.25');field.fill(str(changed))
    expect(page.locator('.fees-grid [role="alert"], .fees-page .notice')).to_have_count(0)
    with page.expect_response(lambda r:'/api/m09/fee/year?' in r.url and r.request.method=='GET' and r.ok) as readback:
        page.get_by_role('heading',name='特殊费用',exact=True).click()
    readback.value.finished()
    expect(page.locator('.fees-grid input, .fees-grid [role="alert"], .fees-page .notice')).to_have_count(0)
    after=get(api,'/api/m09/fee/year',year=data['year'],pj=project['warehouse_name'])
    before={r['id']:r for r in data['records']};current={r['id']:r for r in after['records']}
    assert set(before)==set(current)
    assert Decimal(current[row['id']]['amount'])==changed and current[row['id']]['ym']==row['ym']
    assert all(current[key]==value for key,value in before.items() if key!=row['id'])


def test_rename_describes_project_scope_and_saves_on_blur(server, browser_page, api, projects, disposable):
    page, _ = browser_page
    project, data = sample(api, projects)
    row = data['records'][0]
    open_sample(page, server, project, data)
    hint = page.get_by_text('改名适用于本项目全部年月', exact=True)
    expect(hint).to_have_count(0)
    grid = page.locator('.fees-grid')
    before = column_widths(grid)
    field = edit_fee_cell(page, f'{row["item"]}费用项名称')
    expect(hint).to_be_visible()
    expect(field).to_have_accessible_description('改名适用于本项目全部年月')
    assert column_widths(grid) == before
    name = '改名核验' + uuid4().hex[:8]
    field.fill(name)
    with page.expect_response(lambda r: '/api/m09/fee/year?' in r.url and r.ok):
        page.get_by_role('heading', name='特殊费用', exact=True).click()
    expect(fee_trigger(page, f'{name}费用项名称')).to_be_visible()
    expect(hint).to_have_count(0)
    after = get(api, '/api/m09/fee/year', year=data['year'], pj=project['warehouse_name'])
    actual = next(record for record in after['records'] if record['id'] == row['id'])
    assert (actual['item'], actual['ym'], actual['amount']) == (name, row['ym'], row['amount'])
    assert column_widths(grid) == before


def test_new_annual_item_creates_only_entered_month(server,browser_page,api,projects,disposable):
    page,_=browser_page; project,data=sample(api,projects); open_sample(page,server,project,data)
    year=data['year']; project_name=project['warehouse_name']; name='验证费用'+uuid4().hex[:10]
    before=get(api,'/api/m09/fee/year',year=year,pj=project_name)
    page.get_by_role('button',name='增加手填项').click()
    expect(page.locator('.ant-message')).to_contain_text('已增加',timeout=15000)
    added=get(api,'/api/m09/fee/year',year=year,pj=project_name)
    ids={r.get('item_id') for r in before['rows']};new_item=next(r for r in added['rows'] if r.get('item_id') and r['item_id'] not in ids)
    field=edit_fee_cell(page, f'{new_item["item"]}费用项名称');field.fill(name)
    with page.expect_response(lambda r:'/api/m09/fee/year?' in r.url and r.request.method=='GET' and r.ok) as readback:
        field.press('Enter')
    readback.value.finished()
    expect(fee_trigger(page, f'{name}费用项名称')).to_be_visible()
    assert get(api,'/api/m09/fee/year',year=year,pj=project_name)['records']==before['records']
    label=f'{year}-03 {name}金额'
    amount=edit_fee_cell(page, label);amount.fill('12.34')
    with page.expect_response(lambda r:'/api/m09/fee/year?' in r.url and r.request.method=='GET' and r.ok) as readback:
        amount.press('Enter')
    readback.value.finished()
    expect(page.locator('.fees-grid input, .fees-grid [role="alert"], .fees-page .notice')).to_have_count(0)
    after=get(api,'/api/m09/fee/year',year=year,pj=project_name)
    new=[r for r in after['records'] if r['id'] not in {x['id'] for x in before['records']}]
    assert len(new)==1 and new[0]['item']==name and new[0]['ym']==year+'-03' and Decimal(new[0]['amount'])==Decimal('12.34')
    page.reload();pick_option(page,'费用项目',project['disp']);year_field=page.get_by_label('费用年份',exact=True);year_field.fill(year);year_field.press('Enter');year_field.press('Escape')
    expect(fee_trigger(page, label)).to_have_text('12.34',timeout=15000)
    assert page.get_by_text('新增核算月',exact=True).count()==0


def test_new_annual_item_lost_receipt_reread_does_not_duplicate(server,browser_page,api,projects,disposable):
    page,_=browser_page;project,data=sample(api,projects);open_sample(page,server,project,data)
    year=data['year'];project_name=project['warehouse_name'];writes=[]
    before=get(api,'/api/m09/fee/year',year=year,pj=project_name)
    def lose_receipt(route):
        response=route.fetch();assert response.ok;writes.append(route.request.post_data_json);route.abort('failed')
    page.route('**/api/m09/fee/item/create',lose_receipt)
    page.get_by_role('button',name='增加手填项').click()
    expect(page.get_by_role('alert').filter(has_text='保存结果待核实')).to_be_visible(timeout=15000)
    expect(page.get_by_role('button',name='增加手填项')).to_be_disabled()
    page.get_by_role('button',name='重读核对',exact=True).click()
    expect(page.get_by_role('button',name='已核对，保留输入继续')).to_be_enabled(timeout=15000)
    after=get(api,'/api/m09/fee/year',year=year,pj=project_name);ids={r.get('item_id') for r in before['rows']}
    new=[r for r in after['rows'] if r.get('item_id') and r['item_id'] not in ids]
    assert len(writes)==1 and len(new)==1 and new[0]['months']==[None]*12
    assert after['records']==before['records']
    page.get_by_role('button',name='已核对，保留输入继续').click()
    assert len(writes)==1
