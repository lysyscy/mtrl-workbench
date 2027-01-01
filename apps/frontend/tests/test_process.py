"""Real process matrix mapping and existing manual mechanical cell save."""
from decimal import Decimal
import re
import pytest
from playwright.sync_api import expect
from preview_select import pick_option, pick_popup_option
from test_preview import browser_page as browser_page
from test_preview import server as server
from live_data import get,open_page,money

LABELS=['租分公司设备','内租设备','外租零租含税','外租包月含税','外租零租不含税','外租包月不含税']
KEYS=[d+'_'+name for d in ['in','out'] for name in ['主辅材','工具','劳保','周转材料','临时设施']]+['mech_'+str(i) for i in range(6)]


def amount_cell(page, label):
    trigger = page.get_by_role('button', name=re.compile(r'^编辑'+re.escape(label)+r'(?: |$)'))
    return page.locator('.process-matrix .ag-cell').filter(has=trigger.or_(
        page.get_by_role('textbox', name=label, exact=True)))


def activate(cell):
    field = cell.get_by_role('textbox')
    cell.get_by_role('button', name=re.compile(r'^编辑')).click()
    expect(field).to_be_focused()
    return field


def saved(cell, text):
    expect(cell.locator('input')).to_have_count(0)
    trigger = cell.get_by_role('button', name=re.compile(r'^编辑'))
    expect(trigger).to_have_attribute('data-status', 'ready')
    expect(trigger).to_have_text(text)


def replace_amount(cell, value):
    field = cell.get_by_role('textbox')
    if not field.count():
        field = activate(cell)
    field.fill(value)
    return field


def column_widths(grid):
    return grid.locator('.ag-header-cell[col-id]').evaluate_all(
        "cells => Object.fromEntries(cells.map(cell => [cell.getAttribute('col-id'), cell.getBoundingClientRect().width]))"
    )


def test_real_process_enter_saves_without_clicking_elsewhere(server,browser_page,api,projects,disposable):
    data=get(api,'/api/m06/matrix')
    mechanical=get(api,'/api/m06/mech-screen')
    candidates=[(project,data['matrices'][project['warehouse_name']]['adjusted'][0])
        for project in projects if project['warehouse_name'] in data['matrices']
        and data['matrices'][project['warehouse_name']]['adjusted']
        and data['matrices'][project['warehouse_name']]['adjusted'][0]['ym']
        not in mechanical['detail_signatures'].get(project['warehouse_name'],{})]
    assert candidates,'真实副本没有不需明细确认的过程机械格'
    project,row=candidates[0]
    page,_=browser_page
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    cell=amount_cell(page,row['ym']+' '+LABELS[1])
    value=Decimal(str(row['mech_1'] or 0))+Decimal('1.25')
    expect(page.get_by_role('button',name='取消本项目修改',exact=True)).to_have_count(0)
    grid=page.locator('.process-matrix')
    expect(grid).to_have_attribute('data-layout-state','ready')
    expect(grid.locator('input')).to_have_count(0)
    widths=column_widths(grid)
    assert len(widths)==17
    before=grid.bounding_box()
    page.evaluate("""() => {
      window.focusTimes = [];
      let pressed;
      document.addEventListener('pointerdown', event => {
        if (event.target.closest('.process-matrix .read-mode-cell-trigger')) pressed = performance.now();
      }, true);
      document.addEventListener('focusin', event => {
        if (event.target.matches('.process-matrix .read-mode-cell-editor input') && pressed !== undefined) {
          window.focusTimes.push(performance.now() - pressed);
          pressed = undefined;
        }
      });
    }""")
    for _ in range(4):
        activate(cell).press('Escape')
    field=activate(cell)
    timings=page.evaluate('window.focusTimes')
    assert len(timings)==5, timings
    assert max(timings)<=25, timings
    assert column_widths(grid)==widths
    assert field.bounding_box()['height']==28
    bounds=cell.bounding_box()
    editor=field.bounding_box()
    assert abs(editor['y']+editor['height']/2-bounds['y']-bounds['height']/2)<=1
    assert cell.locator('xpath=ancestor::*[@role="row"][1]').bounding_box()['height']==56
    assert 'inset' in field.evaluate('e=>getComputedStyle(e).boxShadow')
    assert not field.get_attribute('title')
    background='async e=>{await Promise.all(e.getAnimations().map(animation=>animation.finished));return getComputedStyle(e).backgroundColor}'
    focused_color=field.evaluate(background)
    field.fill(str(value))
    assert field.evaluate(background)==focused_color
    assert column_widths(grid)==widths
    current=grid.bounding_box()
    assert all(abs(current[key]-before[key])<1 for key in ('x','y','width','height'))
    reads=[]
    page.on('request',lambda request:reads.append(request.url.split('/api/',1)[1].split('?',1)[0])
            if request.method=='GET' and '/api/' in request.url else None)
    page.evaluate("""() => {
      window.saveFeedback=[];
      const find=()=>document.querySelector('.ant-message-notice, .ant-notification-notice, .process-matrix .read-mode-cell-feedback');
      new MutationObserver(()=>{const item=find();if(item)window.saveFeedback.push(item.textContent);})
        .observe(document.body,{subtree:true,childList:true});
    }""")
    held=[]
    page.route('**/api/m06/mech-screen',lambda route:held.append(route))
    with page.expect_request('**/api/m06/mech-screen'):
        field.press('Enter')
    expect(grid.locator('input')).to_have_count(0)
    assert column_widths(grid)==widths
    route=held.pop()
    route.fulfill(response=route.fetch())
    page.unroute('**/api/m06/mech-screen')
    saved(cell,money(value))
    assert column_widths(grid)==widths
    assert page.evaluate('window.saveFeedback')==[]
    assert not set(reads)-{'m06/matrix','m06/mech-screen','history/status'}, reads
    fresh=get(api,'/api/m06/mech-screen')['effective_values'][project['warehouse_name']][row['ym']]
    assert Decimal(fresh['mech_1'])==value
    page.reload()
    pick_option(page,'过程资料项目',project['disp'])
    expect(grid).to_have_attribute('data-layout-state','ready')
    saved(cell,money(value))
    assert column_widths(grid)==widths
    print(f'过程资料点击获焦（ms） {timings}，浏览、激活、输入、等待读回、读回、刷新最大列宽差 0 px')


