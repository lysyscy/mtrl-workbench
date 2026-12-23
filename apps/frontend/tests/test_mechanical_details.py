"""Real-copy detail autosave, later drafts, first entry and last-row removal."""

from datetime import date
from decimal import Decimal
import re
import pytest
from playwright.sync_api import expect
from test_preview import browser_page as browser_page
from test_preview import server as server
from live_data import get, ledger_sample, open_page


def workbench_page(api, ym=None):
    return get(api, "/api/m06/workbench/page", ym=ym or date.today().strftime("%Y-%m"))


def find_detail(api, predicate):
    current = workbench_page(api)
    for ym in reversed(current["months"]):
        state = current if ym == current["ym"] else workbench_page(api, ym)
        group = next((item for item in state["details"] if predicate(item)), None)
        if group is not None:
            return group
    pytest.fail("真实副本没有符合条件的已保存机械明细")


def select_project(page, name, ym, category="zero", other=None):
    month = page.get_by_label("月份", exact=True)
    month.fill(ym)
    month.press("Enter")
    page.get_by_role("button", name="管理显示名单", exact=True).click()
    dialog = page.get_by_role("dialog", name="选择显示项目及顺序", exact=True)
    dialog.get_by_role("button", name="全不选", exact=True).click()
    dialog.get_by_role("checkbox", name=name, exact=True).check()
    if other:
        dialog.get_by_role("checkbox", name=other, exact=True).check()
    dialog.get_by_role("button", name="应用项目选择", exact=True).click()
    page.locator(".mechanical-toolbar .ant-segmented-item").filter(
        has_text="表2 零租明细" if category == "zero" else "表3 包月明细"
    ).click()
    if other:
        queue = page.get_by_role("complementary", name="项目队列")
        queue.get_by_role("textbox", name="搜索项目").fill(name)
        queue.get_by_role("button", name=re.compile("^" + re.escape(name))).click()
        queue.get_by_role("textbox", name="搜索项目").clear()
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()


def edit_cell(page, name, index, label):
    button = page.get_by_role(
        "button", name=f"编辑{name} 第{index}行 {label}", exact=True
    )
    button.evaluate(
        "(cell) => cell.scrollIntoView({block: 'nearest', inline: 'nearest'})"
    )
    button.click()
    field = page.get_by_role("textbox", name=f"{name} 第{index}行 {label}", exact=True)
    expect(field).to_be_focused()
    return field


def displayed_cell(page, index, field):
    return page.locator(
        f'.mechanical-detail-table .ag-row[row-index="{index - 1}"] [col-id="{field}"]'
    )


def test_real_detail_enter_autosave_keeps_later_field_draft(
    server, browser_page, api, projects, disposable
):
    group = find_detail(
        api,
        lambda item: (
            item["category"] == "zero"
            and len(item["rows"]) >= 2
            and item["rows"][0].get("amount") is not None
        ),
    )
    project = next(p for p in projects if p["warehouse_name"] == group["warehouse"])
    name = project["disp"]
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    select_project(page, name, group["ym"])
    grid = page.locator(".mechanical-detail-table")
    expect(grid.locator("input")).to_have_count(0)
    amount = edit_cell(page, name, 1, "合价（元）")
    memo = page.get_by_label(name + " 第2行 备注", exact=True)
    pending = []
    page.route("**/api/m06/workbench/details-save", lambda route: pending.append(route))
    value = Decimal(str(group["rows"][0]["amount"])) + Decimal("1.25")
    with page.expect_request("**/api/m06/workbench/details-save"):
        amount.press("Home")
        expect(amount).to_be_focused()
        amount.press("End")
        amount.press("ArrowLeft")
        amount.press("ArrowRight")
        amount.fill(str(value))
        amount.press("End")
        amount.press("Backspace")
        amount.press(str(value)[-1])
        expect(amount).to_have_value(str(value))
        amount.press("Tab")
        expect(
            page.get_by_role("textbox", name=name + " 第1行 票种／税率", exact=True)
        ).to_be_focused()
        assert not pending
        page.keyboard.press("Shift+Tab")
        expect(amount).to_be_focused()
        amount.press("Enter")
    expect(page.get_by_role("radio", name="表1 公司汇总", exact=True)).to_be_disabled()
    expect(grid.locator("input")).to_have_count(0)
    edit_cell(page, name, 2, "备注")
    memo.fill("自动保存回归")
    expect(memo).to_have_value("自动保存回归")
    assert len(pending) == 1
    route = pending.pop()
    response = route.fetch()
    assert response.ok
    route.fulfill(response=response)
    expect(page.get_by_role("radio", name="表1 公司汇总", exact=True)).to_be_enabled()
    expect(memo).to_have_value("自动保存回归")
    with page.expect_request("**/api/m06/workbench/details-save"):
        memo.press("Enter")
    assert len(pending) == 1
    route = pending.pop()
    response = route.fetch()
    assert response.ok
    route.fulfill(response=response)
    expect(page.get_by_role("radio", name="表1 公司汇总", exact=True)).to_be_enabled()
    expect(grid.locator("input")).to_have_count(0)
    saved = next(
        d
        for d in workbench_page(api, group["ym"])["details"]
        if d["warehouse"] == group["warehouse"]
        and d["ym"] == group["ym"]
        and d["category"] == "zero"
    )
    assert Decimal(saved["rows"][0]["amount"]) == value
    assert saved["rows"][1]["memo"] == "自动保存回归"


