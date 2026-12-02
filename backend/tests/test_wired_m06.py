"""过程资料机械读取和保存的现行路由。"""
from fastapi import FastAPI

from app.mod06_proc.router import router


def test_mechanical_process_read_and_write_contract():
    app = FastAPI()
    app.include_router(router)
    paths = app.openapi()['paths']
    assert 'get' in paths['/api/m06/mech-screen']
    assert 'post' in paths['/api/m06/mech-cell']
    assert '/api/m06/mech' not in paths