def sample(api,projects):
    data=get(api,'/api/m06/matrix')
    for project in projects:
        matrix=data['matrices'].get(project['warehouse_name'])
        if project['status']=='active' and matrix and matrix['adjusted']:
            return project,matrix
    raise AssertionError('真实副本没有过程矩阵，行及合计保护未覆盖')


def test_rapid_process_saves_never_revert_or_move_view(server,browser_page,api,projects,disposable):
    data=get(api,'/api/m06/matrix')
    mechanical=get(api,'/api/m06/mech-screen')
    project,row=next((p,r) for p in projects if p['warehouse_name'] in data['matrices']
        for r in data['matrices'][p['warehouse_name']]['adjusted']
        if r['ym'] not in mechanical['detail_signatures'].get(p['warehouse_name'],{}))
    page,_=browser_page
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    grid=page.locator('.process-matrix')
    expect(grid).to_have_attribute('data-layout-state','ready')
    labels=[row['ym']+' '+label for label in LABELS[1:4]]
    page.evaluate("""labels=>{
      window.editFrames=[]; window.editWanted={}; window.editTrace=true;
      const tick=()=>{
        if(!window.editTrace)return;
        const g=document.querySelector('.process-matrix');
        const cells=labels.map(label=>{
          const input=g.querySelector('input[aria-label="'+label+'"]');
          const trigger=[...g.querySelectorAll('.read-mode-cell-trigger')].find(e=>
            e.getAttribute('aria-label')==='编辑'+label || e.getAttribute('aria-label').startsWith('编辑'+label+' '));
          return {label,value:input?.value??trigger?.textContent,wanted:window.editWanted[label]};
        });
        window.editFrames.push({visibility:getComputedStyle(g).visibility,cells,
          scroll:g.querySelector('.ag-body-vertical-scroll-viewport')?.scrollTop});
        requestAnimationFrame(tick);
      };
      tick();
    }""",labels)
    pending=[]
    page.route('**/api/m06/mech-cell',lambda route:pending.append(route) if route.request.method=='POST' else route.continue_())
    values=[]
    for index,label in enumerate(labels):
        value=str(Decimal(str(row['mech_'+str(index+1)] or 0))+Decimal('1.25'))
        values.append(value)
        field=replace_amount(amount_cell(page,label),value)
        page.evaluate('([label,value])=>window.editWanted[label]=value',[label,value])
        if index<2:
            field.blur()
    assert len(pending)==1
    route=pending.pop(0)
    response=route.fetch()
    assert response.ok
    route.fulfill(response=response)
    page.wait_for_timeout(150)  # Observe the previous cell while the next input still owns focus.
    page.get_by_label(labels[2],exact=True).blur()
    viewport=grid.locator('.ag-body-vertical-scroll-viewport')
    viewport.evaluate('e=>e.scrollTop=Math.min(100,e.scrollHeight-e.clientHeight)')
    page.evaluate('window.scrollStart=window.editFrames.length')
    scroll=viewport.evaluate('e=>e.scrollTop')
    for _ in range(2):
        for _attempt in range(100):
            if pending:
                break
            page.wait_for_timeout(20)
        assert pending,'后续保存未发出'
        route=pending.pop(0)
        response=route.fetch()
        assert response.ok
        route.fulfill(response=response)
        page.wait_for_timeout(150)
    expect(grid.get_by_role('button',name='取消',exact=True)).to_have_count(0)
    page.wait_for_timeout(100)
    page.evaluate('window.editTrace=false')
    frames=page.evaluate('window.editFrames')
    start=page.evaluate('window.scrollStart')
    bad=[frame for frame in frames if frame['visibility']!='visible' or any(cell.get('wanted') is not None and cell.get('value') is not None and Decimal(cell['value'].replace(',','') or '0')!=Decimal(cell['wanted']) for cell in frame['cells'])]
    assert not bad,bad[:3]
    assert all(abs(frame['scroll']-scroll)<1 for frame in frames[start:]),'保存覆盖了用户主动滚动的位置'
    fresh=get(api,'/api/m06/mech-screen')['effective_values'][project['warehouse_name']][row['ym']]
    assert all(Decimal(fresh['mech_'+str(index+1)])==Decimal(value) for index,value in enumerate(values))


