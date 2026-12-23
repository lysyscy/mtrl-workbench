"""项目档案写入与读回浏览器回归。"""

from uuid import uuid4

from playwright.sync_api import expect
from test_preview import browser_page as browser_page
from test_preview import login
from test_preview import server as server


def synthetic(api):
    token = uuid4().hex[:10]
    response = api.post(
        "/api/m01/projects",
        json={
            "project_type": "normal",
            "name_full": "合成项目核验" + token,
            "disp": "合成核验" + token,
            "warehouse_name": "合成仓" + token,
        },
    )
    response.raise_for_status()
    return response.json()


def field_for(page, row):
    page.get_by_label("项目搜索", exact=True).fill(row["warehouse_name"])
    return page.locator(
        '.project-table .ag-row[row-id="' + str(row["id"]) + '"]'
    ).locator('input[aria-label^="展示名："]')


def test_project_confirmed_save_reads_back_actual_value(
    server, browser_page, api, disposable
):
    row = synthetic(api)
    page, _ = browser_page
    login(page, server)
    field = field_for(page, row)
    value = row["disp"] + "甲"
    with page.expect_response(
        lambda response: (
            response.url.endswith(f"/api/m01/projects/{row['id']}")
            and response.request.method == "PUT"
        )
    ) as written:
        field.fill(value)
        field.press("Enter")
    assert written.value.status == 200
    assert written.value.json()["disp"] == value
    expect(field).to_be_editable()
    expect(field).to_have_value(value)
