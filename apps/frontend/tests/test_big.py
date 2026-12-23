"""Real monthly rows, stable edit width and per-month selection/export writes."""

from decimal import Decimal
import json
import re

import openpyxl
import pytest
from playwright.sync_api import expect
from test_preview import browser_page as browser_page
from test_preview import server as server
from live_data import get, money, open_page


BIG_GRID = ".big-month:not([hidden]) .big-grid[data-layout-state]"
MANUAL_FIELDS = ("open_ym", "mech_est", "contract", "output_cum", "note")
CELL_URL = "/api/m07/big/cell"


def ready_grid(page):
    grid = page.locator(BIG_GRID)
    expect(grid).to_have_attribute("data-layout-state", "ready")
    expect(grid).to_be_visible()
    return grid


def cell_at(grid, warehouse, field):
    return grid.locator(
        f'.ag-row[row-id={json.dumps(warehouse, ensure_ascii=False)}] [col-id="{field}"]'
    )


def edit(cell):
    cell.locator(".read-mode-cell-trigger").click()
    field = cell.locator("input")
    expect(field).to_be_focused()
    return field


def headers(grid):
    return grid.locator(".ag-header-cell[col-id]").evaluate_all(
        'cells => Object.fromEntries(cells.map(c => [c.getAttribute("col-id"), c.getBoundingClientRect().width]))'
    )


def following_month(ym, offset):
    year, month = map(int, ym.split("-"))
    y, m = divmod(year * 12 + month - 1 + offset, 12)
    return f"{y:04d}-{m + 1:02d}"


def choose_month(page, ym):
    trigger = page.locator(".big-period .business-period-trigger")
    expect(trigger).to_have_attribute(
        "aria-label", re.compile(r"^大表核算月：\d{4}-\d{2}$")
    )
    expect(trigger).to_be_visible()
    picker = page.get_by_role("button", name=f"大表核算月：{ym}", exact=True)
    if not picker.count():
        current = int(trigger.get_attribute("aria-label").split("：", 1)[1][:4])
        year, month = map(int, ym.split("-"))
        trigger.click()
        dialog = page.get_by_role("dialog", name="大表核算月选择")
        for _ in range(abs(year - current)):
            dialog.get_by_role(
                "button", name="下一年" if year > current else "上一年"
            ).click()
        dialog.get_by_role("button", name=f"{year}年{month}月", exact=True).click()
        expect(picker).to_be_visible()
    return ready_grid(page)


def test_real_month_rows_and_totals_match_api(server, browser_page, api):
    page, _ = browser_page
    data = get(api, "/api/m07/big")
    assert data["rows"], "真实副本没有大表项目，显示代表未覆盖"
    page.add_init_script("""window.__bigFirstRows=[];function sample(){
      const grid=document.querySelector('.big-month:not([hidden]) .big-grid');
      if(grid?.checkVisibility({checkVisibilityCSS:true})&&!grid.inert&&!grid.closest('.page-view')?.inert&&window.__bigFirstRows.length<30){
        const ids=[...new Set([...grid.querySelectorAll('.ag-row[row-id]')].map(row=>row.getAttribute('row-id')))];
        if(ids.length)window.__bigFirstRows.push(ids);
      }window.__bigRowFrame=requestAnimationFrame(sample);
    }requestAnimationFrame(sample);""")
    open_page(page, server, "big", "月度会大表")
    choose_month(page, data["month"])
    row = data["rows"][0]
    grid = ready_grid(page)
    expect(cell_at(grid, row["warehouse"], "display")).to_have_text(row["display"])
    expected = "—" if row["auto"]["hw_cum"] is None else money(row["auto"]["hw_cum"])
    expect(cell_at(grid, row["warehouse"], "hw_cum")).to_have_text(expected)
    expect(page.get_by_label("定位大表项目", exact=True)).to_have_count(0)
    assert page.locator(
        '.big-month:not([hidden]) .ag-cell[col-id="hw_cum"]'
    ).evaluate_all("cells=>cells.every(c=>c.scrollWidth<=c.clientWidth+1)")
    page.wait_for_function("window.__bigFirstRows.length>=30")
    samples = page.evaluate("window.__bigFirstRows")
    page.evaluate("cancelAnimationFrame(window.__bigRowFrame)")
    expected = {r["warehouse"] for r in data["rows"]} | {"__total"}
    assert all(set(ids) == expected for ids in samples), samples