def test_real_process_raw_adjusted_rows_and_totals(server,browser_page,api,projects):
    page,_=browser_page
    project,matrix=sample(api,projects)
    open_page(page,server,'process','过程资料')
    control=page.get_by_label('过程资料项目',exact=True)
    control.click()
    control.fill(project['disp'])
    pick_popup_option(page,project['disp'])
    for label,kind in [('表② 调整后表','adjusted'),('表① 原始表','raw')]:
        page.get_by_text(label,exact=True).click()
        row=matrix[kind][0]
        table=page.get_by_role('region',name=f'{label}，金额单位：元',exact=True)
        dom=table.locator('.ag-row[row-id="'+row['ym']+'"]').first
        expect(dom).to_be_visible()
        for key in KEYS:
            cell=dom.locator('[col-id="'+key+'"]').first
            expected='' if row[key] is None else money(row[key])
            editable=key!='mech_0' if key.startswith('mech_') else row['material_editable']
            trigger=cell.get_by_role('button',name=re.compile(r'^编辑'))
            if editable:
                expect(trigger).to_have_text(expected)
            else:
                expect(trigger).to_have_count(0)
                expect(cell).to_have_text('租赁费未确认' if key=='mech_0' and row['mech_0_source']=='unconfirmed' else expected)
            expect(table.locator('.ag-row[row-id="合计"] [col-id="'+key+'"]').first).to_have_text('' if matrix['totals'][kind][key] is None else money(matrix['totals'][kind][key]))
        expect(table.locator('input')).to_have_count(0)
        for index,segment in enumerate(matrix['segments'][kind]):
            key=KEYS[[0,5,10,14][index]]
            expect(table.locator('.ag-row[row-id="总求和（本表）"] [col-id="'+key+'"]').first).to_contain_text('' if segment['total'] is None else money(segment['total']))


def test_real_process_grouped_header_stays_visible(server,browser_page,api,projects):
    page,_=browser_page
    data=get(api,'/api/m06/matrix')
    candidates=[(p,data['matrices'][p['warehouse_name']]) for p in projects if p['status']=='active' and p['warehouse_name'] in data['matrices']]
    project,matrix=max(candidates,key=lambda pair:len(pair[1]['adjusted']))
    assert matrix['adjusted'],'真实副本没有过程月份，表头滚动保护未覆盖'
    page.set_viewport_size({'width':1761,'height':720})
    open_page(page,server,'process','过程资料')
    control=page.get_by_label('过程资料项目',exact=True)
    control.click()
    control.fill(project['disp'])
    pick_popup_option(page,project['disp'])
    table=page.locator('.process-matrix')
    expect(table.locator('.ag-header-row').first).to_be_visible()
    viewport=table.locator('.ag-body-vertical-scroll-viewport')
    expect(table).to_have_attribute('data-layout-state','ready')
    assert viewport.evaluate('e=>e.scrollHeight>e.clientHeight'),'表区未形成纵向滚动，置顶未覆盖'
    before=table.locator('.ag-header').bounding_box()
    viewport.evaluate('e=>e.scrollTop=e.scrollHeight')
    expect(table.locator('.ag-row[row-id="'+matrix['adjusted'][-1]['ym']+'"]').first).to_be_visible()
    after=table.locator('.ag-header').bounding_box()
    assert viewport.evaluate('e=>e.scrollTop')>0
    assert abs(before['y']-after['y'])<1
    expect(table.get_by_role('columnheader',name='入库',exact=True)).to_be_visible()
    expect(table.get_by_role('columnheader',name='出库',exact=True)).to_be_visible()
    expect(table.get_by_role('columnheader',name='外租包月不含税',exact=True)).to_be_visible()


