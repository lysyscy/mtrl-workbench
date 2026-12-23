"""Fee item identity, monthly value, browser integration on a disposable real copy."""

from decimal import Decimal
from io import BytesIO
from uuid import uuid4
from openpyxl import load_workbook
from playwright.sync_api import expect
from test_preview import browser_page as browser_page, server as server
from test_fees import column_widths, edit_fee_cell, fee_trigger, open_sample, sample
from live_data import get


def post(api, path, payload):
    response = api.post(path, json=payload)
    response.raise_for_status()
    data = response.json()
    assert data["ok"], data
    return data


def fee_sheet(api, project, end_month):
    export = api.get(
        "/api/m05/ledger/export", params={"projects": project, "ym": end_month}
    )
    export.raise_for_status()
    workbook = load_workbook(BytesIO(export.content), data_only=True)
    try:
        assert workbook.sheetnames == ["辅材", "机械", "特殊费用月报表"]
        return list(workbook["特殊费用月报表"].values)
    finally:
        workbook.close()


def test_item_months_export(server, api, projects, disposable):
    project = next(
        p["warehouse_name"]
        for p in projects
        if p["warehouse_name"] and p["project_type"] != "shell"
    )
    name = "核验费用" + uuid4().hex[:10]
    renamed = name + "改"
    year = "2026"
    scope = {"project": project}
    item = post(api, "/api/m09/fee/item/create", {**scope, "name": name})["row_id"]

    def year_data():
        return get(api, "/api/m09/fee/year", year=year, pj=project)

    def row():
        return next(r for r in year_data()["rows"] if r.get("item_id") == item)

    assert row()["months"] == [None] * 12
    post(
        api,
        "/api/m09/fee/item/amount",
        {**scope, "item_id": item, "ym": year + "-03", "value": "12.34"},
    )
    post(
        api,
        "/api/m09/fee/item/amount",
        {**scope, "item_id": item, "ym": year + "-09", "value": "0"},
    )
    post(api, "/api/m09/fee/item/rename", {**scope, "item_id": item, "value": renamed})
    assert (
        row()["item"] == renamed
    )
    assert (
        Decimal(row()["months"][2]) == Decimal("12.34")
    )
    assert (
        Decimal(row()["months"][8]) == 0
    )
    records = year_data()["records"]
    assert [
        (x["item"], Decimal(x["amount"]))
        for x in records
        if x["item"] == renamed and x["ym"] == year + "-03"
    ] == [
        (renamed, Decimal("12.34")),
    ]
    sheet = fee_sheet(api, project, year + "-09")
    header = sheet[1]
    start = header.index(year + "-03")
    assert header[start : start + 8] == tuple(
        f"{year}-{month:02}" for month in range(3, 10)
    ) + ("合计",)
    found = [cells for cells in sheet if cells[0] == renamed]
    assert len(found) == 1
    assert found[0][start : start + 8] == (
        12.34,
        None,
        None,
        None,
        None,
        None,
        0,
        12.34,
    )
    post(api, "/api/m09/fee/item/delete", {**scope, "item_id": item})
    assert not any(r.get("item_id") == item for r in year_data()["rows"])


