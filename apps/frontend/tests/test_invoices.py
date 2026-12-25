"""Real contract subtable draft and normal add/delete wiring, isolated copy only."""
import json
from decimal import Decimal
from playwright.sync_api import expect
from test_preview import server as server, browser_page as browser_page
from live_data import get,open_page,contract_sample


def open_payment(page,server,row,label):
    open_page(page,server,'contracts','集采台账')
    page.get_by_label('搜索',exact=True).fill(label)
    page.get_by_role('button',name=label+' 付款子表',exact=True).click()
    modal=page.locator('.contract-subtable-dialog');expect(modal).to_be_visible();return modal


def test_all_three_real_contract_subtables_open_with_trade_columns_shown(server, browser_page, api):
    page, _ = browser_page
    rows = get(api, '/api/m11/list')['rows']
    row = next(row for row in rows if row['tag'] == '纳入台账' and row['trade_co'] and row['contract_no']
               and not row['remark'].startswith('历史未结金额；核对截至日：'))
    label = row['contract_no']
    detail = get(api, '/api/m11/detail', id=row['id'])['data']
    open_page(page, server, 'contracts', '集采台账')
    page.get_by_role('button', name='显示贸易公司列', exact=True).click()
    page.get_by_label('搜索', exact=True).fill(label)
    for title, key in [('供应商发票子表', 'supplier_invoices'), ('贸易公司发票子表', 'trade_invoices'), ('付款子表', 'payment_display_rows')]:
        page.get_by_role('button', name=f'{label} {title}', exact=True).click()
        dialog = page.get_by_role('dialog', name=title, exact=True)
        expect(dialog.get_by_text(f'共 {len(detail[key])} 条', exact=True)).to_be_visible()
        dialog.get_by_role('button', name='关闭', exact=True).click()
        expect(dialog).not_to_be_visible()


def test_actual_subtable_draft_survives_navigation_and_close_confirm(server,browser_page,api):
    page,_=browser_page;row,label=contract_sample(api);modal=open_payment(page,server,row,label)
    amount=modal.get_by_label('手工付款金额（元）',exact=True);amount.fill('1.25')
    page.go_back();page.get_by_role('link',name='集采台账',exact=True).click()
    expect(modal).to_be_visible();expect(amount).to_have_value('1.25')
    modal.get_by_role('button',name='关闭',exact=True).click();expect(modal.get_by_role('heading',name='放弃未保存的修改？')).to_be_visible()
    modal.get_by_role('button',name='继续编辑',exact=True).click();expect(amount).to_have_value('1.25')
    modal.get_by_role('button',name='关闭',exact=True).click();modal.get_by_role('button',name='放弃并关闭',exact=True).click();expect(modal).not_to_be_visible()
    page.reload()
    modal=open_payment(page,server,row,label)
    expect(modal.get_by_label('手工付款金额（元）',exact=True)).to_have_value('')


def test_actual_manual_payment_add_delete_roundtrip(server,browser_page,api,disposable):
    """请求未到达服务端：自动查询得"未找到"，重试沿用同一 request_id，最终只记一次。"""
    page,_=browser_page;row,label=contract_sample(api);before=get(api,'/api/m11/detail',id=row['id'])['data'];modal=open_payment(page,server,row,label)
    amount=modal.get_by_label('手工付款金额（元）',exact=True);amount.fill('1.25');writes=[];lookups=[]
    def lose(route):
        writes.append(json.loads(route.request.post_data))
        # 首次请求在浏览器侧断掉（服务端没收到）；重试放行到真实服务端。
        if len(writes)==1: route.abort('failed')
        else: route.continue_()
    def not_found(route):
        lookups.append(route.request.url);route.fulfill(status=200,content_type='application/json',body=json.dumps({'ok':True,'status':'not_found'}))
    page.route('**/api/m11/payment/add',lose);page.route('**/api/m11/subtable-operation?*',not_found)
    modal.get_by_role('button',name='新增手工付款',exact=True).click()
    # 结果未知 → 自动查询这次提交（无需手工"重读明细/已核对"）；确实未落地就明确说未保存。
    expect(modal.get_by_text('暂未查到上次手工付款操作的保存结果')).to_be_visible()
    assert len(writes)==1 and len(lookups)==1 and 'request_id=' in lookups[0]
    amount.fill('9.50')
    page.reload()
    modal=open_payment(page,server,row,label)
    expect(modal.get_by_label('手工付款金额（元）',exact=True)).to_have_value('9.50')
    retry=modal.get_by_role('button',name='重试上次手工付款',exact=True);expect(retry).to_be_enabled()
    assert len(writes)==1 and len(lookups)==2
    page.unroute('**/api/m11/subtable-operation?*');retry.click()
    expect(page.get_by_text('手工付款已新增。',exact=True)).to_be_visible()
    assert len(writes)==2 and writes[0]['request_id']==writes[1]['request_id']
    assert writes[1]==writes[0]
    expect(modal.get_by_label('手工付款金额（元）',exact=True)).to_have_value('9.50')
    after=get(api,'/api/m11/detail',id=row['id'])['data']
    assert Decimal(after['pay_sum'])==Decimal(before['pay_sum'])+Decimal('1.25') and len(after['payments'])==len(before['payments'])+1
    ids={p['id'] for p in before['payments']};added=next(p for p in after['payments'] if p['id'] not in ids)
    dom=modal.locator('.ag-row').filter(has=page.locator('[data-subtable="payment"][data-row="'+str(added['id'])+'"]'))
    dom.get_by_role('button',name='删除手工付款',exact=True).click()
    confirm=modal.get_by_role('group',name='确认删除子行');confirm.get_by_role('button',name='取消删除',exact=True).click()
    assert Decimal(get(api,'/api/m11/detail',id=row['id'])['data']['pay_sum'])==Decimal(after['pay_sum'])
    dom.get_by_role('button',name='删除手工付款',exact=True).click();modal.get_by_role('group',name='确认删除子行').get_by_role('button',name='确认删除',exact=True).click()
    expect(page.get_by_text('已删除。',exact=True)).to_be_visible()
    assert get(api,'/api/m11/detail',id=row['id'])['data']['pay_sum']==before['pay_sum']


