"""通用导入不可用；付款、集采与过程资料现行路由继续存在。"""

import pytest
pytestmark = pytest.mark.db
from fastapi.testclient import TestClient


def test_retired_imports_have_no_catalog_or_http_write_entry(rollback_db):
    from app.core.db import get_session_factory
    from app.mod15_user.models import UserAccount
    with get_session_factory()() as session:
        session.add(UserAccount(account="retirement-guard", name="退役守卫", role="admin", password=""))
        session.commit()
    from app.main import create_app
    app = create_app()
    paths = set(app.openapi()['paths'])
    assert not any(path.startswith('/api/imp/') for path in paths)
    assert {'/api/m06/matrix', '/api/m06/export', '/api/m06/mech-screen', '/api/m06/mech-cell',
            '/api/m06/workbench/page', '/api/m06/workbench/export', '/api/m06/workbench/{name}'} <= paths
    assert paths.isdisjoint({
        '/api/m02/fetch/plan', '/api/m02/fetch/preview', '/api/m02/fetch/run',
        '/api/m03/notices/fetch', '/api/m03/batch', '/api/m06/mech',
        '/api/m06/workbench', '/api/m06/workbench/preview',
    })
    from app.core import session as SESS
    with TestClient(app) as client:
        client.cookies.set(SESS.COOKIE_NAME, SESS.make('retirement-guard'))
        assert client.get('/api/imp/domains').status_code == 404
        for domain in ('m04_plan', 'm05_flow', 'm11_jc', 'm06_proc', 'm06_mech_report'):
            for endpoint in ('schema', 'options', 'batches'):
                assert client.get(f'/api/imp/{domain}/{endpoint}').status_code == 404
            for endpoint in ('parse', 'preview', 'commit', 'rollback'):
                assert client.post(f'/api/imp/{domain}/{endpoint}', json={}).status_code == 404
    assert '/api/m05/flows' in paths
    assert any(path.startswith('/api/m11/') for path in paths)
