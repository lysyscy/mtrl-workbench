"""版式**模板驱动渲染**的工程自检（离线 · 不连库 · **不绑定 `ACC-*` 判据点**）。

数据来源 = **2026-09-15 真机取样**的版式模板（`tests/fixtures/i8_print_design_sample.json`），
所以这些断言钉的是**真实模板形态**，不是手写想象。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.errors import MustReportError
from app.mod03_notice.print.template import (
    extract_design_data,
    is_image_cell,
    node_of,
    parse_design,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "i8_print_design_sample.json"


def _sample_data() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 解析


def test_真实样本能解析出模板且几何参数齐全():
    tpl = parse_design(_sample_data())
    assert tpl.print_name == "其他支出"
    assert tpl.sheet_name == "报表1"
    assert (tpl.cols, tpl.rows) == (8, 20)
    assert len(tpl.cells) == 79
    assert tpl.widths and tpl.heights               # 列宽 / 行高都取自模板，不写死
    assert tpl.margin and "top" in tpl.margin       # 页边距来自 printSetting
    assert tpl.data_set_infos                        # dataSetInfos 可解析


def test_真实样本里存在明细数据集之外的主表字段格():
    tpl = parse_design(_sample_data())
    fields = tpl.field_cells()
    assert fields, "模板里应至少有一个字段格"
    ids = {str((c.get("cellData") or {}).get("fieldId")) for c in fields}
    assert "项目名称" in ids and "收款单位" in ids    # 与素材包 build_values 的字段名对得上


def test_取不到模板必须显式报错():
    with pytest.raises(MustReportError):
        parse_design({"printSchema": "[]", "printSetting": "[]"})
    with pytest.raises(MustReportError):
        parse_design({"printSchema": json.dumps([{"cells": []}]), "printSetting": "[]"})
    with pytest.raises(MustReportError):
        parse_design("不是对象")


def test_空壳的headerFooter与paging放行而带内容的才拦():
    # 真机样本里这两项**恒为空壳**（content=null / bodies=[]）⇒ 必须能正常解析
    assert parse_design(_sample_data()).print_name == "其他支出"

    data = _sample_data()
    setting = json.loads(data["printSetting"])
    setting[0]["printConfig"]["headerFooter"] = {"header": {"content": "页眉真的有字"}}
    data["printSetting"] = json.dumps(setting, ensure_ascii=False)
    with pytest.raises(MustReportError):
        parse_design(data)


def test_外层Data与裸Data两种形态都能取出():
    data = _sample_data()
    assert extract_design_data({"Status": "success", "Data": data}) is data
    assert extract_design_data(data) is data
    with pytest.raises(MustReportError):
        extract_design_data({"Status": "success"})


# ---------------------------------------------------------------- 签名格解析


def test_图片格两种筛选写法都认_无筛选就不渲染():
    """模板侧取节点名有**两种写法**（2026-09-16 补第 2 种，漏认会静默漏印签名）。"""
    with_filter = {"cellType": "field", "cellData": {
        "otherShowType": "image", "dataFilter": [{"fieldId": "办理节点", "value": "核算部部长"}]}}
    assert is_image_cell(with_filter) is True
    assert node_of(with_filter) == "核算部部长"
    # ② 直接筛流程字段 `task_des`（其他支出模板 row15col3 那格就是这个写法）
    task_des_form = {"cellType": "field", "cellData": {
        "otherShowType": "image",
        "dataFilter": [{"fieldId": "task_des", "dataSetId": "workflow_history", "value": "核算部部长"}]}}
    assert node_of(task_des_form) == "核算部部长"
    no_filter = {"cellType": "field", "cellData": {"otherShowType": "image", "dataFilter": []}}
    assert is_image_cell(no_filter) is True
    assert node_of(no_filter) == ""            # 无筛选 ⇒ 拿不到节点 ⇒ 不渲染（与真实打印件一致）
