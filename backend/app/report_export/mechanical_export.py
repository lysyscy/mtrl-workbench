"""Saved mechanical snapshots in the three-sheet monthly layout, with cached formulas."""
from copy import copy
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from app.core.errors import MustReportError
from app.core.money import to_money
from app.mod06_proc.workbench_view import company_rows
from app.report_export.resources import MECHANICAL_TEMPLATE, require_template
from app.report_export.save import Formula, save_workbook, set_formula

MONEY_FIELDS = {'amount', 'rate', 'net', 'qty', 'plan', 'used'}
ZERO_FIELDS = ('device', 'spec', 'unit', 'qty', 'rate', 'amount', 'tax', 'net',
               'date', 'use', 'team', 'reviewer', 'vendor', 'plate', 'memo')
MONTHLY_FIELDS = ('device', 'spec', 'unit', 'plan', 'used', 'rate', 'amount',
                  'date', 'vendor', 'reviewer', 'tax', 'memo')
CATEGORY_COLUMNS = {'zero': 'mech_2', 'monthly': 'mech_3', 'internal': 'mech_1'}


def numeric(value):
    if value in (None, ''):
        return None
    try:
        result = Decimal(str(value))
        if not result.is_finite():
            raise InvalidOperation
        return result
    except (InvalidOperation, ValueError) as exc:
        raise MustReportError('报表含有无效金额，请回编辑页核对') from exc


def put(sheet, row, col, value, *, number=False):
    cell = sheet.cell(row, col)
    if number:
        cell.value = numeric(value)
    else:
        cell.value = '' if value is None else str(value)
        cell.data_type = 's'
    return cell


def append_row(sheet, row, values, styles, numeric_cols=()):
    for col, value in enumerate(values, 1):
        cell = put(sheet, row, col, value, number=col in numeric_cols)
        cell._style = copy(styles[col - 1])
    sheet.row_dimensions[row].height = 22.5
    sheet.row_dimensions[row].hidden = False
    sheet.row_dimensions[row].outlineLevel = 0


def amount(data, wh, ym, column):
    return next((r['values'].get(column) for r in data['effective']
                 if r['warehouse'] == wh and r['ym'] == ym), None)


def sum_formula(sheet, row, col, rows, *, empty_zero=False, require_complete=False, project_subtotal=False):
    rows = list(rows)
    cells = [sheet.cell(r, col) for r in rows]
    values = [c.value.result if isinstance(c.value, Formula) else numeric(c.value) for c in cells]
    result = sum((v for v in values if v is not None), Decimal(0))
    if not empty_zero and not any(v is not None for v in values):
        result = None
    if require_complete and any(v is None for v in values):
        result = None
    if not rows:
        set_formula(sheet.cell(row, col), Formula('=0' if empty_zero else '=""', result))
        return result
    if rows and rows == list(range(rows[0], rows[-1] + 1)):
        refs = f'{get_column_letter(col)}{rows[0]}:{get_column_letter(col)}{rows[-1]}'
    else:
        refs = ','.join(c.coordinate for c in cells) or '0'
    expression = f'SUM({refs})'
    if project_subtotal:
        expression = f'ROUND({expression},2)'
        if result is not None:
            result = to_money(result)
    set_formula(sheet.cell(row, col), Formula(
        f'={expression}' if empty_zero else
        f'=IF(COUNT({refs})<{len(values)},"",{expression})' if require_complete else
        f'=IF(COUNT({refs})=0,"",{expression})', result))
    return result