def test_real_first_amount_counts_and_removing_last_row_clears_process_amount(
    server, browser_page, api, projects, disposable
):
    ym = workbench_page(api)["months"][-1]
    state = workbench_page(api, ym)
    occupied = {
        d["warehouse"]
        for d in state["details"]
        if d["ym"] == ym and d["category"] == "zero" and d["rows"]
    }
    # Pick an existing real archive; only its empty category in our disposable copy is edited.
    allowed = {p["warehouse"] for p in state["projects"]}
    project = next(
        (
            p
            for p in projects
            if p["warehouse_name"] in allowed and p["warehouse_name"] not in occupied
        ),
        None,
    )
    assert project, "真实副本没有首次录入可用的空零租项目"
    name = project["disp"]
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    select_project(page, name, ym)
    desk = page.get_by_role("region", name=name + " 明细工作台", exact=True)
    grid = page.locator(".mechanical-detail-table")
    expect(desk.get_by_role("status")).to_have_text("本月无明细。")
    expect(grid.get_by_role("button", name="移除", exact=True)).to_have_count(0)
    desk.get_by_role("button", name="增行", exact=True).click()
    expect(page.get_by_label(name + " 第1行 设备名称", exact=True)).to_be_focused()
    dimensions = grid.evaluate("""root => {
      const measure = selector => root.querySelector(selector).getBoundingClientRect().height;
      return [root.getBoundingClientRect().height, measure('.ag-header'),
        measure('.ag-row[row-id]'), measure('.ag-body-horizontal-scroll')];
    }""")
    assert abs(dimensions[0] - sum(dimensions[1:])) <= 3, dimensions
    amount = page.get_by_label(name + " 第1行 合价（元）", exact=True)
    with page.expect_response("**/api/m06/workbench/details-save") as response:
        amount.fill("77.00")
        amount.press("Enter")
    assert response.value.ok
    expect(page.get_by_role("radio", name="表1 公司汇总", exact=True)).to_be_enabled()
    expect(grid).not_to_contain_text("未保存")
    state = get(api, "/api/m06/mech-screen")["effective_values"][
        project["warehouse_name"]
    ][ym]
    assert state["mech_2"] == "77.00"
    assert state["mech_4"] is None
    with page.expect_response("**/api/m06/workbench/details-save") as response:
        grid.get_by_role("button", name="移除", exact=True).click()
    assert response.value.ok
    expect(page.get_by_role("radio", name="表1 公司汇总", exact=True)).to_be_enabled()
    expect(desk.get_by_role("status")).to_have_text("本月无明细。")
    expect(grid.get_by_role("button", name="移除", exact=True)).to_have_count(0)
    state = get(api, "/api/m06/mech-screen")["effective_values"][
        project["warehouse_name"]
    ][ym]
    assert state["mech_2"] is None
    assert state["mech_4"] is None


