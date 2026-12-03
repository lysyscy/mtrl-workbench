"""Protect the three monthly sheets, their confirmed values and frozen exports."""

from copy import deepcopy
from decimal import Decimal
from openpyxl import load_workbook

from app.report_export import mechanical_export as export


def sample():
    return {'ym': '2026-09', 'projects': [{'warehouse': '甲', 'name': '甲项目'}],
            'effective': [{'warehouse': '甲', 'ym': '2026-09', 'values': {'mech_2': '100.00', 'mech_3': '0.00'}}],
            'summary': [{'warehouse': '甲', 'ym': '2026-09', 'start_year': 2024, 'start_month': 3, 'cumulative': {'zero': '150.00', 'monthly': '0.00', 'internal': '0.00', 'company': None}}],
            'histories': [{'warehouse': '甲', 'i6': '10.00', 'annual_rows': [], 'meta_at': {'2026-09': {'year': 2025, 'month': 1}}}],
            'details': [{'warehouse': '甲', 'ym': '2026-09', 'category': 'zero', 'issues': [],
                         'totals': {'gross': '99.00', 'net': '96.1165048543689'},
                         'rows': [{'device': '=HYPERLINK("bad")', 'amount': '99.00', 'rate': '99.00', 'net': '96.1165048543689',
                                   'qty': '2小时', 'tax': '3%专票', 'date': '8.21', 'plate': '原文', 'memo': '备注'}]}],
            'i8': [], 'reconciliations': []}


def test_three_monthly_sheets_values_layout_and_missing_state(tmp_path):
    data = sample()
    wb = export.build(data)
    assert wb.sheetnames == ['工程公司汇总表', '零租设备月报表', '包月外租设备月报']
    summary, zero, monthly = wb.worksheets
    assert summary['G5'].value == '累计周材费' and summary['L5'].value == '当月周材费'
    assert summary['G6'].value is None and summary['L6'].value is None
    assert summary['J6'].value == Decimal('100.00')
    assert summary['E6'].value == Decimal('150.00')
    assert summary['C6'].value == '2024'
    assert summary['D6'].value == '3'
    assert zero['E6'].value == '2小时'
    assert zero['J6'].value == '8.21'
    assert zero['B6'].data_type == 's'
    assert zero['I6'].value == Decimal('96.1165048543689')
    assert monthly['O4'].value == '不含税价'
    assert monthly['A6'].value == '合计'
    assert all(str(s.print_area) and s.print_title_rows for s in wb)
    assert all(not s.row_dimensions[row].hidden for s in wb for row in range(5 if s is zero or s is monthly else 2, s.max_row + 1))
    assert zero.freeze_panes is None and monthly.freeze_panes is None
    wb.close()


def test_company_rows_match_excel_initial_values_and_leave_unknowns_blank():
    data = sample()
    rows = export.company_rows(data)
    assert rows == [{'warehouse': '甲', 'values': ['1', '甲项目', '2024', '3', '150.00', '0.00', None,
                                                '0.00', None, '100.00', '0.00', None, None, None, None]}]
    wb = export.build(data)
    values = [cell.value.result if isinstance(cell.value, export.Formula) else cell.value for cell in wb.worksheets[0][6]]
    assert [str(value) for value in values[:4]] == rows[0]['values'][:4]
    assert [export.numeric(value) for value in values[4:14]] == [export.numeric(value) for value in rows[0]['values'][4:14]]
    assert values[14] == '' and rows[0]['values'][14] is None
    wb.close()


def test_second_export_does_not_modify_first_workbook(tmp_path):
    data = sample()
    path = export.export(data, tmp_path)
    before = path.read_bytes()
    changed = deepcopy(data)
    changed['effective'][0]['values']['mech_2'] = '200.00'
    second = export.export(changed, tmp_path)
    assert second != path and path.read_bytes() == before
    wb = load_workbook(path, data_only=True)
    newer = load_workbook(second, data_only=True)
    try:
        assert wb.sheetnames == ['工程公司汇总表', '零租设备月报表', '包月外租设备月报']
        assert [sheet[cell].value for sheet, cell in zip(wb, ['B6', 'B5', 'B5'], strict=True)] == ['甲项目'] * 3
        assert wb.worksheets[0]['J6'].value == 100
        assert newer.worksheets[0]['J6'].value == 200
        assert not any('忽略' in str(cell.value) for sheet in wb for row in sheet for cell in row)
    finally:
        newer.close()
        wb.close()


def test_monthly_hidden_net_column_survives_empty_template_cells():
    data = sample()
    data['details'].append({'warehouse': '甲', 'ym': '2026-09', 'category': 'monthly',
                            'totals': {'gross': '100.00', 'net': '100.00'}, 'issues': [],
                            'rows': [{'device': '升降平台', 'amount': '100', 'net': '100',
                                      'tax': '普票', 'memo': '原备注', 'date': '8月1日'}]})
    wb = export.build(data)
    monthly = wb.worksheets[2]
    assert monthly['O6'].value == Decimal('100')
    assert monthly['M6'].value == '原备注'
    assert monthly['I6'].value == '8月1日'
    assert monthly['O4'].value == '不含税价'
    wb.close()


def test_unknown_net_does_not_export_a_partial_project_or_sheet_total():
    data=sample()
    data['details'][0]['rows'].append({'device':'待补税率设备','amount':'50.00','net':None})
    data['details'][0]['totals']={'gross':'149.00','net':None}
    wb=export.build(data)
    zero=wb.worksheets[1]
    assert zero['G5'].value.result==Decimal('149.00')
    assert zero['I5'].value.result is None
    assert zero.cell(zero.max_row,9).value.result is None
    wb.close()


def test_missing_big_table_start_date_does_not_fall_back_to_history():
    data = sample()
    data['summary'][0].update(start_year=None, start_month=None)
    wb = export.build(data)
    assert wb.worksheets[0]['C6'].value == '' and wb.worksheets[0]['D6'].value == ''
    wb.close()