def test_process_read_grid_dom_budget(server,browser_page,api,projects):
    page,_=browser_page
    data=get(api,'/api/m06/matrix')
    project=max((p for p in projects if p['status']=='active' and p['warehouse_name'] in data['matrices']),
                key=lambda p:len(data['matrices'][p['warehouse_name']]['adjusted']))
    open_page(page,server,'process','过程资料')
    page.goto(server+'/preview/process')
    grid=page.locator('.process-matrix')
    counts=[]
    for current in (None,project):
        if current:
            pick_option(page,'过程资料项目',current['disp'])
        expect(grid).to_have_attribute('data-layout-state','ready')
        expect(grid.locator('input')).to_have_count(0)
        counts.append(page.evaluate("""() => {
          const walker=document.createTreeWalker(document);
          let count=0;
          while(walker.nextNode()) count++;
          return count;
        }"""))
    assert max(counts)<2600, counts
    print(f'过程资料读态 DOM 节点 {counts}（默认项目、月份最多的在建项目），网格输入框 0')


def test_complete_process_input_value_is_readable(server,browser_page,api,projects):
    page,_=browser_page
    project,matrix=sample(api,projects)
    mechanical=get(api,'/api/m06/mech-screen')
    detailed=mechanical['detail_signatures'].get(project['warehouse_name'],{})
    candidates=[(index,key,str(row[key])) for index,row in enumerate(matrix['adjusted']) for key in KEYS
                if row[key] is not None and (row['ym'] not in detailed and key in KEYS[11:]
                or row['material_editable'] and key in KEYS[:10])]
    assert candidates,'真实副本没有金额输入，此可见性保护未覆盖'
    index,key,value=max(candidates,key=lambda item:len(item[2]))
    row=matrix['adjusted'][index]
    label=LABELS[int(key[5:])] if key.startswith('mech_') else ('入库' if key.startswith('in_') else '出库')+key.split('_',1)[1]
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    grid=page.locator('.process-matrix')
    expect(grid).to_have_attribute('data-layout-state','ready')
    grid.locator('.ag-body-vertical-scroll-viewport').evaluate('(e,fraction)=>e.scrollTop=(e.scrollHeight-e.clientHeight)*fraction',index/max(1,len(matrix['adjusted'])-1))
    cell=amount_cell(page,row['ym']+' '+label)
    trigger=cell.get_by_role('button')
    expect(trigger).to_have_text(money(value))
    assert trigger.evaluate('e=>e.scrollWidth<=e.clientWidth'),'完整金额须在读态直接显示'
    trigger.press('Enter')
    field=cell.get_by_role('textbox')
    expect(field).to_be_focused()
    assert Decimal(field.input_value())==Decimal(value)
    field.press('Escape')
    saved(cell,money(value))


def test_real_process_cell_write_and_later_draft(server,browser_page,api,projects,disposable):
    page,_=browser_page
    project,matrix=sample(api,projects)
    mechanical=get(api,'/api/m06/mech-screen')
    row=next(r for r in matrix['adjusted'] if r['ym'] not in mechanical['detail_signatures'].get(project['warehouse_name'],{}))
    keys=[1,2]
    open_page(page,server,'process','过程资料')
    control=page.get_by_label('过程资料项目',exact=True)
    control.click()
    control.fill(project['disp'])
    pick_popup_option(page,project['disp'])
    first=amount_cell(page,row['ym']+' '+LABELS[keys[0]])
    second=amount_cell(page,row['ym']+' '+LABELS[keys[1]])
    pending=[]
    page.route('**/api/m06/mech-cell',lambda route:pending.append(route) if route.request.method=='POST' else route.continue_())
    value=Decimal(str(row['mech_'+str(keys[0])] or 0))+Decimal('1.25')
    with page.expect_request('**/api/m06/mech-cell'):
        replace_amount(first,str(value)).blur()
    replace_amount(second,'2.50')
    assert len(pending)==1
    route=pending.pop()
    response=route.fetch()
    assert response.ok
    route.fulfill(response=response)
    saved(first,money(value))
    expect(second.get_by_role('textbox')).to_have_value('2.50')
    fresh=get(api,'/api/m06/mech-screen')
    assert Decimal(str(fresh['mech'][project['warehouse_name']][row['ym']][keys[0]]))==value