@pytest.mark.parametrize("conflict_status", [400, 409])
def test_project_switch_saves_and_keeps_conflict_in_its_queue(
    server, browser_page, api, projects, disposable, conflict_status
):
    detail = find_detail(
        api, lambda item: item["category"] == "zero" and item["issues"] and item["rows"]
    )
    state = workbench_page(api, detail["ym"])
    name = next(
        p["disp"] for p in projects if p["warehouse_name"] == detail["warehouse"]
    )
    with_rows = {
        item["warehouse"]
        for item in state["details"]
        if item["category"] == "zero" and item["rows"]
    }
    allowed = {item["warehouse"] for item in state["projects"]}
    other = next(
        p["disp"] for p in projects if p["warehouse_name"] in allowed - with_rows
    )
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    select_project(page, name, detail["ym"], other=other)
    queue = page.get_by_role("complementary", name="项目队列")
    empty = queue.get_by_role("region", name="本月无明细", exact=True)
    fold = empty.get_by_role("button", name=re.compile("^本月无明细"))
    expect(fold).to_have_attribute("aria-expanded", "false")
    fold.click()
    other_button = empty.get_by_role("button", name=re.compile("^" + re.escape(other)))

    memo = edit_cell(page, name, 1, "备注")
    memo.fill("本机保留的备注")
    rival = {
        **{key: detail[key] for key in ("warehouse", "ym", "category", "revision")},
        "rows": [
            {**detail["rows"][0], "memo": "另一窗口已保存的备注"},
            *detail["rows"][1:],
        ],
    }
    response = api.post("/api/m06/workbench/details-save", json=rival)
    assert response.is_success
    if conflict_status == 409:

        def deliver_conflict(route):
            actual = route.fetch()
            assert actual.status == 400
            route.fulfill(response=actual, status=409)

        page.route("**/api/m06/workbench/details-save", deliver_conflict)
    with page.expect_response("**/api/m06/workbench/details-save") as rejected:
        other_button.click()
    assert rejected.value.status == conflict_status
    assert rejected.value.request.post_data_json["warehouse"] == detail["warehouse"]
    expect(page.get_by_role("heading", name=other, exact=True)).to_be_visible()
    expect(page.locator(".detail-feedback")).to_have_count(0)

    pending = queue.get_by_role("region", name="待处理", exact=True)
    card = pending.get_by_role("button", name=re.compile("^" + re.escape(name)))
    expect(card).to_contain_text("冲突待核对")
    page.get_by_role("checkbox", name="仅看待补字段", exact=True).check()
    expect(other_button).to_have_count(0)
    expect(card).to_have_attribute("aria-current", "true")
    page.get_by_role("button", name="查看已保存明细", exact=True).click()
    expect(displayed_cell(page, 1, "memo")).to_have_text("另一窗口已保存的备注")
    page.get_by_role("button", name="查看保留输入", exact=True).click()
    expect(displayed_cell(page, 1, "memo")).to_have_text("本机保留的备注")
    expect(page.get_by_role("button", name="增行", exact=True)).to_be_disabled()
    page.get_by_role("button", name="取消这项修改", exact=True).click()
    expect(displayed_cell(page, 1, "memo")).to_have_text("另一窗口已保存的备注")
    expect(page.get_by_role("button", name="导出台账…", exact=True)).to_be_enabled()


