"""Fee item identity, monthly value, history and browser integration on a disposable real copy."""
from decimal import Decimal
from uuid import uuid4
from playwright.sync_api import expect
from test_preview import browser_page as browser_page, server as server
from test_fees import sample,open_sample
from live_data import get


def post(api,path,payload):
    response=api.post(path,json=payload)
    response.raise_for_status()
    data=response.json()
    assert data['ok'],data
    return data


def test_item_months_export_and_history(server,api,projects,disposable):
    project=next(p['warehouse_name'] for p in projects if p['warehouse_name'] and p['project_type']!='shell')
    name='核验费用'+uuid4().hex[:10]
    renamed=name+'改'
    year='2026'
    scope={'project':project}
    item=post(api,'/api/m09/fee/item/create',{**scope,'name':name})['row_id']
    def year_data():return get(api,'/api/m09/fee/year',year=year,pj=project)
    def row():return next(r for r in year_data()['rows'] if r.get('item_id')==item)
    assert row()['months']==[None]*12
    post(api,'/api/m09/fee/item/amount',{**scope,'item_id':item,'ym':year+'-03','value':'12.34'})
    post(api,'/api/m09/fee/item/amount',{**scope,'item_id':item,'ym':year+'-09','value':'0'})
    post(api,'/api/m09/fee/item/rename',{**scope,'item_id':item,'value':renamed})
    assert row()['item']==renamed and Decimal(row()['months'][2])==Decimal('12.34') and Decimal(row()['months'][8])==0
    records = year_data()['records']
    assert [(x['item'], Decimal(x['amount'])) for x in records if x['item'] == renamed and x['ym'] == year + '-03'] == [
        (renamed, Decimal('12.34')),
    ]
    from io import BytesIO
    from openpyxl import load_workbook
    export=api.get('/api/m05/ledger/export',params={'projects':project,'ym':year+'-03'})
    export.raise_for_status()
    workbook=load_workbook(BytesIO(export.content),data_only=True)
    try:
        sheet=workbook['特殊费用月报表']
        found=[list(row) for row in sheet.iter_rows(values_only=True) if renamed in row]
        assert len(found)==1 and any(str(value) in ('12.34','12.340') for value in found[0])
    finally:
        workbook.close()
    post(api,'/api/m09/fee/item/delete',{**scope,'item_id':item})
    assert not any(r.get('item_id')==item for r in year_data()['rows'])
    history=api.get('/api/history/status').json()['undo']
    assert history
    post(api,'/api/history/undo',{'operation_id':history['id']})
    assert row()['item']==renamed and Decimal(row()['months'][2])==Decimal('12.34') and Decimal(row()['months'][8])==0
    redo=api.get('/api/history/status').json()['redo']
    assert redo
    post(api,'/api/history/redo',{'operation_id':redo['id']})
    assert not any(r.get('item_id')==item for r in year_data()['rows'])


def test_fee_item_browser_entry_and_reload(server,browser_page,api,projects,disposable):
    page,_=browser_page
    project,data=sample(api,projects)
    open_sample(page,server,project,data)
    year=data['year']
    key=project['warehouse_name']
    before=get(api,'/api/m09/fee/year',year=year,pj=key)
    ids={r.get('item_id') for r in before['rows']}
    with page.expect_response(lambda r: r.url.endswith('/fee/item/create') and r.ok) as created:
        page.get_by_role('button', name='增加手填项').click()
    assert created.value.json()['ok']
    after=get(api,'/api/m09/fee/year',year=year,pj=key)
    new=[r for r in after['rows'] if r.get('item_id') and r['item_id'] not in ids]
    assert len(new) == 1 and new[0]['item_id'] == created.value.json()['row_id']
    name = new[0]['item']
    expect(page.get_by_text(f'已增加「{name}」', exact=True)).to_be_visible(timeout=15000)
    edit=page.get_by_label(f'{name}费用项名称',exact=True)
    expect(edit).to_be_visible()
    renamed='界面核验'+uuid4().hex[:8]
    edit.fill(renamed)
    with page.expect_response(lambda r: r.url.endswith('/fee/item/rename') and r.ok) as rename:
        edit.press('Enter')
    assert rename.value.json()['ok']
    amount=page.get_by_label(f'{year}-03 {renamed}金额',exact=True)
    expect(amount).to_be_visible(timeout=15000)
    amount.fill('42.50')
    with page.expect_response(lambda r: r.url.endswith('/fee/item/amount') and r.ok) as written:
        amount.press('Enter')
    assert written.value.json()['ok']
    expect(page.get_by_role('button', name='增加手填项')).to_be_enabled()
    def saved():return next(r for r in get(api,'/api/m09/fee/year',year=year,pj=key)['rows'] if r.get('item_id')==new[0]['item_id'])
    assert Decimal(saved()['months'][2])==Decimal('42.50')
    page.reload()
    open_sample(page,server,project,data)
    expect(page.get_by_label(f'{year}-03 {renamed}金额',exact=True)).to_have_value('42.50',timeout=15000)