def test_process_mechanical_detail_requires_confirmation_to_edit_and_save(server,browser_page,api,projects,disposable):
    page,_=browser_page
    data=get(api,'/api/m06/matrix')
    mechanical=get(api,'/api/m06/mech-screen')
    project,index,row,key_index=next(
        (p,index,row,key_index) for p in projects if p['warehouse_name'] in data['matrices']
        for index,row in enumerate(data['matrices'][p['warehouse_name']]['adjusted'])
        if row['ym'] in mechanical['detail_signatures'].get(p['warehouse_name'],{})
        for key_index in range(1,6)
        if mechanical['sources'][p['warehouse_name']][row['ym']]['mech_'+str(key_index)]['mode']=='detail'
    )
    warehouse,ym=project['warehouse_name'],row['ym']
    key='mech_'+str(key_index)
    original=mechanical['effective_values'][warehouse][ym][key]
    value=Decimal(original or '0')+Decimal('1.25')
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    grid=page.locator('.process-matrix')
    expect(grid).to_have_attribute('data-layout-state','ready')
    rows=data['matrices'][warehouse]['adjusted']
    grid.locator('.ag-body-vertical-scroll-viewport').evaluate(
        '(e,fraction)=>e.scrollTop=(e.scrollHeight-e.clientHeight)*fraction',index/max(1,len(rows)-1))
    cell=amount_cell(page,ym+' '+LABELS[key_index])
    trigger=cell.get_by_role('button',name=re.compile(r'^编辑'))
    activation=page.get_by_role('dialog',name='确认手填机械费',exact=True)
    writes=[]
    page.on('request',lambda request:writes.append(request.post_data_json)
            if request.method=='POST' and request.url.endswith('/api/m06/mech-cell') else None)
    trigger.click()
    expect(activation).to_contain_text('原金额 '+('未录入' if original is None else money(original)+' 元'))
    expect(grid.locator('input')).to_have_count(0)
    activation.get_by_role('button',name='取消',exact=True).click()
    trigger.press('Enter')
    activation.get_by_role('button',name='继续编辑',exact=True).click()
    field=cell.get_by_role('textbox')
    expect(field).to_be_focused()
    assert field.bounding_box()['height']==28
    assert cell.locator('xpath=ancestor::*[@role="row"][1]').bounding_box()['height']==76
    field.fill(str(value))
    field.press('Enter')
    confirmation=page.get_by_role('dialog',name='确认保存机械费',exact=True)
    expect(confirmation).to_contain_text(f'原金额 {"未录入" if original is None else money(original)+" 元"} → 新金额 {money(value)} 元')
    assert not writes
    confirmation.get_by_role('button',name='取消',exact=True).click()
    expect(trigger).to_have_text(money(value))
    assert not writes
    trigger.click()
    activation.get_by_role('button',name='继续编辑',exact=True).click()
    expect(field).to_have_value(str(value))
    field.press('Enter')
    confirmation.get_by_role('button',name='确认保存',exact=True).click()
    saved(cell,money(value))
    assert len(writes)==1
    assert writes[0]['values']=={key:str(value)}
    assert writes[0]['confirmed'] is True
    fresh=get(api,'/api/m06/mech-screen')
    assert Decimal(fresh['effective_values'][warehouse][ym][key])==value
    assert fresh['sources'][warehouse][ym][key]['mode']=='manual'
    assert fresh['detail_signatures'][warehouse][ym]==mechanical['detail_signatures'][warehouse][ym]


def test_history_material_save_readback_keeps_next_draft(server,browser_page,api,projects,disposable):
    page,_=browser_page
    project,matrix=sample(api,projects)
    used={row['ym'] for row in matrix['adjusted']}
    ym=next(f'{year}-{month:02}' for year in range(2025,1999,-1) for month in range(1,13)
            if f'{year}-{month:02}' <= '2025-11' and f'{year}-{month:02}' not in used)
    open_page(page,server,'process','过程资料')
    control=page.get_by_label('过程资料项目',exact=True)
    control.click()
    control.fill(project['disp'])
    pick_popup_option(page,project['disp'])
    month=page.get_by_label('增加历史月份',exact=True)
    add=page.get_by_role('button',name='增加月份',exact=True)
    month.fill('2025-12')
    expect(add).to_be_disabled()
    month.fill(ym)
    add.click()
    historical_row=page.locator(f'.process-matrix .ag-row[row-id="{ym}"]:has([col-id="in_主辅材"])')
    expect(historical_row.get_by_role('button',name=re.compile(r'^编辑.*(入库|出库)'))).to_have_count(10)
    first=amount_cell(page,ym+' 入库主辅材')
    second=amount_cell(page,ym+' 出库工具')
    pending=[]
    page.route('**/api/m06/material',lambda route:pending.append(route))
    replace_amount(first,'-12.34').blur()
    next_field=replace_amount(second,'22.50')
    assert len(pending)==1
    route=pending.pop()
    response=route.fetch()
    assert response.ok
    route.fulfill(response=response)
    saved(first,'-12.34')
    expect(next_field).to_have_value('22.50')
    page.unroute('**/api/m06/material')
    next_field.press('Enter')
    saved(second,'22.50')
    fresh=get(api,'/api/m06/matrix')['matrices'][project['warehouse_name']]
    for kind in ('raw','adjusted'):
        row=next(row for row in fresh[kind] if row['ym']==ym)
        assert Decimal(str(row['in_主辅材']))==Decimal('-12.34')
        assert Decimal(str(row['out_工具']))==Decimal('22.50')


