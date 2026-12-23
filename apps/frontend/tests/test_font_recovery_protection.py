"""System font startup and retained workspace reload protection."""

from urllib.parse import urlsplit

from playwright.sync_api import expect

from test_async_layout_ownership import FRONTEND, bundle_browser_specimen
from test_preview import browser_page as browser_page
from test_preview import login
from test_preview import server as server


def test_system_font_startup_without_webfont_requests(server, browser_page):
    page, _ = browser_page
    font_requests, errors = [], []
    page.on(
        "request",
        lambda request: (
            font_requests.append(request.url)
            if urlsplit(request.url).path.startswith("/static/fonts/")
            else None
        ),
    )
    page.on(
        "console",
        lambda message: (
            errors.append(message.text) if message.type == "error" else None
        ),
    )
    page.on(
        "requestfailed", lambda request: errors.append((request.url, request.failure))
    )
    page.on(
        "response",
        lambda response: (
            errors.append((response.url, response.status))
            if response.status >= 400
            else None
        ),
    )
    page.add_init_script("""window.fontStartup = {loads: 0, banner: false};
      document.fonts.load = () => {
        window.fontStartup.loads++;
        return new Promise(() => {});
      };
      new MutationObserver(() => {
        window.fontStartup.banner ||= [...document.querySelectorAll('[role=status],[role=alert]')]
          .some(node => /正在准备界面|部分字体未能加载/.test(node.textContent));
      }).observe(document, {childList:true, subtree:true});""")

    login(page, server)
    page.wait_for_load_state("networkidle")
    page.goto(server + "/preview/notices")
    expect(
        page.get_by_role("region", name="付款通知书列表", exact=True)
    ).to_be_visible()
    expect(page.locator(".workspace")).not_to_have_attribute("inert", "")
    expect(page.locator(".page-loading")).to_have_count(0)
    assert page.evaluate("window.fontStartup") == {"loads": 0, "banner": False}
    assert page.evaluate("document.fonts.size") == 0
    assert not font_requests, font_requests
    assert not errors, errors


def test_workspace_reload_replaces_document(server, browser_page):
    page, _ = browser_page
    source = """
import {createElement as h} from 'react';
import {createRoot} from 'react-dom/client';
import {WorkspaceReloadButton} from '__PAGE_ERROR__';
window.specimenDocument = crypto.randomUUID();
createRoot(document.getElementById('probe')).render(h(WorkspaceReloadButton, null, '重新加载页面'));
""".replace("__PAGE_ERROR__", (FRONTEND / "src/app/page-error.tsx").as_posix())
    bundle = bundle_browser_specimen(source)
    document_url = str(server) + "/preview/__workspace_reload_specimen__"
    script_url = document_url + ".js"
    page.route(
        script_url,
        lambda route: route.fulfill(content_type="application/javascript", body=bundle),
    )
    page.route(
        document_url,
        lambda route: route.fulfill(
            content_type="text/html",
            body='<!doctype html><meta charset="utf-8"><div id="probe"></div><script src="'
            + script_url
            + '"></script>',
        ),
    )
    page.goto(document_url, wait_until="domcontentloaded")
    original = page.evaluate("window.specimenDocument")
    page.get_by_role("button", name="重新加载页面", exact=True).click()
    page.wait_for_function(
        "original => window.specimenDocument && window.specimenDocument !== original",
        arg=original,
    )