@pytest.mark.parametrize(
    ("width", "height", "scale_css"), [(1920, 1080, "1"), (2560, 1440, "1.12")]
)
def test_real_month_cell_focus_and_desktop_geometry(
    server, browser_page, api, disposable, width, height, scale_css
):
    page, _ = browser_page
    original = get(api, "/api/m15/theme", surface="react")
    scale = next(
        item for item in original["scales"] if float(item["css"]) == float(scale_css)
    )
    assert api.post("/api/m15/ui-scale", json={"ui_scale": scale["key"]}).is_success
    try:
        page.set_viewport_size({"width": width, "height": height})
        data = get(api, "/api/m07/big")
        row = data["rows"][0]
        open_page(page, server, "big", "月度会大表")
        grid = choose_month(page, data["month"])
        expect(page.locator(".big-page input")).to_have_count(0)
        expect(grid.locator(".read-mode-cell-trigger")).to_have_count(
            len(data["rows"]) * 5
        )
        expect(grid.locator('[col-id="oil"] .read-mode-cell')).to_have_count(0)
        base_widths = headers(grid)
        assert len(base_widths) == 20
        overflow = grid.evaluate("""root => {
          const viewport = root.querySelector('.ag-body-horizontal-scroll-viewport');
          const view = root.closest('.page-view');
          return { grid: viewport.scrollWidth - viewport.clientWidth, page: view.scrollWidth - view.clientWidth,
                   document: document.documentElement.scrollWidth - innerWidth };
        }""")
        assert overflow == {"grid": 0, "page": 0, "document": 0}, (
            overflow,
            base_widths,
        )
        counts = grid.evaluate("""grid => ({ grid: grid.querySelectorAll('*').length,
          page: grid.closest('.big-page').querySelectorAll('*').length, document: document.querySelectorAll('*').length })""")
        page.evaluate("""() => {
          window.bigFocus = [];
          let clicked;
          document.addEventListener('click', event => {
            if (event.target.closest('.big-grid .read-mode-cell-trigger')) clicked = event.timeStamp;
          }, true);
          document.addEventListener('focusin', event => {
            if (event.target.matches('.big-grid .read-mode-cell-editor input')) window.bigFocus.push(performance.now() - clicked);
          });
        }""")
        for key in MANUAL_FIELDS:
            field = edit(cell_at(grid, row["warehouse"], key))
            expect(field).to_have_value(row["manual"][key]["value"] or "")
            expect(page.locator(".big-page input")).to_have_count(1)
            geometry = field.evaluate("""input => {
              const a = input.getBoundingClientRect(), cell = input.closest('.ag-cell').getBoundingClientRect();
              return { height: a.height, top: a.top-cell.top, bottom: cell.bottom-a.bottom,
                       border: parseFloat(getComputedStyle(input).borderTopWidth) };
            }""")
            assert abs(geometry["height"] - 28 * float(scale_css)) < 0.1, geometry
            assert abs(geometry["top"] - geometry["bottom"]) <= 1, geometry
            assert min(geometry["top"], geometry["bottom"]) >= 2, geometry
            assert geometry["border"] == 1, geometry
            assert headers(grid) == base_widths
            field.press("Escape")
            expect(page.locator(".big-page input")).to_have_count(0)
        timings = page.evaluate("window.bigFocus")
        assert len(timings) == 5, timings
        assert max(timings) <= 25, timings
        print(
            f"/big {width}x{height} @{scale_css} 输入=0，DOM={counts}，横向溢出={overflow}，获焦毫秒={timings}，编辑框={geometry}"
        )
    finally:
        assert api.post(
            "/api/m15/ui-scale", json={"ui_scale": original["ui_scale"]}
        ).is_success


