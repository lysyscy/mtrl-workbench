"""报表复用只允许同一 PostgreSQL 可见性及入参。"""

import pytest
pytestmark = pytest.mark.db
import json
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.report_response import report_response
from app.mod01_projects.models import Project


def test_gzip_quality_controls_response_and_cache_variant():
    body = "a" * 2048
    app = FastAPI()
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.get("/quality")
    def report(request: Request):
        with Session(get_engine()) as s:
            return report_response(request, s, lambda: body)

    with TestClient(app) as client:
        for encodings, expected in [("gzip", "gzip"), ("gzip;q=0, identity;q=1", "identity"),
                                    ("gzip;q=0, *;q=1", "identity"), ("GZip; q=0.5", "gzip")]:
            response = client.get("/quality", headers={"Accept-Encoding": encodings})
            assert response.headers.get("content-encoding", "identity") == expected
            assert response.json() == body


def test_commits_rollbacks_and_writes_during_render():
    engine = get_engine()
    request = Request({"type": "http", "headers": [], "path": "/report", "query_string": b""})
    key = "__report_snapshot_" + uuid4().hex
    with Session(engine) as writer:
        project = Project(name_full=key, warehouse_name=key, disp="初始值")
        writer.add(project)
        writer.commit()
        pid = project.id
    field = select(Project.disp).where(Project.id == pid)

    def write(session, value):
        session.execute(update(Project).where(Project.id == pid).values(disp=value))

    def read(s, after_read=None):
        def render():
            value = s.scalar(field)
            if after_read:
                after_read()
            return {"value": value}
        return json.loads(report_response(request, s, render, scope=pid).body)["value"]

    try:
        with Session(engine) as s, Session(engine) as writer:
            assert read(s) == "初始值"
            assert read(s) == "初始值"
            write(writer, "已提交")
            assert read(s) == "初始值"
            writer.commit()
            assert read(s) == "已提交"
            write(s, "本事务")
            assert read(s) == "本事务"
            s.rollback()
            assert read(s) == "已提交"
            write(writer, "读取前")
            writer.commit()

            def change_during_render():
                write(writer, "读取后")
                writer.commit()

            assert read(s, change_during_render) == "读取前"
            assert read(s) == "读取后"
    finally:
        with engine.begin() as conn:
            conn.execute(delete(Project).where(Project.id == pid))