def test_actual_lost_receipt_is_confirmed_without_second_write(server,browser_page,api,disposable):
    """请求已到服务端但回执丢失：自动查询得已完成，只写一次、不重投、不误报未保存。"""
    page,_=browser_page;row,label=contract_sample(api);before=get(api,'/api/m11/detail',id=row['id'])['data'];modal=open_payment(page,server,row,label)
    amount=modal.get_by_label('手工付款金额（元）',exact=True);amount.fill('2.50');writes=[]
    def lose_receipt(route):
        writes.append(json.loads(route.request.post_data));response=route.fetch();assert response.ok and response.json()['ok'];route.abort('failed')
    page.route('**/api/m11/payment/add',lose_receipt);modal.get_by_role('button',name='新增手工付款',exact=True).click()
    expect(page.get_by_text('手工付款已保存。',exact=True)).to_be_visible()
    assert len(writes)==1
    after=get(api,'/api/m11/detail',id=row['id'])['data'];assert Decimal(after['pay_sum'])==Decimal(before['pay_sum'])+Decimal('2.50')
    expect(modal.get_by_label('手工付款金额（元）',exact=True)).to_have_value('')


def test_long_supplier_invoice_pane_reaches_last_row(server, browser_page, api):
    page, _ = browser_page
    row, label = contract_sample(api)
    detail = get(api, '/api/m11/detail', id=row['id'])['data']
    invoices = [{'id': i, 'kind': 'supplier', 'date': '2026-12-01', 'amount': '1.00'} for i in range(1, 1001)]
    page.route('**/api/m11/detail?*', lambda route: route.fulfill(json={
        'data': {**detail, 'supplier_invoices': invoices, 'inv_sum': '1000.00'},
    }))
    open_page(page, server, 'contracts', '集采台账')
    page.get_by_label('搜索', exact=True).fill(label)
    page.get_by_role('button', name=label + ' 供应商发票子表', exact=True).click()
    modal = page.locator('.contract-subtable-dialog')
    grid = modal.locator('.subtable-invoice-table').get_by_role('region')
    expect(grid).to_have_attribute('data-layout-state', 'ready')
    viewport = grid.locator('.ag-grid-viewport')
    for width, height in [(1440, 900), (1920, 1080)]:
        page.set_viewport_size({'width': width, 'height': height})
        viewport.evaluate('e => e.scrollTop = 0')
        expect(grid.locator('[data-row="1"]')).to_be_in_viewport()
        assert 0 < grid.locator('[data-subtable="supplier"]').count() < 100
        viewport.evaluate('e => e.scrollTop = e.scrollHeight')
        expect(grid.locator('[data-row="1000"]')).to_be_in_viewport()
        expect(grid.locator('.ag-header')).to_be_in_viewport()
        expect(grid.locator('.ag-row-pinned [col-id="amount"]')).to_have_text('1,000.00')
        expect(grid.locator('.ag-row-pinned [col-id="amount"]')).to_be_in_viewport()
        expect(modal.get_by_role('button', name='关闭', exact=True).last).to_be_in_viewport()