def test_half_screen_long_note_stays_readable_and_width_is_stable(
    server, browser_page, api, disposable
):
    page, _ = browser_page
    data = get(api, "/api/m07/big")
    month = data["month"]
    row = data["rows"][0]
    note = "本月备注核对材料采购及周转情况现场记录完整保留便于对照" * 2
    assert api.post(
        CELL_URL,
        json={
            "month": month,
            "warehouse": row["warehouse"],
            "key": "note",
            "raw": note,
        },
    ).json()["ok"]
    page.set_viewport_size({"width": 960, "height": 1000})
    open_page(page, server, "big", "月度会大表")
    grid = choose_month(page, month)
    cell = cell_at(grid, row["warehouse"], "note")
    trigger = cell.get_by_role("button")
    trigger.scroll_into_view_if_needed()
    expect(trigger).to_have_text(note)
    before = headers(grid)
    geometry = trigger.evaluate("""button => ({
      rowHeight: button.closest('.ag-row').getBoundingClientRect().height,
      clipped: button.scrollHeight > button.clientHeight || button.scrollWidth > button.clientWidth
    })""")
    assert before["note"] >= 156, (before, geometry)
    assert 35 < geometry["rowHeight"] < 150, (before, geometry)
    assert not geometry["clipped"], (before, geometry)
    field = edit(cell)
    expect(field).to_have_value(note)
    assert headers(grid) == before
    field.press("Escape")
    expect(trigger).to_have_text(note)
    page.set_viewport_size({"width": 1920, "height": 1080})
    page.wait_for_function(
        """selector => {
      const viewport = document.querySelector(selector + ' .ag-body-horizontal-scroll-viewport');
      return viewport && viewport.scrollWidth === viewport.clientWidth;
    }""",
        arg=BIG_GRID,
    )
    page.set_viewport_size({"width": 960, "height": 1000})
    page.wait_for_function(
        """([selector, width]) =>
      document.querySelector(selector + ' .ag-header-cell[col-id="note"]')?.offsetWidth === width
    """,
        arg=[BIG_GRID, before["note"]],
    )
    print(
        f"960×1000，备注 {len(note)} 字，列宽 {before['note']:g}px，行高 {geometry['rowHeight']:g}px，编辑宽度漂移 0px"
    )