def test_fee_item_creation_undo_redo_and_month_amounts(api, projects, disposable):
    project = next(p['warehouse_name'] for p in projects if p['warehouse_name'] and p['project_type'] != 'shell')
    name = '费用项核验' + uuid4().hex[:10]
    scope = {'project': project}
    item = post(api, '/api/m09/fee/item/create', {**scope, 'name': name})['row_id']

    def rows():
        return get(api, '/api/m09/fee/year', year='2026', pj=project)['rows']

    history = get(api, '/api/history/status')['undo']
    post(api, '/api/history/undo', {'operation_id': history['id']})
    assert all(row.get('item_id') != item for row in rows())
    redo = get(api, '/api/history/status')['redo']
    post(api, '/api/history/redo', {'operation_id': redo['id']})
    for ym, value in [('2026-03', '9.50'), ('2026-04', '0')]:
        post(api, '/api/m09/fee/item/amount', {**scope, 'item_id': item, 'ym': ym, 'value': value})
    row = next(row for row in rows() if row.get('item_id') == item)
    assert row['item'] == name
    assert [Decimal(value) for value in row['months'][2:4]] == [Decimal('9.50'), Decimal('0')]
    assert row['months'][4] is None


def test_next_month_mouse_draft_survives_previous_save(server,browser_page,api,projects,disposable):
    page,_=browser_page
    project,data=sample(api,projects)
    name='连续录入'+uuid4().hex[:8]
    item=post(api,'/api/m09/fee/item/create',{'project':project['warehouse_name'],'name':name})['row_id']
    open_sample(page,server,project,data)
    first=page.get_by_label(f'{data["year"]}-03 {name}金额',exact=True)
    second=page.get_by_label(f'{data["year"]}-04 {name}金额',exact=True)
    pending=[]
    def hold(route):
        response=route.fetch()
        assert response.ok
        pending.append((route,response))
    page.route('**/api/m09/fee/item/amount', hold, times=1)
    try:
        first.fill('17.25')
        second.click()
        second.fill('23.50')
        assert len(pending)==1
        route,response=pending.pop()
        with page.expect_response(lambda r: '/fee/year?' in r.url and r.ok) as first_readback:
            route.fulfill(response=response)
        first_row = next(r for r in first_readback.value.json()['rows'] if r.get('item_id') == item)
        assert Decimal(first_row['months'][2]) == Decimal('17.25')
        assert first_row['months'][3] is None
        expect(second).to_have_value('23.50')
        second.click()
        second.press('Enter')
        expect(page.get_by_role('button', name='增加手填项')).to_be_enabled(timeout=15000)
        page.wait_for_function("""() => !document.querySelector('.fee-draft-feedback')""")
        row=next(r for r in get(api,'/api/m09/fee/year',year=data['year'],pj=project['warehouse_name'])['rows'] if r.get('item_id')==item)
        assert Decimal(row['months'][2])==Decimal('17.25') and Decimal(row['months'][3])==Decimal('23.50')
    finally:
        if pending:
            route, response = pending.pop()
            route.fulfill(response=response)