def build(data):
    ym = data.get('ym', '')
    if len(ym) != 7 or not data.get('projects'):
        raise MustReportError('请选择报表月份和至少一个项目')
    wb = load_workbook(require_template(MECHANICAL_TEMPLATE))

    wb.remove(wb.worksheets[3])
    styles = {i: {r: [copy(sheet.cell(r, c)._style) for c in range(1, width + 1)]
                  for r in rows} for i, (sheet, rows, width) in enumerate(zip(
                      wb, ((6, 7), (5, 6, 7), (5, 6, 7)), (15, 17, 15), strict=True))}
    summary = wb.worksheets[0]
    notes = [([summary.cell(r, c).value for c in range(1, 16)],
              [copy(summary.cell(r, c)._style) for c in range(1, 16)],
              summary.row_dimensions[r].height)
             for r in range(8, summary.max_row + 1) if summary.cell(r, 1).value]
    for sheet in wb:
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str) and '2026年9月' in cell.value:
                    cell.value = cell.value.replace('2026年9月', f'{ym[:4]}年{int(ym[5:])}月')
    for sheet, header in zip(wb.worksheets[:3], (5, 4, 4), strict=False):
        for merged in list(sheet.merged_cells.ranges):
            if merged.min_row > header:
                sheet.unmerge_cells(str(merged))
        sheet.delete_rows(header + 1, sheet.max_row - header)
    put(summary, 5, 7, '累计周材费')
    put(summary, 5, 12, '当月周材费')
    summary.row_dimensions[5].height = 33
    for i, project in enumerate(company_rows(data), 6):
        append_row(summary, i, project['values'], styles[0][6], range(5, 15))
    total_row = 6 + len(data['projects'])
    append_row(summary, total_row, [None] * 15, styles[0][7])
    put(summary, total_row, 1, '合计')
    summary.merge_cells(start_row=total_row, start_column=1, end_row=total_row, end_column=2)
    for col in range(5, 15):
        sum_formula(summary, total_row, col, range(6, total_row))
    for row, (values, note_styles, height) in enumerate(notes, total_row + 1):
        append_row(summary, row, values, note_styles)
        summary.row_dimensions[row].height = height
        summary.merge_cells(start_row=row, start_column=1, end_row=row, end_column=15)
    for sheet_index, category, fields, total_col, net_col in (
            (1, 'zero', ZERO_FIELDS, 7, 9), (2, 'monthly', MONTHLY_FIELDS, 8, 15)):
        sheet = wb.worksheets[sheet_index]
        sheet.freeze_panes = None
        row_no = 5
        groups = []
        net_groups = []
        for group_no, project in enumerate(data['projects'], 1):
            wh = project['warehouse']
            detail = next((r for r in data['details'] if r['warehouse'] == wh and r['category'] == category), None)
            rows = detail['rows'] if detail else []
            gross = detail['totals']['gross'] if detail else None
            net = detail['totals']['net'] if detail else None
            group_row = row_no

            groups.append(group_row)
            if gross is not None:
                net_groups.append(group_row)
            append_row(sheet, row_no, [None] * len(styles[sheet_index][5]), styles[sheet_index][5])
            put(sheet, row_no, 1, group_no, number=True)
            put(sheet, row_no, 2, project['name'])
            sheet.merge_cells(start_row=row_no, start_column=2, end_row=row_no, end_column=3)
            put(sheet, row_no, total_col, gross, number=True)
            put(sheet, row_no, net_col, net, number=True)
            row_no += 1
            for n, row in enumerate(rows, 1):
                values = [n] + [row.get(field) for field in fields]
                if category == 'monthly':
                    # M preserves the original report note; plate remains separate in the system.
                    values += [None, row.get('net')]
                numeric_cols = [1] + [i + 2 for i, field in enumerate(fields) if field in {'amount', 'rate', 'net'}]
                for i, field in enumerate(fields, 2):
                    if field in {'qty', 'plan', 'used'} and row.get(field) not in (None, ''):
                        try:
                            numeric(row[field])
                            numeric_cols.append(i)
                        except MustReportError:
                            pass
                if category == 'monthly':
                    numeric_cols += [15]
                append_row(sheet, row_no, values, styles[sheet_index][6], numeric_cols)
                if category == 'zero':
                    sheet.cell(row_no, 10).number_format = '@'
                row_no += 1
            for col in (total_col, net_col):
                included = [group_row + index + 1 for index, item in enumerate(rows)
                            if item.get('amount') is not None] if col == net_col else range(group_row + 1, row_no)
                sum_formula(sheet, group_row, col, included, require_complete=col == net_col, project_subtotal=True,
                            empty_zero=bool(detail and not rows and numeric(detail['totals'].get('gross')) == 0))
            effective = amount(data, wh, ym, CATEGORY_COLUMNS[category])
            if (detail and effective is not None and numeric(effective) == numeric(gross)
                    and sheet.cell(group_row, total_col).value.result == numeric(effective)):
                reference = f"'{sheet.title}'!{get_column_letter(total_col)}{group_row}"
                set_formula(summary.cell(group_no + 5, 10 if category == 'zero' else 11),
                            Formula(f'={reference}', numeric(effective)))
        append_row(sheet, row_no, [None] * len(styles[sheet_index][7]), styles[sheet_index][7])
        put(sheet, row_no, 1, '合计')
        sheet.merge_cells(start_row=row_no, start_column=1, end_row=row_no, end_column=6)
        for col in (total_col, net_col):
            sum_formula(sheet, row_no, col, net_groups if col == net_col else groups,
                        require_complete=col == net_col)
    for sheet, max_col in zip(wb, (15, 16, 15), strict=True):
        sheet.print_area = f'A1:{get_column_letter(max_col)}{sheet.max_row}'
    return wb


def export(data, output_dir):
    wb = build(data)
    return save_workbook(wb, Path(output_dir) / f'机械费报表-{data["ym"]}-{uuid4().hex[:12]}.xlsx')