def test_real_carried_override_clear_preserves_width_and_next_draft(
    server, browser_page, api, disposable, preview_screenshot
):
    page, _ = browser_page
    baseline = get(api, "/api/m07/big")
    candidates = (
        following_month(baseline["month"], offset) for offset in range(25, 46, 2)
    )
    source = next(
        month
        for month in candidates
        if not get(api, "/api/m07/big", period=following_month(month, 1))["selection"][
            "fixed"
        ]
    )
    month = following_month(source, 1)
    base = get(api, "/api/m07/big", period=source)
    warehouse = base["rows"][0]["warehouse"]
    original = "1234.50"
    carried_values = {"mech_est": original, "contract": "50000000.00", "note": "原备注"}
    for key, value in carried_values.items():
        assert api.post(
            CELL_URL,
            json={"month": source, "warehouse": warehouse, "key": key, "raw": value},
        ).json()["ok"]
    assert get(api, "/api/m07/big", period=month)["selection"] == {
        "fixed": False,
        "source": source,
    }
    open_page(page, server, "big", "月度会大表")
    grid = choose_month(page, month)
    assert get(api, "/api/m07/big", period=month)["selection"] == {
        "fixed": False,
        "source": source,
    }
    cell = cell_at(grid, warehouse, "mech_est")
    badge = cell.locator(".big-carry-tag")
    trigger = cell.locator(".read-mode-cell-trigger")
    expect(badge).to_have_text(source[2:])
    expect(badge).to_have_attribute("title", f"带入自 {source}")
    expect(trigger).to_have_accessible_description(f"带入自 {source}")
    expect(trigger).to_contain_text(money(original))
    assert badge.evaluate("""tag => {
      const value = tag.previousElementSibling.getBoundingClientRect(), badge = tag.getBoundingClientRect();
      return badge.top < value.bottom && value.top < badge.bottom;
    }""")
    carried_color = cell.locator(".big-carried-value").evaluate(
        "e=>getComputedStyle(e).color"
    )
    before = headers(grid)
    assert len(before) == 20
    page.evaluate(
        """root => {
      window.bigWidthFrames=[];
      window.bigWidthObserver=new MutationObserver(sample);
      function sample() {
        window.bigWidthFrames.push(Object.fromEntries([...root.querySelectorAll('.ag-header-cell[col-id]')]
          .map(e=>[e.getAttribute('col-id'),e.getBoundingClientRect().width])));
      }
      window.bigWidthObserver.observe(root.querySelector('.ag-header'), {subtree:true,attributes:true,attributeFilter:['style']});
      window.bigWidthFrame=0;
      function tick() { sample(); window.bigWidthFrame=requestAnimationFrame(tick); }
      tick();
    }""",
        grid.element_handle(),
    )
    writes = []
    page.on(
        "request",
        lambda request: (
            writes.append(request.post_data_json)
            if request.method == "POST" and request.url.endswith(CELL_URL)
            else None
        ),
    )
    readback_url = f"/api/m07/big?period={month}"

    def is_readback(response):
        return response.url.endswith(readback_url) and response.ok

    held = []

    def hold_readback(route):
        held.append(route)
        page.evaluate("window.bigReadbackHeld = true")

    page.route("**" + readback_url, hold_readback)
    editor = edit(cell)
    expect(editor).to_have_value(original)
    assert headers(grid) == before
    changed = "1234567890123456.75"
    editor.fill(changed)
    assert headers(grid) == before
    next_cell = cell_at(grid, warehouse, "contract")
    contract_override = "60000000.00"
    with page.expect_request("**" + readback_url):
        next_editor = edit(next_cell)
        expect(next_editor).to_have_value(carried_values["contract"])
        next_editor.fill(contract_override)
    page.wait_for_function("window.bigReadbackHeld === true")
    assert len(writes) == 1, writes
    assert writes[0]["key"] == "mech_est", writes
    with page.expect_response(is_readback):
        held.pop().continue_()
    page.unroute("**" + readback_url)
    expect(trigger).to_have_text(money(changed))
    expect(trigger).not_to_have_accessible_description(re.compile(r"^带入自 "))
    expect(badge).to_have_count(0)
    assert trigger.evaluate("e=>getComputedStyle(e).color") != carried_color
    expect(next_editor).to_be_focused()
    expect(next_editor).to_have_value(contract_override)
    expect(grid.locator("input")).to_have_count(1)
    with page.expect_response(is_readback):
        next_editor.press("Enter")
    ready_grid(page)
    expect(next_cell.locator(".read-mode-cell-trigger")).to_have_text(
        money(contract_override)
    )
    assert headers(grid) == before
    assert trigger.evaluate(
        "e=>e.scrollWidth<=e.clientWidth && e.scrollHeight<=e.clientHeight"
    )
    assert cell.evaluate("e=>e.scrollHeight<=e.clientHeight")
    assert get(api, "/api/m07/big", period=month)["selection"] == {
        "fixed": True,
        "source": month,
    }
    page.evaluate(
        "window.bigWidthObserver.disconnect(); cancelAnimationFrame(window.bigWidthFrame)"
    )
    frames = page.evaluate("window.bigWidthFrames")
    assert frames
    assert all(frame == before for frame in frames)
    page.reload()
    grid = choose_month(page, month)
    assert headers(grid) == before
    expect(trigger).to_have_text(money(changed))
    editor = edit(cell)
    editor.fill("")
    with page.expect_response(is_readback):
        editor.press("Enter")
    ready_grid(page)
    expect(badge).to_have_text(source[2:])
    expect(trigger).to_contain_text(money(original))
    expect(grid.locator("input")).to_have_count(0)
    assert headers(grid) == before
    assert [(write["key"], write["raw"]) for write in writes] == [
        ("mech_est", changed),
        ("contract", contract_override),
        ("mech_est", ""),
    ]
    fresh = get(api, "/api/m07/big", period=month)
    assert next(r for r in fresh["rows"] if r["warehouse"] == warehouse)["manual"][
        "mech_est"
    ] == {"value": original, "from": source}
    expect(grid.locator(".read-mode-cell-feedback,.ant-message")).to_have_count(0)
    screenshot = preview_screenshot("big-carried-cleared")
    assert json.loads(screenshot.with_suffix(".json").read_text(encoding="utf-8"))[
        "identity_verified"
    ]
    height = grid.evaluate(
        'g=>Math.ceil(g.closest(".big-page").getBoundingClientRect().bottom)+40'
    )
    page.set_viewport_size({"width": 1920, "height": height})
    ready_grid(page)
    assert grid.evaluate(
        'g=>{const v=g.closest(".page-view");return v.scrollHeight===v.clientHeight}'
    )
    note = cell_at(grid, warehouse, "note")
    long_note = "跨月大表列宽核对。" * 28
    note_editor = edit(note)
    note_editor.fill(long_note)
    with page.expect_response(is_readback):
        with page.expect_response("**" + CELL_URL) as saved:
            note_editor.press("Enter")
        assert saved.value.ok
        assert saved.value.json()["ok"]
    expect(note.locator(".read-mode-cell-trigger")).to_have_text(long_note)
    page.wait_for_function("""() => {
      const view = document.querySelector('.big-page').closest('.page-view');
      return view.scrollHeight > view.clientHeight;
    }""")
    ready_grid(page)
    assert headers(grid) == before
    page.reload()
    grid = choose_month(page, month)
    expect(note.locator(".read-mode-cell-trigger")).to_have_text(long_note)
    assert headers(grid) == before
    print(
        f"/big 浏览、激活、输入、保存读回、重载、清空和纵滚出现的 20 列漂移=0px，连续采样 {len(frames)} 次"
    )


