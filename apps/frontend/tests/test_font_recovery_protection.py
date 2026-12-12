"""System font startup and retained workspace reload protection."""
from urllib.parse import urlsplit

from playwright.sync_api import expect

from test_async_layout_ownership import FRONTEND, bundle_browser_specimen
from test_preview import browser_page, login, server  # noqa: F401


def test_system_font_startup_without_webfont_requests(server, browser_page):
    page, _ = browser_page
    font_requests, errors = [], []
    page.on('request', lambda request: font_requests.append(request.url)
            if urlsplit(request.url).path.startswith('/static/fonts/') else None)
    page.on('console', lambda message: errors.append(message.text) if message.type == 'error' else None)
    page.on('requestfailed', lambda request: errors.append((request.url, request.failure)))
    page.on('response', lambda response: errors.append((response.url, response.status))
            if response.status >= 400 else None)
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
    page.wait_for_load_state('networkidle')
    page.goto(server + '/preview/notices')
    expect(page.get_by_role('region', name='付款通知书列表', exact=True)).to_be_visible()
    expect(page.locator('.workspace')).not_to_have_attribute('inert', '')
    expect(page.locator('.page-loading')).to_have_count(0)
    assert page.evaluate('window.fontStartup') == {'loads': 0, 'banner': False}
    assert page.evaluate('document.fonts.size') == 0
    assert not font_requests, font_requests
    assert not errors, errors


def test_workspace_reload_respects_replay_in_flight_and_unknown(server, browser_page):
    """Exercise the real scoped reload guard with controlled replay state."""
    page, _ = browser_page
    source = """
import {createElement as h, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {HistoryScope, useHistoryState} from '__HISTORY__';
import {WorkspaceReloadButton} from '__PAGE_ERROR__';
import {useDialogClose} from '__DIALOG_CLOSE__';

window.specimenDocument = crypto.randomUUID();
function ReplayStateControls() {
  const {setBusy, setUncertain} = useHistoryState();
  const [open,setOpen] = useState(false);
  // The same mounted component can retain old input after the user closes it.
  useDialogClose({active:false, open, dirty:true, busy:false, close:()=>setOpen(false)});
  return h('div', null, ['busy', 'uncertain', 'retained', 'idle'].map(state => h('button', {
    key: state,
      onClick: () => {setBusy(state === 'busy'); setUncertain(state === 'uncertain'); setOpen(state === 'retained');}
  }, state)), h(WorkspaceReloadButton, null, '重新加载页面'));
}
createRoot(document.getElementById('probe')).render(h(HistoryScope, null, h(ReplayStateControls)));
""".replace('__HISTORY__', (FRONTEND / 'src/shared/history/history.tsx').as_posix()).replace(
        '__PAGE_ERROR__', (FRONTEND / 'src/app/page-error.tsx').as_posix()).replace(
        '__DIALOG_CLOSE__', (FRONTEND / 'src/shared/ui/dialog-close.tsx').as_posix())
    bundle = bundle_browser_specimen(source)
    # This page renders only the production guard and its context, with no
    # business requests. Reload still replaces the real browser document.
    document_url = str(server) + '/preview/__workspace_reload_guard_specimen__'
    script_url = document_url + '.js'
    page.route(script_url, lambda route: route.fulfill(content_type='application/javascript', body=bundle))
    page.route(document_url, lambda route: route.fulfill(content_type='text/html', body=
        '<!doctype html><meta charset="utf-8"><div id="probe"></div><script src="' + script_url + '"></script>'))
    page.goto(document_url, wait_until='domcontentloaded')
    original_document = page.evaluate('window.specimenDocument')
    assert original_document
    retry = page.get_by_role('button', name='重新加载页面', exact=True)
    for state, reason in [('busy', '操作历史正在处理'), ('uncertain', '操作历史结果待核实'), ('retained', '未保存')]:
        page.get_by_role('button', name=state, exact=True).click()
        retry.click()
        expect(page.get_by_role('status')).to_contain_text(reason)
        assert page.evaluate('window.specimenDocument') == original_document

    page.get_by_role('button', name='idle', exact=True).click()
    retry.click()
    page.wait_for_function('original => window.specimenDocument && window.specimenDocument !== original',
                           arg=original_document)
