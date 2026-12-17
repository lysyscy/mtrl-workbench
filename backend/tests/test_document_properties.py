"""Workbook layout, delivery links, and payment terms preserve the input facts."""

import string
from decimal import Decimal
from io import BytesIO

import pytest
from hypothesis import given, settings, strategies as st
from openpyxl import Workbook, load_workbook

from app.core.errors import MustReportError
from app.mod07_setl.importer import parse_rows
from app.mod11_jc.domain import remark_payment_proposal
from app.mod13_oilcard.delivery import DeliveryError, link_token
from app.report_export.mechanical_export import build as build_mechanical
from app.report_export.save import workbook_bytes

from tests.test_payment_ledger_properties import cents, yuan


REQUIRED = ("仓库", "资源编码", "期初金额", "收金额", "发金额", "结存金额")
HEADERS = (*REQUIRED, "资源名称", "结存数量")
AMOUNTS = ("begin_amt", "in_amt", "out_amt", "end_amt")


def _source_workbook(headers, details, *, group, blank_rows, missing_warehouse=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "报表1"
    for index in range(1, len(headers) + 1, 2):
        sheet.cell(1, index, f"{group}{index}")
        if index < len(headers):
            sheet.merge_cells(start_row=1, start_column=index, end_row=1, end_column=index + 1)
    sheet.append(headers)
    for index, amounts in enumerate(details):
        values = dict(zip(REQUIRED[2:], (str(yuan(n)) for n in amounts), strict=True))
        values.update({"仓库": None if missing_warehouse and index == 0 else f"明细仓{index}",
                       "资源编码": f"WL-{index}", "资源名称": f"材料{index}", "结存数量": index + 1})
        sheet.append([values[header] for header in headers])
        for _ in range(blank_rows):
            sheet.append([None] * len(headers))
    totals = {header: "9999.99" for header in REQUIRED[2:]} | {"仓库": "合计", "资源编码": "合计编号"}
    sheet.append([totals.get(header) for header in headers])
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


@settings(max_examples=30, deadline=None, derandomize=True)
@given(
    headers=st.permutations(HEADERS),
    details=st.lists(
        st.tuples(st.integers(1, 99_999), *(st.integers(-99_999, 99_999) for _ in range(3))),
        min_size=1, max_size=4,
    ),
    group=st.sampled_from(["月报分组", "库存统计", "账簿"]),
    blank_rows=st.integers(0, 2),
    drop=st.sampled_from(REQUIRED),
)
def test_merged_header_permutation_preserves_details_and_rejects_incomplete_input(
    headers, details, group, blank_rows, drop
):
    def generate(columns, **kwargs):
        return _source_workbook(columns, details, group=group, blank_rows=blank_rows, **kwargs)

    period = "2025-12"
    actual = parse_rows(generate(headers), ym=period)
    assert actual == [
        {
            "ym": period, "warehouse_name": f"明细仓{index}", "resource_code": f"WL-{index}",
            "resource_name": f"材料{index}", "end_qty": Decimal(index + 1),
            **dict(zip(AMOUNTS, map(yuan, amounts), strict=True)),
        }
        for index, amounts in enumerate(details)
    ]
    for broken in (
        generate([header for header in headers if header != drop]),
        generate(headers, missing_warehouse=True),
    ):
        with pytest.raises(MustReportError):
            parse_rows(broken, ym=period)


def _mechanical_workbook(facts, period):
    projects = []
    effective = []
    details = []
    for index, (zero, monthly) in facts.items():
        warehouse = f"性质仓{index}"
        projects.append({"warehouse": warehouse, "name": f"合成项目{index}"})
        values = {}
        for category, key, entries in (("zero", "mech_2", zero), ("monthly", "mech_3", monthly)):
            if entries is None:
                continue
            gross = sum(net + tax for net, tax in entries)
            values[key] = yuan(gross)
            details.append({
                "warehouse": warehouse, "category": category,
                "totals": {"gross": yuan(gross), "net": yuan(sum(net for net, _ in entries))},
                "rows": [{"device": f"{category}-{index}-{line}", "amount": yuan(net + tax), "net": yuan(net)}
                         for line, (net, tax) in enumerate(entries)],
            })
        effective.append({"warehouse": warehouse, "ym": period, "values": values})
    built = build_mechanical({"ym": period, "projects": projects, "effective": effective, "details": details})
    try:
        return load_workbook(BytesIO(workbook_bytes(built)), data_only=True)
    finally:
        built.close()


def _visible_cents(value):
    return None if value in (None, "") else cents(value)


def _check_mechanical_workbook(facts, period):
    book = _mechanical_workbook(facts, period)
    try:
        summary, *details = book.worksheets
        total_row = 6 + len(facts)
        assert summary.cell(total_row, 1).value == "合计"
        assert all(cell in (None, "") for row in summary.iter_rows(
            min_row=total_row + 1, min_col=2, values_only=True,
        ) for cell in row)
        for index, sheet in enumerate(details):
            gross_col, net_col = ((6, 8), (7, 14))[index]
            expected_detail = []
            expected_summary = []
            for key, categories in facts.items():
                entries = categories[index]
                subtotal = None if entries is None else sum(net + tax for net, tax in entries)
                net_subtotal = None if entries is None else sum(net for net, _ in entries)
                expected_summary.append((f"合成项目{key}", subtotal))
                expected_detail.append((f"合成项目{key}", subtotal, net_subtotal))
                name = ("zero", "monthly")[index]
                expected_detail.extend((f"{name}-{key}-{line}", net + tax, net)
                                       for line, (net, tax) in enumerate(entries or ()))
            present = [total for _, total in expected_summary if total is not None]
            total = sum(present) if present else None
            net_total = sum(net for categories in facts.values() for net, _ in categories[index] or ())
            expected_detail.append(("合计", total, net_total if present else None))
            assert [(r[1] or r[0], _visible_cents(r[gross_col]), _visible_cents(r[net_col]))
                    for r in sheet.iter_rows(min_row=5, values_only=True)] == expected_detail
            assert [(r[1], _visible_cents(r[9 + index]))
                    for r in summary.iter_rows(min_row=6, max_row=total_row - 1, values_only=True)] == expected_summary
            assert _visible_cents(summary.cell(total_row, 10 + index).value) == total
    finally:
        book.close()


_charge_rows = st.lists(st.tuples(st.integers(0, 290_000), st.integers(0, 20_000)), min_size=1, max_size=3)


@settings(max_examples=30, deadline=None, derandomize=True)
@given(
    charges=st.lists(st.tuples(_charge_rows, _charge_rows), min_size=2, max_size=4),
    removed=st.integers(0, 3),
    category=st.integers(0, 1),
    explicit_zero=st.booleans(),
    month=st.integers(1, 12),
)
def test_mechanical_export_uses_only_current_projects_and_category_totals(
    charges, removed, category, explicit_zero, month
):
    period = f"2025-{month:02}"
    _check_mechanical_workbook(dict(enumerate(charges)), period)
    reduced = {}
    for key, entries in enumerate(charges):
        if key == removed % len(charges):
            continue
        changed = list(entries)
        changed[category] = [] if explicit_zero else None
        reduced[key] = changed
    _check_mechanical_workbook(reduced, period)


@settings(max_examples=40, deadline=None, derandomize=True)
@given(
    token=st.text(string.ascii_letters + string.digits + "_-", min_size=10, max_size=128),
    bad_length=st.sampled_from([0, 1, 9, 129, 130]),
    host=st.sampled_from(["invoice.example.com", "invoice.sinopec.com.example.com"]),
)
def test_delivery_encodings_round_trip_and_refuse_invalid_links(token, bad_length, host):
    short = f"invoice.sinopec.com/{token}"
    full = f"https://{short}"
    for form in (full, short, f" 【中国石化】发票已送达，请点击 {short}\\ "):
        assert link_token(form) == token
    for form in (f"https://{host}/{token}", f"{full}/extra", f"{full}?extra=1",
                 "https://invoice.sinopec.com/" + "a" * bad_length):
        with pytest.raises(DeliveryError):
            link_token(form)


@settings(max_examples=45, deadline=None, derandomize=True)
@given(
    days=st.integers(1, 365),
    margin=st.integers(0, 20),
    punctuation=st.sampled_from(["，", "、", ";", "；", "\n"]),
    joined=st.booleans(),
    conflicting_term=st.booleans(),
    conflicting_method=st.booleans(),
    existing_term=st.sampled_from(["", "30±0天"]),
    existing_method=st.sampled_from(["", "供应链"]),
)
def test_remark_terms_are_idempotent_and_preserve_other_text(
    days, margin, punctuation, joined, conflicting_term, conflicting_method, existing_term, existing_method
):
    term = f"{days} ± {margin}天"
    second_term = f"{days + int(conflicting_term)}±{margin}天"
    method, second_method = "银承", "现汇" if conflicting_method else "银行承兑"
    warranty, supplement = "5%质保金两年", "补充协议金额12万元"
    first_parts = [term + method + warranty] if joined else [term, method, warranty]
    remark = punctuation.join([supplement, *first_parts, second_term, second_method])
    proposed = remark_payment_proposal(remark=remark, payment_term=existing_term, payment_method=existing_method)
    keep_term = existing_term or conflicting_term
    keep_method = existing_method or conflicting_method
    expected = [supplement]
    terms = [term] if keep_term else []
    methods = [method] if keep_method else []
    if joined:
        expected.append("".join([*terms, *methods, warranty]))
    else:
        expected.extend([*terms, *methods, warranty])
    expected.extend([second_term] if keep_term else [])
    expected.extend([second_method] if keep_method else [])
    assert proposed == {
        "payment_term": existing_term or ("" if conflicting_term else f"{days}±{margin}天"),
        "payment_method": existing_method or ("" if conflicting_method else "银行承兑"),
        "remark": punctuation.join(expected),
    }
    assert remark_payment_proposal(**proposed) == proposed
