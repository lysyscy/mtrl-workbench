"""`ACC-I8-FETCH-001`（抓取：入参换算 / 命中回显 / 手动触发 / 降级 / 执行记录）8 个判据点的验收断言。"""

from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.core.period import MODE_MONTH, period_capabilities
from app.mod02_i8.fetch_task import (
    EXTERNAL_SOURCES,
    build_fetch_params,
    degrade_to_excel,
    fetch_record_payload,
)
from app.mod02_i8.models import RunRecord

_PROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_入参核算年月换算为单据日期起止():
    params = build_fetch_params("2026-08")
    assert params == {"year_month": "2026-08", "start_date": "2026-08-01", "end_date": "2026-08-31"}


def test_抓取一律按月不提供自选模式():
    assert period_capabilities("fetch") == (MODE_MONTH,)
    # 不接受「全部 / 跨月 / 年」—— 传空值即拒绝
    from app.core.errors import MustReportError
    import pytest

    with pytest.raises(MustReportError):
        build_fetch_params("")
    with pytest.raises(MustReportError):
        build_fetch_params("2026-01~2026-06")


def test_抓取没有后台调度器():
    assert "apscheduler" not in _PROJECT.read_text(encoding="utf-8").lower()


def test_接口不可用须降级为手动Excel并显式说明():
    result = degrade_to_excel(RuntimeError("i8 502 Bad Gateway"))
    assert result["degraded"] is True
    assert result["excel_import_available"] is True
    assert "降级" in result["message"] and "Excel" in result["message"]   # **显式说明**处于降级路径


def test_每次抓取留一条执行记录():
    payload = fetch_record_payload(object_desc="付款通知书 2026-08", success=12, fail=1, error_message="1 条失败")
    assert payload["run_type"] == "fetch"
    assert payload["target"] == "付款通知书 2026-08"
    assert payload["status"] == "partial"
    assert payload["error_message"] == "1 条失败"
    # 执行记录表含「时间」列（§3.1.3：时间 · 对象 · 结果 · 失败原因）
    cols = set(RunRecord.__table__.columns.keys())
    assert {"started_at", "target", "status", "error_message"} <= cols
    # 全成功 / 全失败
    assert fetch_record_payload(object_desc="x", success=3, fail=0)["status"] == "success"
    assert fetch_record_payload(object_desc="x", success=0, fail=3)["status"] == "failed"


def test_不接竞价平台i8是唯一外部数据源():
    assert EXTERNAL_SOURCES == ("i8",)
    # 配置里**不得**出现竞价平台相关字段（防回归）
    field_names = " ".join(Settings.model_fields.keys()).lower()
    assert "bid" not in field_names and "bidding" not in field_names and "竞价" not in field_names
