"""System font themes and the legacy static assets."""
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.mod15_user.page import login_html


FONTS = Path(__file__).resolve().parents[1] / 'app/web/fonts'


def test_font_assets_and_license_are_public_and_revalidated():
    with TestClient(create_app(), client=('127.0.0.1', 50123)) as client:
        for file in FONTS.iterdir():
            if file.suffix not in {'.woff2', '.pdf', '.txt'}:
                continue
            response = client.get('/static/fonts/' + file.name)
            assert response.status_code == 200
            assert response.content == file.read_bytes()
            if file.suffix == '.woff2':
                assert response.headers['content-type'] == 'font/woff2'
            assert client.get('/static/fonts/' + file.name, headers={
                'If-None-Match': response.headers['etag'],
            }).status_code == 304
        assert client.get('/static/fonts/unknown.woff2').status_code == 404
        assert client.get('/static/fonts/%2e%2e%2fmain.py').status_code == 404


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