def test_fee_item_browser_entry_and_reload(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, data = sample(api, projects)
    open_sample(page, server, project, data)
    year = data["year"]
    key = project["warehouse_name"]
    before = get(api, "/api/m09/fee/year", year=year, pj=key)
    ids = {r.get("item_id") for r in before["rows"]}
    with page.expect_response(
        lambda r: r.url.endswith("/fee/item/create") and r.ok
    ) as created:
        page.get_by_role("button", name="增加手填项").click()
    assert created.value.json()["ok"]
    after = get(api, "/api/m09/fee/year", year=year, pj=key)
    new = [r for r in after["rows"] if r.get("item_id") and r["item_id"] not in ids]
    assert len(new) == 1
    assert new[0]["item_id"] == created.value.json()["row_id"]
    name = new[0]["item"]
    expect(page.get_by_text(f"已增加「{name}」", exact=True)).to_be_visible(
        timeout=15000
    )
    edit = edit_fee_cell(page, f"{name}费用项名称")
    renamed = "界面核验" + uuid4().hex[:8]
    edit.fill(renamed)
    with page.expect_response(
        lambda r: r.url.endswith("/fee/item/rename") and r.ok
    ) as rename:
        edit.press("Enter")
    assert rename.value.json()["ok"]
    grid = page.locator(".fees-grid")
    widths = column_widths(grid)
    label = f"{year}-03 {renamed}金额"
    amount = edit_fee_cell(page, label)
    amount.fill("-42.50")
    with page.expect_response(
        lambda r: r.url.endswith("/fee/item/amount") and r.ok
    ) as written:
        amount.press("Enter")
    assert written.value.json()["ok"]
    expect(page.get_by_role("button", name="增加手填项")).to_be_enabled()

    def saved(selected_year=year):
        return next(
            r
            for r in get(api, "/api/m09/fee/year", year=selected_year, pj=key)["rows"]
            if r.get("item_id") == new[0]["item_id"]
        )

    assert Decimal(saved()["months"][2]) == Decimal("-42.50")
    assert saved(str(int(year) - 1))["item"] == renamed
    assert column_widths(grid) == widths
    export = fee_sheet(api, key, year + "-03")
    march = export[1].index(year + "-03")
    assert next(row for row in export if row[0] == renamed)[march : march + 2] == (
        -42.50,
        -42.50,
    )
    page.reload()
    open_sample(page, server, project, data)
    expect(fee_trigger(page, label)).to_have_text("-42.50")
    assert column_widths(grid) == widths
    expect(grid.locator("input")).to_have_count(0)
    assert fee_sheet(api, key, year + "-03") == export

    zero = edit_fee_cell(page, f"{year}-04 {renamed}金额")
    zero.fill("0")
    zero.press("Enter")
    expect(fee_trigger(page, f"{year}-04 {renamed}金额")).to_have_text("0.00")
    expect(page.get_by_role("button", name="增加手填项")).to_be_enabled()
    march_field = edit_fee_cell(page, label)
    march_field.fill("")
    march_field.press("Enter")
    expect(page.get_by_role("button", name="增加手填项")).to_be_enabled()
    assert saved()["months"][2:4] == [None, "0.00"]


def test_fee_item_creation_and_month_amounts(api, projects, disposable):
    project = next(
        p["warehouse_name"]
        for p in projects
        if p["warehouse_name"] and p["project_type"] != "shell"
    )
    name = "费用项核验" + uuid4().hex[:10]
    scope = {"project": project}
    item = post(api, "/api/m09/fee/item/create", {**scope, "name": name})["row_id"]

    def rows():
        return get(api, "/api/m09/fee/year", year="2026", pj=project)["rows"]

    for ym, value in [("2026-03", "9.50"), ("2026-04", "0")]:
        post(
            api,
            "/api/m09/fee/item/amount",
            {**scope, "item_id": item, "ym": ym, "value": value},
        )
    row = next(row for row in rows() if row.get("item_id") == item)
    assert row["item"] == name
    assert [Decimal(value) for value in row["months"][2:4]] == [
        Decimal("9.50"),
        Decimal("0"),
    ]
    assert row["months"][4] is None


def test_next_month_mouse_draft_survives_previous_save(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, data = sample(api, projects)
    name = "连续录入" + uuid4().hex[:8]
    project_key = project["warehouse_name"]
    item = post(
        api, "/api/m09/fee/item/create", {"project": project_key, "name": name}
    )["row_id"]
    year = data["year"]
    month = year + "-11"
    post(
        api,
        "/api/m09/fee/item/amount",
        {"project": project_key, "item_id": item, "ym": month, "value": "1234.50"},
    )
    page.set_viewport_size({"width": 960, "height": 1000})
    open_sample(page, server, project, data)
    first_label, second_label = f"{month} {name}金额", f"{year}-12 {name}金额"
    grid = page.locator(".fees-grid")
    scroll = grid.locator(".ag-body-horizontal-scroll-viewport")
    scroll.evaluate("el => { el.scrollLeft = el.scrollWidth; }")
    expect(fee_trigger(page, second_label)).to_be_in_viewport()

    def scroll_position():
        return scroll.evaluate(
            "el => [el.scrollLeft, el.closest('.page-view').scrollTop]"
        )

    widths = column_widths(grid)
    writes = []
    page.on(
        "request",
        lambda request: (
            writes.append(request.post_data_json)
            if request.url.endswith("/fee/item/amount")
            else None
        ),
    )
    pending = []

    def hold(route):
        response = route.fetch()
        assert response.ok
        pending.append((route, response))

    page.route("**/api/m09/fee/item/amount", hold, times=1)
    try:
        expect(fee_trigger(page, first_label)).to_have_text("1,234.50")
        first = edit_fee_cell(page, first_label)
        expect(first).to_have_value("1234.50")
        first.fill("1234.75")
        before = scroll_position()
        assert before[0] > 0
        second = edit_fee_cell(page, second_label)
        expect(grid.locator("input")).to_have_count(1)
        expect(fee_trigger(page, first_label)).to_have_text("1234.75")
        expect(grid.get_by_text("保存中", exact=True)).to_be_hidden()
        second.fill("12345678.90")
        assert len(pending) == 1
        assert len(writes) == 1
        assert writes[0]["ym"] == month
        assert column_widths(grid) == widths
        assert scroll_position() == before
        route, response = pending.pop()
        with page.expect_response(
            lambda r: "/fee/year?" in r.url and r.ok
        ) as first_readback:
            route.fulfill(response=response)
        first_row = next(
            r for r in first_readback.value.json()["rows"] if r.get("item_id") == item
        )
        assert Decimal(first_row["months"][10]) == Decimal("1234.75")
        assert first_row["months"][11] is None
        expect(fee_trigger(page, first_label)).to_have_text("1,234.75")
        expect(second).to_have_value("12345678.90")
        expect(second).to_be_focused()
        assert column_widths(grid) == widths
        assert scroll_position() == before
        second.press("Enter")
        expect(page.get_by_role("button", name="增加手填项")).to_be_enabled(
            timeout=15000
        )
        expect(grid.locator("input")).to_have_count(0)
        assert column_widths(grid) == widths
        assert scroll_position() == before
        assert [(write["ym"], write["value"]) for write in writes] == [
            (month, "1234.75"),
            (year + "-12", "12345678.90"),
        ]
        row = next(
            r
            for r in get(api, "/api/m09/fee/year", year=year, pj=project_key)["rows"]
            if r.get("item_id") == item
        )
        assert row["months"][10:] == ["1234.75", "12345678.90"]
        print("连续点两格，各保存一次，读回前后 15 列最大漂移 0px，横纵滚动位置无变化")
    finally:
        if pending:
            route, response = pending.pop()
            route.fulfill(response=response)


def test_cell_rejection_and_lost_receipt_recovery(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, data = sample(api, projects)
    key, year = project["warehouse_name"], data["year"]
    name = "异常核对" + uuid4().hex[:8]
    item = post(api, "/api/m09/fee/item/create", {"project": key, "name": name})[
        "row_id"
    ]
    open_sample(page, server, project, data)
    label = f"{year}-03 {name}金额"
    cell = page.locator(f'.fees-grid [row-id="item-{item}"] [col-id="month-3"]')
    editor = edit_fee_cell(page, label)
    editor.fill("错误金额")
    editor.press("Enter")
    expect(cell.get_by_role("alert")).to_contain_text("金额不合法")
    with page.expect_response(
        lambda response: response.url.endswith("/fee/item/amount")
    ) as retry:
        cell.get_by_role("button", name="重试", exact=True).click()
    assert not retry.value.json()["ok"]
    expect(cell.get_by_role("alert")).to_contain_text("金额不合法")
    cell.get_by_role("button", name="取消", exact=True).click()
    expect(cell.get_by_role("alert")).to_have_count(0)
    expect(fee_trigger(page, label)).to_have_text("")

    writes = []

    def lose_receipt(route):
        response = route.fetch()
        assert response.json()["ok"]
        writes.append(route.request.post_data_json)
        route.abort("failed")

    page.route("**/api/m09/fee/item/amount", lose_receipt, times=1)
    editor = edit_fee_cell(page, label)
    editor.fill("7.25")
    editor.press("Enter")
    expect(
        page.locator(".fees-page .notice").filter(has_text="保存结果待核实")
    ).to_be_visible()
    next_cell = fee_trigger(page, f"{year}-04 {name}金额")
    confirm = page.get_by_role("button", name="已核对，保留输入继续")
    expect(next_cell).to_be_disabled()
    expect(confirm).to_be_disabled()
    page.keyboard.press("Escape")
    expect(next_cell).to_be_disabled()
    page.get_by_role("button", name="重读核对", exact=True).click()
    expect(confirm).to_be_enabled()
    expect(next_cell).to_be_disabled()
    confirm.click()
    expect(next_cell).to_be_enabled()
    cell.get_by_role("button", name="取消", exact=True).click()
    expect(fee_trigger(page, label)).to_have_text("7.25")
    assert len(writes) == 1
