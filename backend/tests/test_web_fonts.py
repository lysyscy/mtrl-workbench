"""System font themes and retired font URLs."""

from fastapi.testclient import TestClient

from app.main import create_app
from app.mod15_user.page import login_html


def test_login_and_react_theme_use_system_fonts():
    assert 'href="/static/theme.css"' in login_html()
    stack = "'Microsoft YaHei UI','Microsoft YaHei','PingFang SC','Segoe UI',system-ui,sans-serif"
    with TestClient(create_app(), client=('127.0.0.1', 50123)) as client:
        for url in ['/static/theme.css', '/static/theme.css?surface=react']:
            response = client.get(url)
            assert response.status_code == 200
            assert f'--fs:{stack}' in response.text
            assert '--fm:var(--fs)' in response.text
            assert '/static/fonts/' not in response.text
            assert '@font-face' not in response.text


def test_retired_font_urls_return_404():
    with TestClient(create_app(), client=('127.0.0.1', 50123)) as client:
        for url in ['/static/fonts/misans-web.css', '/static/fonts/MiSans-Regular.woff2']:
            assert client.get(url).status_code == 404