@pytest.mark.parametrize("category", ["zero", "monthly"])
def test_rejected_detail_has_scoped_retry_and_cancel(
    server, browser_page, api, projects, disposable, category
):
    group = find_detail(api, lambda item: item["category"] == category and item["rows"])
    name = next(
        p["disp"] for p in projects if p["warehouse_name"] == group["warehouse"]
    )
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    select_project(page, name, group["ym"], category)
    project, side, row, _ = ledger_sample(api, projects, editable=True)
    remark = "机械明细撤销保护核验"
    if row["remark"] == remark:
        remark += " 2"
    seed = api.post(
        "/api/m05/history/save",
        json={
            "id": row["record_id"],
            "project_id": project["id"],
            "category": side["category"],
            "entry_kind": row["row_kind"],
            "cutoff_ym": row["month"],
            "settle_amount": row["other_expense"],
            "paid_amount": row["payment"],
            "remark": remark,
            "token": row["token"],
        },
    )
    assert seed.is_success
    assert seed.json()["ok"]
    page.evaluate(
        "window.dispatchEvent(new Event('offline'));window.dispatchEvent(new Event('online'))"
    )
    field = edit_cell(page, name, 1, "合价（元）")
    original = field.input_value()
    export = page.get_by_role("button", name="导出台账…", exact=True)
    expect(export).to_be_enabled()
    expect(page.get_by_role("button", name="重试保存", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="撤销未保存修改", exact=True)).to_have_count(
        0
    )
    with page.expect_response("**/api/m06/workbench/details-save") as rejected:
        field.fill("-1")
        field.press("Enter")
    assert 400 <= rejected.value.status < 500
    failure = page.locator(".detail-feedback").filter(
        has=page.get_by_role("alert").filter(has_text=name)
    )
    expect(failure).to_contain_text(group["ym"])
    expect(displayed_cell(page, 1, "amount")).to_have_text("-1")
    expect(export).to_be_disabled()
    with page.expect_response("**/api/m06/workbench/details-save") as retried:
        failure.get_by_role("button", name="重试保存", exact=True).click()
    assert 400 <= retried.value.status < 500
    failure.get_by_role("button", name="取消这项修改", exact=True).click()
    expect(failure).to_have_count(0)
    expect(displayed_cell(page, 1, "amount")).to_have_text(original or "—")
    expect(export).to_be_enabled()


@pytest.mark.parametrize("outcome", ["committed", "unchanged", "diverged"])
def test_lost_detail_receipt_recovers_by_persisted_revision(
    server, browser_page, api, projects, disposable, outcome
):
    group = find_detail(
        api,
        lambda item: (
            item["category"] == "zero"
            and item["rows"]
            and item["rows"][0].get("amount") is not None
        ),
    )
    project = next(p for p in projects if p["warehouse_name"] == group["warehouse"])
    name = project["disp"]
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    select_project(page, name, group["ym"])
    writes = []

    def lose_receipt(route):
        writes.append(route.request.post_data_json)
        if outcome == "committed":
            response = route.fetch()
            assert response.ok
        route.abort("failed")

    page.route("**/api/m06/workbench/details-save", lose_receipt)
    field = edit_cell(page, name, 1, "合价（元）")
    value = Decimal(str(group["rows"][0]["amount"])) + Decimal("1.25")
    field.fill(str(value))
    field.press("Enter")
    expect(page.get_by_role("alert").filter(has_text="保存结果待核实")).to_be_visible()
    expect(field).to_have_count(0)
    expect(page.get_by_role("button", name="增行", exact=True)).to_be_disabled()
    cancel = page.get_by_role("button", name="取消这项修改", exact=True)
    expect(cancel).to_be_disabled()
    assert len(writes) == 1
    rival_value = value + Decimal("2.00")
    if outcome == "diverged":
        rival = {
            **writes[0],
            "rows": [
                {**writes[0]["rows"][0], "amount": str(rival_value)},
                *writes[0]["rows"][1:],
            ],
        }
        response = api.post("/api/m06/workbench/details-save", json=rival)
        assert response.is_success
        assert response.json()["ok"]
    page.get_by_role("button", name="重读明细", exact=True).click()
    resume = page.get_by_role("button", name="已核对，保留输入继续", exact=True)
    expect(resume).to_be_enabled()
    if outcome == "diverged":
        expect(displayed_cell(page, 1, "amount")).to_have_text(str(rival_value))
    resume.click()
    retry = page.get_by_role("button", name="重试保存", exact=True)
    assert len(writes) == 1
    if outcome == "unchanged":
        expect(displayed_cell(page, 1, "amount")).to_have_text(str(value))
        expect(retry).to_be_enabled()
        page.unroute("**/api/m06/workbench/details-save")
        with page.expect_response("**/api/m06/workbench/details-save") as retried:
            retry.click()
        assert retried.value.ok
        assert retried.value.request.post_data_json == writes[0]
    elif outcome == "diverged":
        expect(page.get_by_role("button", name="增行", exact=True)).to_be_disabled()
        expect(retry).to_have_count(0)
        page.get_by_role("button", name="查看保留输入", exact=True).click()
        expect(displayed_cell(page, 1, "amount")).to_have_text(str(value))
        expect(page.get_by_role("button", name="增行", exact=True)).to_be_disabled()
        page.get_by_role("button", name="查看已保存明细", exact=True).click()
        expect(displayed_cell(page, 1, "amount")).to_have_text(str(rival_value))
        cancel.click()
    else:
        expect(retry).to_have_count(0)
        expect(cancel).to_have_count(0)
    expect(page.get_by_role("button", name="增行", exact=True)).to_be_enabled()
    expected = rival_value if outcome == "diverged" else value
    expect(displayed_cell(page, 1, "amount")).to_have_text(str(expected))
    expect(page.get_by_role("button", name="导出台账…", exact=True)).to_be_enabled()
    assert len(writes) == 1
    saved = next(
        d
        for d in workbench_page(api, group["ym"])["details"]
        if d["warehouse"] == group["warehouse"]
        and d["ym"] == group["ym"]
        and d["category"] == "zero"
    )
    assert Decimal(saved["rows"][0]["amount"]) == expected