def test_real_contract_save_reads_back_with_missing_output(
    server, browser_page, api, disposable
):
    page, _ = browser_page
    current = get(api, "/api/m07/big")["month"]
    data = get(api, "/api/m07/big", period=following_month(current, -1))
    row = next(
        (
            item
            for item in data["rows"]
            if item["manual"]["output_cum"]["value"] is None
            and item["manual"]["contract"]["value"] is None
        ),
        None,
    )
    assert row is not None, "真实副本缺少合同价和产值累计均为空的项目"
    open_page(page, server, "big", "月度会大表")
    grid = choose_month(page, data["month"])
    cell = cell_at(grid, row["warehouse"], "contract")
    trigger = cell.locator(".read-mode-cell-trigger")
    rate = cell_at(grid, row["warehouse"], "output_rate")
    expect(rate).to_have_text("—")

    edit(cell).fill("200.00")
    read_url = f"/api/m07/big?period={data['month']}"
    with page.expect_response(
        lambda r: r.url.endswith(read_url) and r.request.method == "GET"
    ) as readback:
        with page.expect_response(
            lambda r: r.url.endswith("/api/m07/big/cell") and r.request.method == "POST"
        ) as save:
            page.get_by_role("heading", name="月度会大表", exact=True).click()
    assert save.value.ok
    assert save.value.json()["ok"]
    assert readback.value.ok, f"保存后的大表重读 HTTP {readback.value.status}"
    expect(page.get_by_role("button", name="取消未保存修改", exact=True)).to_have_count(
        0
    )
    expect(trigger).to_have_text("200.00")
    expect(rate).to_have_text("—")

    fresh = get(api, "/api/m07/big", period=data["month"])
    saved_row = next(
        item for item in fresh["rows"] if item["warehouse"] == row["warehouse"]
    )
    assert Decimal(saved_row["manual"]["contract"]["value"]) == Decimal("200.00")
    assert saved_row["derived"]["output_rate"] is None
    for key in row["manual"].keys() - {"contract"}:
        assert saved_row["manual"][key] == row["manual"][key]
    assert [
        item for item in fresh["rows"] if item["warehouse"] != row["warehouse"]
    ] == [item for item in data["rows"] if item["warehouse"] != row["warehouse"]]

    writes = []
    page.on(
        "request",
        lambda req: (
            writes.append(req)
            if req.url.endswith("/api/m07/big/cell") and req.method == "POST"
            else None
        ),
    )
    page.route("**" + read_url, lambda route: route.abort("failed"))
    edit(cell).fill("201.25")
    page.get_by_role("heading", name="月度会大表", exact=True).click()
    expect(
        page.locator('.big-month:not([hidden]) > .notice[role="alert"]').filter(
            has_text="已保存，重读失败"
        )
    ).to_be_visible()
    expect(trigger).to_contain_text("201.25")
    expect(trigger).to_be_disabled()
    expect(grid.locator(".read-mode-cell-trigger:enabled")).to_have_count(0)
    expect(cell.get_by_role("button", name="取消", exact=True)).to_have_count(0)
    confirm = page.get_by_role("button", name="已核对，保留输入继续", exact=True)
    expect(confirm).to_be_disabled()

    page.unroute("**" + read_url)
    page.get_by_role("button", name="重读核对", exact=True).click()
    expect(confirm).to_be_enabled()
    confirm.click()
    expect(trigger).to_be_enabled()
    expect(trigger).to_have_text("201.25")
    expect(grid.locator("input")).to_have_count(0)
    assert len(writes) == 1


