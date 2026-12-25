"""Remembered project scopes and actual workbook downloads."""
from decimal import Decimal
from io import BytesIO
import re
import openpyxl
from urllib.parse import parse_qs,urlparse
from zipfile import ZipFile
from playwright.sync_api import expect
from test_preview import server as server, browser_page as browser_page
from live_data import get, ledger_sample, open_page
from test_ledger import open_sample


def test_real_ledger_export_scope_is_independent_and_downloads(server,browser_page,api,projects,tmp_path):
    page,_=browser_page;project,_,_,_=ledger_sample(api,projects);open_sample(page,server,project)
    page.get_by_role('button',name='逐月台账导出…',exact=True).click();dialog=page.locator('.ledger-export-dialog')
    expect(dialog).to_be_visible();dialog.get_by_role('button',name='全不选',exact=True).click();dialog.get_by_role('checkbox',name=project['disp'],exact=True).check()
    with page.expect_request(lambda request:'/api/m05/ledger/export?' in request.url) as requested,page.expect_download() as event:
        dialog.get_by_role('button',name='保存到本地',exact=True).click()
    params=parse_qs(urlparse(requested.value.url).query);assert params['projects']==[project['warehouse_name']]
    path=tmp_path/'ledger.xlsx';event.value.save_as(path);workbook=openpyxl.load_workbook(path,data_only=True);assert set(workbook.sheetnames)=={'辅材','机械','特殊费用月报表'}
    assert workbook['辅材']['A1'].value==project['disp']+'辅材欠款'
    assert workbook['特殊费用月报表']['A1'].value==project['disp']+'费用汇总表'
    workbook.close()
    page.get_by_role('button',name='总欠款汇总导出…',exact=True).click();dialog=page.locator('.ledger-export-dialog')
    dialog.get_by_role('button',name='全不选',exact=True).click();expect(dialog.get_by_role('button',name='保存到本地',exact=True)).to_be_disabled();dialog.get_by_role('button',name='关闭',exact=True).click()
    page.get_by_role('button',name='逐月台账导出…',exact=True).click();expect(dialog.get_by_role('checkbox',name=project['disp'],exact=True)).to_be_checked()
    dialog.get_by_role('button',name='关闭',exact=True).click()


def test_real_process_export_remembers_selection_and_order(server, browser_page, api, projects):
    page, _ = browser_page
    matrix = get(api, '/api/m06/matrix')
    by_warehouse = {project['warehouse_name']: project for project in reversed(projects) if project['warehouse_name']}
    candidates = [by_warehouse[key] for key in matrix['projects'] if key in by_warehouse]
    assert len(candidates) >= 2, '真实副本缺少两个已建档且有过程资料的项目'
    first, second = candidates[:2]
    open_page(page, server, 'process', '过程资料')
    trigger = page.get_by_role('button', name='批量导出（先选项目）…', exact=True)
    trigger.click()
    dialog = page.get_by_role('dialog', name='批量导出，表② 调整后表', exact=True)
    dialog.get_by_role('button', name='全选', exact=True).click()
    dialog.get_by_role('button', name='全不选', exact=True).click()
    expect(dialog.get_by_role('button', name='保存到本地', exact=True)).to_be_disabled()
    for project in (first, second):
        dialog.get_by_role('checkbox', name=project['disp'], exact=True).check()
    dialog.get_by_role('button', name=f"下移{first['disp']}", exact=True).click()
    dialog.get_by_role('button', name='关闭', exact=True).click()

    page.reload()
    export_keys = [f'{direction}_{category}' for direction in ('in','out')
                   for category in ('主辅材','工具','劳保','临时设施','周转材料')]
    export_keys.extend(f'mech_{index}' for index in range(6))
    for tab, label in enumerate(('表① 原始表', '表② 调整后表', '差异表')):
        page.locator('.process-tabs label').filter(has_text=label).click()
        trigger.click()
        dialog = page.get_by_role('dialog', name=f'批量导出，{label}', exact=True)
        expect(dialog.get_by_text('已选 2 个项目', exact=True)).to_be_visible()
        checkboxes = dialog.get_by_role('checkbox')
        for index, project in enumerate((second, first)):
            expect(checkboxes.nth(index)).to_have_accessible_name(project['disp'])
            expect(checkboxes.nth(index)).to_be_checked()

        with page.expect_request('**/api/m06/export?*') as request, page.expect_download() as download:
            dialog.get_by_role('button', name='保存到本地', exact=True).click()
        assert parse_qs(urlparse(request.value.url).query) == {
            'projects': [f"{second['warehouse_name']},{first['warehouse_name']}"], 'tab': [str(tab)],
        }
        with ZipFile(download.value.path()) as archive:
            assert len(archive.namelist()) == 2
            for name, project in zip(archive.namelist(), (second, first), strict=True):
                assert name.startswith(project['disp'] + '_') and name.endswith('.xlsx')
                workbook = openpyxl.load_workbook(BytesIO(archive.read(name)), data_only=True)
                try:
                    assert workbook.sheetnames == ['汇总表']
                    sheet = workbook['汇总表']
                    assert sheet['A1'].value == project['disp']+'材料机械消耗汇总表'
                    rows = [row for row in sheet.values if re.fullmatch(r'\d{4}-\d{2}', str(row[1]))]
                    source = matrix['matrices'][project['warehouse_name']]
                    assert [row[1] for row in rows] == [row['ym'] for row in source['raw']]
                    for index, (actual, raw, adjusted) in enumerate(zip(rows, source['raw'], source['adjusted'], strict=True), 1):
                        assert actual[0] == index
                        for column, key in enumerate(export_keys, 2):
                            if tab == 2:
                                amount = Decimal(str(adjusted[key] or 0))-Decimal(str(raw[key] or 0))
                            else:
                                value = (raw if tab == 0 else adjusted)[key]
                                amount = None if value is None else Decimal(str(value))
                            if amount == 0 and (tab == 2 or key != 'mech_0'):
                                amount = None
                            assert (None if actual[column] is None else Decimal(str(actual[column]))) == amount
                finally:
                    workbook.close()


def test_notice_excel_downloads_the_filtered_rows_with_one_click(server,browser_page,api,tmp_path):
    page,_=browser_page
    rows=get(api,'/api/m03/notice-list',period='')['items']
    row=next(r for r in rows if r['bill_no'].startswith('FKTZS') and not r['is_excluded'] and not r['is_revoked']
             and r['pay_status']=='未付清' and sum(other['bill_no']==r['bill_no'] for other in rows)==1)
    open_page(page,server,'notices','付款通知书')
    page.get_by_label('通知书搜索',exact=True).fill(row['bill_no'])
    expect(page.get_by_label(f"勾选{row['bill_no']}",exact=True)).to_be_visible()
    with page.expect_request('**/api/m03/notices/export') as request,page.expect_download() as download:
        page.get_by_role('button',name='导出 Excel',exact=True).click()
    assert request.value.post_data_json == {'ids': [row['notice_id']]}
    expect(page.get_by_role('dialog')).to_have_count(0)
    path=tmp_path/'notices.xlsx'
    download.value.save_as(path)
    workbook=openpyxl.load_workbook(path,read_only=True,data_only=True)
    try:
        assert any(cell == row['bill_no'] for cells in workbook.active.values for cell in cells)
    finally:
        workbook.close()