def test_history_failure_keeps_draft_other_cell_saves_and_blank_differs_from_zero(server,browser_page,api,projects,disposable,preview_screenshot):
    page,_=browser_page
    project,matrix=sample(api,projects)
    used={row['ym'] for row in matrix['adjusted']}
    ym=next(f'{year}-{month:02}' for year in range(2025,1999,-1) for month in range(1,13)
            if f'{year}-{month:02}'<='2025-11' and f'{year}-{month:02}' not in used)
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    page.get_by_label('增加历史月份',exact=True).fill(ym)
    page.get_by_role('button',name='增加月份',exact=True).click()
    bad=amount_cell(page,ym+' 入库主辅材')
    good=amount_cell(page,ym+' 出库工具')
    replace_amount(bad,'abc').blur()
    failure=bad.get_by_role('alert')
    bad_trigger=bad.get_by_role('button',name=re.compile(r'^编辑'))
    expect(failure).to_be_visible()
    expect(bad_trigger).to_have_text('abc')
    page.wait_for_function('selector=>{const c=document.querySelector(selector),error=c?.querySelector(".read-mode-cell-recovery");return error&&error.getBoundingClientRect().bottom<=c.getBoundingClientRect().bottom+1}',arg=f'.process-matrix .ag-row[row-id="{ym}"] [col-id="in_主辅材"]')
    assert failure.bounding_box()['y']+failure.bounding_box()['height']<=bad.bounding_box()['y']+bad.bounding_box()['height']+1
    retry=bad.get_by_role('button',name='重试',exact=True)
    expect(retry).to_be_enabled()
    with page.expect_response('**/api/m06/material') as response:
        retry.click()
    assert not response.value.ok
    expect(failure).to_be_visible()
    expect(bad_trigger).to_have_text('abc')
    replace_amount(good,'12345.6').press('Enter')
    saved(good,'12,345.60')
    expect(failure).to_be_visible()
    expect(bad_trigger).to_have_text('abc')
    matrix=get(api,'/api/m06/matrix')['matrices'][project['warehouse_name']]
    for kind in ('raw','adjusted'):
        row=next(row for row in matrix[kind] if row['ym']==ym)
        assert Decimal(str(row['out_工具']))==Decimal('12345.60')
        assert row['in_主辅材'] is None
    preview_screenshot('process-failed-cell-and-saved-neighbor')
    bad.get_by_role('button',name='取消',exact=True).click()
    saved(bad,'')
    field=activate(good)
    expect(field).to_have_value(str(row['out_工具']))
    box=field.bounding_box()
    offset=field.evaluate('e=>{const s=getComputedStyle(e),c=document.createElement("canvas").getContext("2d");c.font=s.font;return parseFloat(s.paddingRight)+c.measureText("45.60").width}')
    page.mouse.click(box['x']+box['width']-offset,box['y']+box['height']/2)
    cursor=field.evaluate('e=>e.selectionStart')
    raw=field.input_value()
    assert 0<cursor<len(raw),'鼠标点金额中部后，输入位置应仍在中部'
    field.press('9')
    expect(field).to_have_value(raw[:cursor]+'9'+raw[cursor:])
    replace_amount(good,'').press('Enter')
    saved(good,'')
    replace_amount(bad,'0').press('Enter')
    saved(bad,'0.00')
    expect(failure).to_have_count(0)
    mech=amount_cell(page,ym+' '+LABELS[1])
    replace_amount(mech,'0').press('Enter')
    saved(mech,'0.00')
    assert Decimal(get(api,'/api/m06/mech-screen')['effective_values'][project['warehouse_name']][ym]['mech_1'])==0
    replace_amount(mech,'').press('Enter')
    saved(mech,'')
    assert get(api,'/api/m06/mech-screen')['effective_values'][project['warehouse_name']][ym]['mech_1'] is None
    matrix=get(api,'/api/m06/matrix')['matrices'][project['warehouse_name']]
    for kind in ('raw','adjusted'):
        row=next(row for row in matrix[kind] if row['ym']==ym)
        assert row['out_工具'] is None
        assert row['mech_1'] is None
        assert Decimal(str(row['in_主辅材']))==0
    expect(page.locator('.ant-message-notice')).to_have_count(0)