def test_real_rejected_cell_shows_reason_retry_and_cancel(
    server, browser_page, api, disposable
):
    page, _ = browser_page
    data = get(api, "/api/m07/big")
    row = data["rows"][0]
    open_page(page, server, "big", "月度会大表")
    grid = choose_month(page, data["month"])
    cell = cell_at(grid, row["warehouse"], "mech_est")
    trigger = cell.locator(".read-mode-cell-trigger")
    before = trigger.inner_text()
    field = edit(cell)
    field.fill("非法金额")
    with page.expect_response("**" + CELL_URL) as rejected:
        field.press("Enter")
    receipt = rejected.value.json()
    assert not receipt["ok"]
    expect(cell.get_by_role("alert")).to_have_text(receipt["message"])
    assert cell.evaluate("e=>e.scrollHeight<=e.clientHeight")
    with page.expect_response("**" + CELL_URL) as retry:
        cell.get_by_role("button", name="重试", exact=True).click()
    assert retry.value.json() == receipt
    expect(cell.get_by_role("alert")).to_have_text(receipt["message"])
    cell.get_by_role("button", name="取消", exact=True).click()
    expect(cell.get_by_role("alert")).to_have_count(0)
    expect(
        page.locator('.big-month:not([hidden]) > .notice[role="alert"]')
    ).to_have_count(0)
    expect(trigger).to_have_text(before)
    expect(grid.locator("input")).to_have_count(0)


def test_real_selection_freezes_by_month_and_post_export(
    server, browser_page, api, disposable, tmp_path
):
    page, _ = browser_page
    baseline = get(api, "/api/m07/big")
    month = baseline["month"]
    pair = next(
        (
            (following_month(month, n), following_month(month, n + 1))
            for n in range(1, 25)
            if not get(api, "/api/m07/big", period=following_month(month, n))[
                "selection"
            ]["fixed"]
            and not get(api, "/api/m07/big", period=following_month(month, n + 1))[
                "selection"
            ]["fixed"]
        ),
        None,
    )
    assert pair, "真实副本最近24个月均已固定，继承到首次固定场景未覆盖"
    first, second = pair
    original = get(api, "/api/m07/big", period=month)["selected"]
    open_page(page, server, "big", "月度会大表")
    choose_month(page, first)
    page.get_by_role("button", name="选择项目与排序…", exact=True).click()
    dialog = page.locator(".big-order-dialog")
    dialog.get_by_role("button", name="保存项目与顺序", exact=True).click()
    expect(dialog).not_to_be_visible()
    fixed = get(api, "/api/m07/big", period=first)
    assert fixed["selection"] == {"fixed": True, "source": first}
    choose_month(page, second)
    inherited = get(api, "/api/m07/big", period=second)
    assert inherited["selected"] == fixed["selected"]
    assert inherited["selection"] == {"fixed": False, "source": first}
    page.get_by_role("button", name="导出文件…", exact=True).click()
    with page.expect_request(
        lambda r: "/api/m07/big/export?" in r.url and r.method == "POST"
    ):
        with page.expect_download() as event:
            page.locator(".settlement-export-dialog").get_by_role(
                "button", name="保存到本地", exact=True
            ).click()
    path = tmp_path / "big.xlsx"
    event.value.save_as(path)
    workbook = openpyxl.load_workbook(path, data_only=False)
    try:
        assert workbook.sheetnames == ["Sheet1"]
        sheet = workbook["Sheet1"]
        assert sheet.max_column == 20
        assert sheet.max_row == len(inherited["rows"]) + 5
        assert [
            sheet["A2"].value,
            sheet["B2"].value,
            sheet["D2"].value,
            sheet["H2"].value,
        ] == ["序号", "项目名称", "辅材使用（不含税）", "外租使用（含税）"]
        auto_fields = (
            "hw_cum",
            "hw_mon",
            "qt_cum",
            "qt_mon",
            "rent_cum",
            "rent_mon",
            "lease_cum",
            "lease_mon",
        )
        for index, row in enumerate(inherited["rows"], start=5):
            auto, derived, hand = row["auto"], row["derived"], row["manual"]
            expected = [
                row["seq"],
                row["display"],
                hand["open_ym"]["value"],
                *(auto[key] for key in auto_fields),
                derived["total_cum"],
                hand["mech_est"]["value"],
                derived["use_rate"],
                derived["output_rate"],
                hand["contract"]["value"],
                hand["output_cum"]["value"],
                derived["mat_cum"],
                hand["oil"]["value"],
                hand["note"]["value"],
            ]
            for col, value in enumerate(expected, start=1):
                actual = sheet.cell(index, col).value
                if col in (2, 3, 20) or value is None:
                    assert actual == value, (index, col, actual, value)
                else:
                    assert Decimal(str(actual)) == Decimal(str(value)), (
                        index,
                        col,
                        actual,
                        value,
                    )
        total_row = sheet.max_row
        assert sheet.cell(total_row, 1).value == "合计："
        assert f"A{total_row}:C{total_row}" in {
            str(region) for region in sheet.merged_cells.ranges
        }
        sum_columns = dict(
            zip(
                "DEFGHIJKLMPQRS",
                (
                    *auto_fields,
                    "total_cum",
                    "mech_est",
                    "contract",
                    "output_cum",
                    "mat_cum",
                    "oil",
                ),
                strict=True,
            )
        )
        for column, key in sum_columns.items():
            actual, value = (
                sheet[f"{column}{total_row}"].value,
                inherited["totals"][key],
            )
            if value is None:
                assert actual is None
            else:
                assert Decimal(str(actual)) == Decimal(value)
        assert all(
            cell.data_type != "f" for row in sheet.iter_rows(min_row=5) for cell in row
        )
    finally:
        workbook.close()
    assert get(api, "/api/m07/big", period=second)["selection"] == {
        "fixed": True,
        "source": second,
    }
    assert get(api, "/api/m07/big", period=month)["selected"] == original