def internal_fields(page, server, api, projects):
    state = workbench_page(api)
    ym = state["months"][-1]
    project = next(
        p
        for p in projects
        if p["warehouse_name"] in {item["warehouse"] for item in state["projects"]}
    )
    open_page(page, server, "mechanical", "机械费")
    select_project(page, project["disp"], ym)
    page.locator(".mechanical-toolbar .ant-segmented-item").filter(
        has_text="表1 公司汇总"
    ).click()
    summary = page.get_by_role("region", name="公司汇总", exact=True)
    expect(summary).to_have_attribute("data-layout-state", "ready", timeout=15000)
    engineering = summary.locator(f'[row-id="{project["id"]}"] [col-id="c13"]')
    return project, ym, page.get_by_label(" 内租（租赁公司）", exact=False), engineering


def test_internal_blur_and_enter_save_only_rental_company_and_keep_later_draft(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, ym, rental, engineering = internal_fields(page, server, api, projects)
    expect(page.get_by_role("button", name="取消内租修改", exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name="确认内租", exact=False)).to_have_count(0)
    pending = []
    writes = []
    effective = next(
        item
        for item in workbench_page(api, ym)["effective"]
        if item["warehouse"] == project["warehouse_name"] and item["ym"] == ym
    )
    current_rental = Decimal(effective["values"]["mech_1"] or "0")
    rental_value = format(current_rental + Decimal("1.25"), ".2f")
    later_rental_value = format(current_rental + Decimal("2.50"), ".2f")
    expect(engineering).to_be_visible()
    expect(engineering.locator("input")).to_have_count(0)
    page.route(
        "**/api/m06/workbench/internal-save", lambda route: pending.append(route)
    )
    with page.expect_request("**/api/m06/workbench/internal-save"):
        rental.fill(rental_value)
        engineering.click()
    rental.fill(later_rental_value)
    assert len(pending) == 1
    route = pending.pop()
    writes.append(route.request.post_data_json)
    assert writes[0]["values"] == {"mech_1": rental_value}
    response = route.fetch()
    assert response.ok
    route.fulfill(response=response)
    expect(page.get_by_role("radio", name="表2 零租明细", exact=True)).to_be_enabled()
    expect(rental).to_have_value(later_rental_value)
    with page.expect_request("**/api/m06/workbench/internal-save"):
        rental.press("Enter")
    assert len(pending) == 1
    route = pending.pop()
    writes.append(route.request.post_data_json)
    assert writes[1]["values"] == {"mech_1": later_rental_value}
    assert writes[1]["effective_signature"] != writes[0]["effective_signature"]
    response = route.fetch()
    assert response.ok
    route.fulfill(response=response)
    expect(page.get_by_role("radio", name="表2 零租明细", exact=True)).to_be_enabled()
    saved = next(
        item
        for item in workbench_page(api, ym)["effective"]
        if item["warehouse"] == project["warehouse_name"] and item["ym"] == ym
    )
    assert saved["values"]["mech_1"] == later_rental_value
    assert saved["values"]["mech_0"] == effective["values"]["mech_0"]


def test_internal_lost_receipt_locks_writes_and_rereads_without_duplicate(
    server, browser_page, api, projects, disposable
):
    page, _ = browser_page
    project, ym, rental, engineering = internal_fields(page, server, api, projects)
    writes = []

    def lose_receipt(route):
        response = route.fetch()
        assert response.ok
        writes.append(route.request.post_data_json)
        route.abort("failed")

    page.route("**/api/m06/workbench/internal-save", lose_receipt)
    rental.fill("121.25")
    rental.press("Enter")
    expect(page.get_by_role("alert").filter(has_text="保存结果待核实")).to_be_visible()
    expect(rental).not_to_be_editable()
    expect(engineering).to_be_visible()
    expect(engineering.locator("input")).to_have_count(0)
    page.get_by_role("button", name="重读内租", exact=True).click()
    resume = page.get_by_role("button", name="已核对，保留输入继续", exact=True)
    expect(resume).to_be_enabled()
    resume.click()
    expect(rental).to_be_editable()
    expect(rental).to_have_value("121.25")
    rental.focus()
    rental.press("Enter")
    assert len(writes) == 1
    saved = next(
        item
        for item in workbench_page(api, ym)["effective"]
        if item["warehouse"] == project["warehouse_name"] and item["ym"] == ym
    )
    assert saved["values"]["mech_1"] == "121.25"


def test_settings_mouse_close_and_navigation_keep_only_effective_drafts(
    server, browser_page, api, disposable
):
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    page.locator(".mechanical-toolbar .ant-segmented-item").filter(
        has_text="表2 零租明细"
    ).click()
    page.get_by_role("button", name="车牌规则", exact=True).click()
    dialog = page.get_by_role("dialog", name="无需车牌设备关键词", exact=True)
    field = dialog.get_by_label("无需车牌设备关键词", exact=True)
    original = field.input_value()
    # Whitespace and duplicate lines do not change the settings accepted by the server.
    field.fill(original + "\n\n" + original.split("\n")[0])
    dialog.get_by_role("button", name="取消", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_role("button", name="车牌规则", exact=True).click()
    field.fill(original + "\n夜间草稿检查")
    page.go_back()
    expect(page.locator("#page-title")).to_have_text("项目档案")
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.go_forward()
    expect(field).to_have_value(original + "\n夜间草稿检查")
    dialog.get_by_role("button", name="取消", exact=True).click()
    confirmation = page.get_by_role("dialog", name="放弃未保存的修改？", exact=True)
    confirmation.get_by_role("button", name="继续编辑", exact=True).click()
    expect(field).to_have_value(original + "\n夜间草稿检查")
    dialog.get_by_role("button", name="关闭弹窗", exact=True).click()
    confirmation.get_by_role("button", name="放弃并关闭", exact=True).click()
    assert workbench_page(api)["settings"]["plate_keywords"] == [
        word for word in original.split("\n") if word
    ]

    page.get_by_role("button", name="管理显示名单", exact=True).click()
    picker = page.get_by_role("dialog", name="选择显示项目及顺序", exact=True)
    picker.get_by_role("button", name="全不选", exact=True).click()
    boxes = picker.get_by_role("checkbox")
    assert boxes.count() > 2
    boxes.nth(0).check()
    boxes.nth(1).check()
    picker.get_by_role("button", name="应用项目选择", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_role("button", name="管理显示名单", exact=True).click()
    # Reordering an unselected project changes no effective display setting.
    picker.locator(".export-project-row").nth(2).get_by_role(
        "button", name="下移", exact=False
    ).click()
    picker.get_by_role("button", name="取消", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_role("button", name="管理显示名单", exact=True).click()
    boxes.nth(0).uncheck()
    picker.get_by_role("button", name="取消", exact=True).click()
    confirmation.get_by_role("button", name="继续编辑", exact=True).click()
    expect(boxes.nth(0)).not_to_be_checked()
    boxes.nth(0).check()
    picker.get_by_role("button", name="取消", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
    page.get_by_role("button", name="管理显示名单", exact=True).click()
    picker.locator(".export-project-row").first.get_by_role(
        "button", name="下移", exact=False
    ).click()
    picker.get_by_role("button", name="关闭弹窗", exact=True).click()
    confirmation.get_by_role("button", name="放弃并关闭", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)


@pytest.mark.parametrize(
    ("kind", "receipt"),
    [("plate", "lost"), ("plate", "stale"), ("projects", "mismatch")],
)
def test_unknown_settings_receipt_keeps_input_and_rereads_without_repeat_write(
    server, browser_page, api, disposable, kind, receipt
):
    page, _ = browser_page
    open_page(page, server, "mechanical", "机械费")
    if kind == "plate":
        page.locator(".mechanical-toolbar .ant-segmented-item").filter(
            has_text="表2 零租明细"
        ).click()
        page.get_by_role("button", name="车牌规则", exact=True).click()
        dialog = page.get_by_role("dialog", name="无需车牌设备关键词", exact=True)
        field = dialog.get_by_label("无需车牌设备关键词", exact=True)
        draft = field.input_value() + "\n夜间回执检查" + receipt
        field.fill(draft)
        save = dialog.get_by_role("button", name="保存规则", exact=True)
    else:
        page.get_by_role("button", name="管理显示名单", exact=True).click()
        dialog = page.get_by_role("dialog", name="选择显示项目及顺序", exact=True)
        box = dialog.get_by_role("checkbox").first
        checked = not box.is_checked()
        box.set_checked(checked)
        save = dialog.get_by_role("button", name="应用项目选择", exact=True)
    writes = []

    def lose_receipt(route):
        response = route.fetch()
        assert response.ok
        writes.append(route.request.post_data_json)
        if receipt == "lost":
            route.abort("failed")
        else:
            result = response.json()
            if receipt == "stale":
                result["revision"] -= 1
            else:
                result["shown_projects"] = []
            route.fulfill(json=result)

    page.route("**/api/m06/workbench/settings", lose_receipt)
    save.click()
    expect(dialog.get_by_role("alert")).to_contain_text("保存结果待核实")
    expect(save).to_be_disabled()
    if kind == "plate":
        expect(field).to_have_value(draft)
    else:
        expect(box).to_be_checked(checked=checked)
    # Recovery remains available after leaving and returning to the retained page.
    page.go_back()
    expect(page.locator("#page-title")).to_have_text("项目档案")
    page.go_forward()
    expect(dialog.get_by_role("button", name="重新读取", exact=True)).to_be_visible()
    if receipt == "mismatch":
        page.route("**/api/m06/workbench/page?*", lambda route: route.abort("failed"))
        dialog.get_by_role("button", name="重新读取", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("待核实")
        expect(dialog.get_by_role("alert")).not_to_contain_text("修改已保存")
        expect(save).to_be_disabled()
        assert len(writes) == 1
        page.unroute("**/api/m06/workbench/page?*")
    dialog.get_by_role("button", name="重新读取", exact=True).click()
    expect(save).to_be_enabled()
    assert len(writes) == 1
    actual = workbench_page(api)["settings"]
    key = "plate_keywords" if kind == "plate" else "shown_projects"
    assert actual[key] == writes[0][key]
    dialog.get_by_role("button", name="取消", exact=True).click()
    expect(page.get_by_role("dialog")).to_have_count(0)