def test_process_unknown_receipt_keeps_submission_context_and_never_retries_itself(server,browser_page,api,projects,disposable):
    page,_=browser_page
    project,matrix=sample(api,projects)
    used={row['ym'] for row in matrix['adjusted']}
    ym=next(f'{year}-{month:02}' for year in range(2025,1999,-1) for month in range(1,13)
            if f'{year}-{month:02}'<='2025-11' and f'{year}-{month:02}' not in used)
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    page.get_by_label('增加历史月份',exact=True).fill(ym)
    page.get_by_role('button',name='增加月份',exact=True).click()
    writes=[]
    def lose_receipt(route):
        response=route.fetch()
        assert response.ok
        writes.append(route.request.post_data_json)
        route.abort('failed')
    page.route('**/api/m06/material',lose_receipt)
    cell=amount_cell(page,ym+' 入库主辅材')
    replace_amount(cell,'789.12').press('Enter')
    panel=page.locator('.process-uncertain')
    expect(panel).to_contain_text('保存结果待核实')
    expect(panel).to_contain_text(project['disp']+'，'+ym+' 入库主辅材')
    trigger=cell.get_by_role('button',name=re.compile(r'^编辑'))
    expect(trigger).to_be_disabled()
    cell.get_by_role('button',name='取消',exact=True).click()
    expect(panel).to_be_visible()
    expect(trigger).to_be_disabled()
    expect(amount_cell(page,ym+' 出库工具').get_by_role('button')).to_be_disabled()
    other=next(p for p in projects if p['warehouse_name']!=project['warehouse_name'] and p['warehouse_name'] in get(api,'/api/m06/matrix')['matrices'])
    control=page.get_by_label('过程资料项目',exact=True)
    control.click()
    control.fill(other['disp'])
    pick_popup_option(page,other['disp'])
    expect(panel).to_contain_text(project['disp']+'，'+ym+' 入库主辅材')
    page.get_by_role('button',name='重读核对',exact=True).click()
    resume=page.get_by_role('button',name='已核对，保留输入继续',exact=True)
    expect(resume).to_be_enabled()
    resume.click()
    expect(panel).to_have_count(0)
    control.click()
    control.fill(project['disp'])
    pick_popup_option(page,project['disp'])
    saved(cell,'789.12')
    activate(cell).blur()
    page.wait_for_load_state('networkidle')
    expect(panel).to_have_count(0)
    assert len(writes)==1
    row=next(row for row in get(api,'/api/m06/matrix')['matrices'][project['warehouse_name']]['adjusted'] if row['ym']==ym)
    assert Decimal(str(row['in_主辅材']))==Decimal('789.12')


def test_unknown_receipt_does_not_rebase_a_later_draft_over_another_write(server,browser_page,api,projects,disposable):
    page,_=browser_page
    project,matrix=sample(api,projects)
    used={row['ym'] for row in matrix['adjusted']}
    ym=next(f'{year}-{month:02}' for year in range(2025,1999,-1) for month in range(1,13)
            if f'{year}-{month:02}'<='2025-11' and f'{year}-{month:02}' not in used)
    open_page(page,server,'process','过程资料')
    pick_option(page,'过程资料项目',project['disp'])
    page.get_by_label('增加历史月份',exact=True).fill(ym)
    page.get_by_role('button',name='增加月份',exact=True).click()
    cell=amount_cell(page,ym+' 入库主辅材')
    held=[]
    page.route('**/api/m06/material',lambda route:held.append(route))
    with page.expect_request('**/api/m06/material'):
        replace_amount(cell,'100.00').press('Enter')
    replace_amount(cell,'200.00')
    assert len(held)==1
    route=held.pop()
    response=route.fetch()
    assert response.ok
    route.abort('failed')
    panel=page.locator('.process-uncertain')
    expect(panel).to_contain_text('本次输入：100.00')
    page.unroute('**/api/m06/material')
    response=api.post('/api/m06/material',json={'warehouse':project['warehouse_name'],'ym':ym,'column':'in_主辅材','value':'300.00','expected':'100.00'})
    assert response.is_success
    page.get_by_role('button',name='重读核对',exact=True).click()
    resume=page.get_by_role('button',name='已核对，保留输入继续',exact=True)
    expect(resume).to_be_enabled()
    resume.click()
    with page.expect_response('**/api/m06/material') as response:
        cell.get_by_role('button', name='重试', exact=True).click()
    assert not response.value.ok
    expect(cell.get_by_role('button',name=re.compile(r'^编辑'))).to_have_text('200.00')
    expect(cell.get_by_role('alert')).to_contain_text('其他操作')
    row=next(row for row in get(api,'/api/m06/matrix')['matrices'][project['warehouse_name']]['adjusted'] if row['ym']==ym)
    assert Decimal(str(row['in_主辅材']))==Decimal('300.00')