def test_real_post_export_pause_and_lost_response_lock_until_readback(
    server, browser_page, api, disposable
):
    page, _ = browser_page
    data = get(api, "/api/m07/big")
    base = data["month"]
    response = api.post(
        CELL_URL,
        json={
            "month": base,
            "warehouse": data["rows"][0]["warehouse"],
            "key": "oil",
            "raw": "1.25",
        },
    )
    assert response.json()["ok"] is False
    candidates = (following_month(base, offset) for offset in range(1, 25))
    ym = next(
        (
            month
            for month in candidates
            if not get(api, "/api/m07/big", period=month)["selection"]["fixed"]
        ),
        None,
    )
    assert ym, "真实副本最近24个月均固定，首次导出未知状态未覆盖"
    open_page(page, server, "big", "月度会大表")
    choose_month(page, ym)
    pending = []
    downloads = []
    export_url = "**/api/m07/big/export?period=" + ym
    read_url = "**/api/m07/big?period=" + ym
    page.route(export_url, lambda route: pending.append(route))
    page.route(read_url, lambda route: route.abort("failed"))
    page.on("download", lambda download: downloads.append(download))
    page.get_by_role("button", name="导出文件…", exact=True).click()
    page.locator(".settlement-export-dialog").get_by_role(
        "button", name="保存到本地", exact=True
    ).click()
    assert len(pending) == 1
    page.evaluate("document.querySelector('a[href=\"/preview/projects\"]').click()")
    expect(page.locator("#page-title")).to_have_text("项目档案")
    route = pending.pop()
    response = route.fetch()
    assert response.status == 200
    route.abort("failed")
    assert get(api, "/api/m07/big", period=ym)["selection"] == {
        "fixed": True,
        "source": ym,
    }
    page.get_by_role("link", name="月度会大表", exact=True).click()
    scope = page.locator(".big-month:not([hidden])")
    expect(scope.get_by_role("alert").first).to_contain_text("待核实")
    expect(
        scope.get_by_role("button", name="选择项目与排序…", exact=True)
    ).to_be_disabled()
    assert not downloads
    page.unroute(export_url)
    page.unroute(read_url)
    scope.get_by_role("button", name="重读核对", exact=True).click()
    expect(
        scope.get_by_role("button", name="已核对，保留输入继续", exact=True)
    ).to_be_enabled()
    scope.get_by_role("button", name="已核对，保留输入继续", exact=True).click()
    expect(
        scope.get_by_role("button", name="选择项目与排序…", exact=True)
    ).to_be_enabled()
    assert not downloads
