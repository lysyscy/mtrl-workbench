"""Real ledger continuity, one write per result and account-bound drafts."""

from decimal import Decimal
import re
from urllib.parse import parse_qs, urlsplit

import openpyxl
from playwright.sync_api import expect
from preview_select import pick_option
from live_data import get, grid_row, ledger_sample, money, open_page
from test_preview import browser_page as browser_page
from test_preview import server as server


def open_sample(page, server, project):
    open_page(page, server, "debt", "欠款台账")
    pick_option(page, "选择项目", project["disp"])
    expect(page.get_by_role("region", name="辅材欠款台账", exact=True)).to_be_visible()


def test_actual_ledger_edit_keeps_next_draft_and_reads_back(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, side, row, key = ledger_sample(api, projects, editable=True)
    open_sample(page, server, project)
    dom = grid_row(page, ".ledger-grid", key)
    first = dom.locator('[col-id="other_expense"] input')
    second = dom.locator('[col-id="payment"] input')
    before = Decimal(row["other_expense"])
    value = before + Decimal("1.25")
    next_value = Decimal(row["payment"]) + Decimal("2.50")
    pending = []
    page.route("**/api/m05/history/save", lambda route: pending.append(route))
    first.fill(str(value))
    second.click()
    second.fill(str(next_value))
    assert len(pending) == 1
    route = pending.pop()
    response = route.fetch()
    assert response.ok
    route.fulfill(response=response)
    expect(page.get_by_role("alert", name="保存回执")).to_have_count(0)
    expect(second).to_have_value(str(next_value))
    page.unroute("**/api/m05/history/save")
    with page.expect_response(
        lambda response: (
            response.url.endswith("/api/m05/history/save")
            and response.request.method == "POST"
        )
    ) as paid:
        page.get_by_role("heading", name="欠款台账", exact=True).click()
    assert paid.value.ok
    expect(page.get_by_role("alert", name="保存回执")).to_have_count(0)
    current = get(api, "/api/m05/ledger", project_id=project["id"], end_ym="")
    actual = next(
        r
        for s in current["sides"]
        if s["category"] == side["category"]
        for r in s["rows"]
        if r["record_id"] == row["record_id"] and r["month"] == row["month"]
    )
    assert (
        Decimal(actual["other_expense"]) == value
    )
    assert (
        Decimal(actual["payment"]) == next_value
    )


def test_actual_ledger_lost_write_receipt_cannot_resubmit(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, side, row, key = ledger_sample(api, projects, editable=True)
    open_sample(page, server, project)
    dom = grid_row(page, ".ledger-grid", key)
    field = dom.locator('[col-id="remark"] input')
    text = row["remark"] + "核验"
    writes = []

    def lose(route):
        response = route.fetch()
        assert response.ok
        assert response.json()["ok"]
        writes.append(route.request.post_data)
        route.abort("failed")

    page.route("**/api/m05/history/save", lose)
    field.fill(text)
    page.get_by_role("heading", name="欠款台账", exact=True).click()
    expect(page.get_by_role("alert", name="保存回执")).to_contain_text("未确认")
    assert len(writes) == 1
    page.get_by_role("heading", name="欠款台账", exact=True).click()
    assert len(writes) == 1
    page.unroute("**/api/m05/history/save")
    page.get_by_role("button", name="重新加载", exact=True).click()
    expect(field).to_be_enabled()
    assert len(writes) == 1
    current = get(api, "/api/m05/ledger", project_id=project["id"], end_ym="")
    assert any(
        r["remark"] == text
        for s in current["sides"]
        for r in s["rows"]
        if r["record_id"] == row["record_id"] and r["month"] == row["month"]
    )


def test_supplier_popovers_are_lazy_and_match_company_and_project_totals(
    server, browser_page, api
):
    page, _ = browser_page
    data = get(api, "/api/m05/debt")
    project = next(
        row
        for row in data["by_project_category"]
        if row["project_id"] and Decimal(row["mech"])
    )
    company = next(
        row["amount"] for row in data["by_category"] if row["category"] == "mechanical"
    )
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request.url)
            if "/api/m05/debt/suppliers?" in request.url
            else None
        ),
    )
    open_page(page, server, "debt", "欠款台账")
    assert requests == []

    card = page.locator(".flow-card").filter(
        has=page.get_by_role("heading", name="按项目看机械欠款")
    )
    company_trigger = card.get_by_role("button", name=re.compile(r"^全公司机械欠款"))
    company_trigger.click()
    panel = page.get_by_role("region", name="总机械欠款", exact=True)
    expect(panel.locator(".debt-supplier-sum strong")).to_have_text(money(company))
    assert parse_qs(urlsplit(requests[-1]).query) == {"category": ["mechanical"]}
    company_trigger.click()
    expect(panel).to_be_hidden()

    name = project["project"]
    project_trigger = card.get_by_role(
        "button",
        name=f"{name}机械欠款 {money(project['mech'])}，按供应商查看",
        exact=True,
    )
    project_trigger.click()
    panel = page.get_by_role("region", name=f"{name} 机械欠款", exact=True)
    expect(panel.locator(".debt-supplier-sum strong")).to_have_text(
        money(project["mech"])
    )
    assert parse_qs(urlsplit(requests[-1]).query) == {
        "category": ["mechanical"],
        "project_id": [str(project["project_id"])],
    }


def test_mechanical_history_edit_and_supplier_export(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    candidates = [p for p in projects if p["project_type"] != "shell"]
    for project in candidates:
        side = get(api, "/api/m05/ledger", project_id=project["id"])["sides"][1]
        row = next(
            (
                r
                for r in reversed(side["rows"])
                if r["row_kind"] == "month" and r["editable"]
            ),
            None,
        )
        if row:
            break
    else:
        raise AssertionError("真实副本没有可编辑机械历史月")

    open_sample(page, server, project)
    region = page.get_by_role("region", name="机械欠款台账", exact=True)
    field = region.get_by_role("textbox", name=f"机械 {row['month']} 结算", exact=True)
    expect(field).to_be_editable()
    amount = Decimal(row["other_expense"]) + Decimal("1.37")
    field.fill(str(amount))
    field.press("Enter")
    saved = get(api, "/api/m05/ledger", project_id=project["id"])["sides"][1]["rows"]
    assert next(r["other_expense"] for r in saved if r["month"] == row["month"]) == str(
        amount
    )

    page.get_by_role("button", name="按供应商导出…", exact=True).click()
    dialog = page.get_by_role("dialog", name="按供应商导出", exact=True)
    expect(
        dialog.get_by_role("status").filter(has_text=f"已选 {len(candidates)} 个项目")
    ).to_be_visible()
    dialog.get_by_role("button", name="全不选", exact=True).click()
    dialog.get_by_role("checkbox", name=project["disp"], exact=True).check()
    with page.expect_download() as result:
        dialog.get_by_role("button", name="保存到本地", exact=True).click()
    assert result.value.suggested_filename.startswith("按供应商欠款_")
    with result.value.path().open("rb") as downloaded:
        wb = openpyxl.load_workbook(downloaded)
        try:
            assert next(wb.active.values) == (
                "项目",
                "供应商",
                "集采欠款",
                "辅材欠款",
                "机械欠款",
                "欠款合计",
            )
        finally:
            wb.close()
    page.get_by_role("button", name="按供应商导出…", exact=True).click()
    expect(
        dialog.get_by_role("checkbox", name=project["disp"], exact=True)
    ).to_be_checked()
    expect(
        dialog.get_by_role("status").filter(has_text="已选 1 个项目")
    ).to_be_visible()