def test_difference_first_visible_frame_has_final_geometry(server,browser_page,api,projects):
    page,_=browser_page
    data=get(api,'/api/m06/matrix')
    project=next(p for p in projects if p['warehouse_name'] in data['matrices'] and not data['matrices'][p['warehouse_name']]['diffs'])
    page.set_viewport_size({'width':2560,'height':1080})
    page.add_init_script("""window.__nativeFrames=[];function nativeFrame(){
      const e=document.querySelector('.process-matrix'),card=document.querySelector('.process-page');
      if(e?.checkVisibility({checkVisibilityCSS:true})&&window.__nativeFrames.length<30)
        window.__nativeFrames.push(JSON.stringify({table:e.offsetWidth,card:card.offsetWidth,
          widths:[...e.querySelectorAll('.ag-header-cell')].map(c=>c.getBoundingClientRect().width)}));
      if(window.__nativeFrames.length<30)requestAnimationFrame(nativeFrame);}nativeFrame();""")
    open_page(page,server,'process','过程资料')
    page.wait_for_function('window.__nativeFrames.length>=30')
    native=page.evaluate('window.__nativeFrames')
    assert len(set(native))==1,native
    page.set_viewport_size({'width':1280,'height':720})
    pick_option(page,'过程资料项目',project['disp'])
    page.evaluate("""window.__differenceFrames=[];
      function sample(){const e=document.querySelector('.process-grid');
        if(e&&e.checkVisibility({checkVisibilityCSS:true}))window.__differenceFrames.push({
          height:e.offsetHeight,header:e.querySelector('.ag-header')?.offsetHeight,
          widths:[...e.querySelectorAll('.ag-header-cell')].map(c=>c.offsetWidth)});
        if(window.__differenceFrames.length<30)requestAnimationFrame(sample);}sample();""")
    page.locator('.process-tabs label').filter(has_text='差异表').click()
    page.wait_for_function('window.__differenceFrames.length>=30')
    frames=page.evaluate('window.__differenceFrames')
    assert len(frames[0]['widths'])==12,frames
    assert len({str(frame) for frame in frames})==1,frames


@pytest.mark.parametrize('count', [100, 101])
def test_difference_viewport_at_auto_height_boundary(server, browser_page, api, projects, count):
    page, _ = browser_page
    data = get(api, '/api/m06/matrix')
    project = next(p for p in projects if p['warehouse_name'] in data['matrices'])
    warehouse = project['warehouse_name']
    data['matrices'][warehouse].update(
        diffs=[{'id': i, 'doc_no': f'DJ{i}', 'seq': '1', 'material': '钢材', 'warehouse': warehouse,
                'before': '1.00', 'after': '2.00', 'delta': '1.00', 'remark': '', 'operator': '', 'at': ''}
               for i in range(1, count + 1)],
        diff_totals={'before': str(count), 'after': str(2 * count), 'delta': str(count)},
    )
    page.route('**/api/m06/matrix', lambda route: route.fulfill(json=data))
    open_page(page, server, 'process', '过程资料')
    pick_option(page, '过程资料项目', project['disp'])
    page.locator('.process-tabs .ant-segmented-item').nth(2).click()
    grid = page.locator('.process-grid')
    expect(grid).to_have_attribute('data-layout-state', 'ready')
    links = grid.get_by_role('link', name='定位原行')
    if count == 100:
        expect(links).to_have_count(count)
        expect(grid.locator('.ag-root')).to_have_class(re.compile(r'\bag-layout-auto-height\b'))
    else:
        assert 0 < links.count() < count
        grid.locator('.ag-grid-viewport').evaluate('e => e.scrollTop = e.scrollHeight')
        expect(grid.locator('.ag-row-pinned [col-id="delta"]')).to_be_in_viewport()
    last = grid.locator(f'a[href$="/inventory?row={count}"]')
    last.focus()
    expect(last).to_be_in_viewport()
    last.press('Enter')
    expect(page).to_have_url(re.compile(rf'/inventory\?row={count}$'))
    expect(page.locator('.inventory-grid[data-layout-state="ready"]')).to_be_visible()
