"""Phase 3.1 OpenAPI 渐进契约与大列表 TypeAdapter 序列化离线单测。"""

from __future__ import annotations

import json
import sys
import warnings
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.schema_types import MONEY_PATTERN, ApiResponseBase, MoneyStr, make_response_encoder
from app.main import app
from app.mod03_notice.schemas import NoticeAmountActionResponse, NoticeListResponse
from app.mod06_proc.schemas import MechScreenResponse
from app.mod11_jc.schemas import JcContractRowOut, JcListResponse
from app.mod13_oilcard.schemas import OilReconciliationResponse


class _SampleMoneyModel(ApiResponseBase):
    required_amt: MoneyStr
    optional_amt: MoneyStr | None = None


def test_money_str_accepts_two_decimal_strings_and_rejects_numbers_or_bad_formats() -> None:
    for valid in ("0.00", "12345.67", "-0.01", "-999999.99"):
        parsed = _SampleMoneyModel.model_validate({"required_amt": valid})
        assert parsed.required_amt == valid
        assert parsed.optional_amt is None

    for invalid in (123.45, 0, -10, "12.3", "12.345", "", "12,345.67", "abc"):
        with pytest.raises(ValidationError):
            _SampleMoneyModel.model_validate({"required_amt": invalid})


def test_nullable_money_preserves_none_without_zero_fill_and_rejects_numeric() -> None:
    parsed = _SampleMoneyModel.model_validate({"required_amt": "10.00", "optional_amt": None})
    assert parsed.optional_amt is None

    row = JcContractRowOut.model_validate({"id": 7, "contract_amt": None, "debt": "120.50"})
    assert row.contract_amt is None
    assert row.settle is None
    assert row.debt == "120.50"

    with pytest.raises(ValidationError):
        JcContractRowOut.model_validate({"id": 8, "contract_amt": 120.5})


def test_money_str_json_schema_locks_decimal_money_format() -> None:
    schema = _SampleMoneyModel.model_json_schema()
    req_prop = schema["properties"]["required_amt"]
    assert req_prop["type"] == "string"
    assert req_prop["format"] == "decimal-money"
    assert req_prop["pattern"] == MONEY_PATTERN
    assert schema["additionalProperties"] is True

    opt_any_of = schema["properties"]["optional_amt"]["anyOf"]
    assert {"type": "null"} in opt_any_of
    assert any(
        item.get("type") == "string"
        and item.get("format") == "decimal-money"
        and item.get("pattern") == MONEY_PATTERN
        for item in opt_any_of
    )


def test_api_response_base_and_type_adapter_encoder_preserve_undeclared_keys() -> None:
    encode = make_response_encoder(NoticeListResponse)
    payload = {
        "filters": {
            "period": "2026-12",
            "project_ids": [],
            "category": "",
            "approve_status": "",
            "pay_status": "",
        },
        "counters": {
            "shown": 1,
            "effective": 1,
            "excluded": 0,
            "revoked": 0,
            "excluded_by": {},
            "text": "共 1 条",
        },
        "payment_methods": ["网银"],
        "items": [
            {
                "notice_id": 1,
                "doc_date": "2026-12-12",
                "bill_no": "FKTZS2026120001",
                "project_display": "测试项目",
                "project_name": "测试项目全称",
                "ownership_id": None,
                "category": "material",
                "category_label": "辅材",
                "bill_name": "材料付款",
                "biz_type": "材料付款",
                "payee": "供应商A",
                "jc_supplier": "",
                "input_by": "张三",
                "amount_approved_text": "100.00",
                "pay_amount_text": "100.00",
                "amount_paid_text": "0.00",
                "stat_settle_text": "100.00",
                "stat_paid_text": "0.00",
                "approve_status": "已审批",
                "pay_status": "未付清",
                "pay_block_reason": "",
                "is_excluded": False,
                "exclude_source": "",
                "exclude_rule_hint": "",
                "jc_contract_warning": "",
                "is_revoked": False,
                "is_manual": False,
                "edited_fields": [],
                "amount_approved": "100.00",
                "amount_paid": "0.00",
                "pay_amount": "100.00",
                "stat_settle": "100.00",
                "stat_paid": "0.00",
                "planned_pay_method": "网银",
                "has_effective_flow": False,
                "has_any_flow": False,
                "has_link": False,
                "is_overpaid": False,
                "extra_row_key": "keep-me",
            }
        ],
        "extra_top_key": {"nested": True},
    }

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        raw = encode(payload)

    assert caught == []
    decoded = json.loads(raw)
    assert decoded["extra_top_key"] == {"nested": True}
    assert decoded["items"][0]["extra_row_key"] == "keep-me"
    assert decoded["items"][0]["ownership_id"] is None


def test_openapi_spec_exposes_all_whitelisted_module_contracts(tmp_path: Path) -> None:
    spec = app.openapi()
    expected_refs = {
        ("get", "/api/m03/notice-list"): "#/components/schemas/NoticeListResponse",
        ("get", "/api/m03/payment-preview"): "#/components/schemas/NoticePaymentPreviewResponse",
        ("post", "/api/m03/actions/category"): "#/components/schemas/NoticeCategoryActionResponse",
        ("post", "/api/m03/actions/amount"): "#/components/schemas/NoticeAmountActionResponse",
        ("post", "/api/m03/actions/stat"): "#/components/schemas/NoticeAmountActionResponse",
        ("post", "/api/m03/actions/batch-pay"): "#/components/schemas/NoticeBatchPayResponse",
        ("get", "/api/m11/list"): "#/components/schemas/JcListResponse",
        ("get", "/api/m11/detail"): "#/components/schemas/JcDetailResponse",
        ("get", "/api/m06/mech-screen"): "#/components/schemas/MechScreenResponse",
        ("post", "/api/m06/material"): "#/components/schemas/ProcMaterialSaveResponse",
        ("post", "/api/m06/mech-cell"): "#/components/schemas/ProcMechCellSaveResponse",
        ("get", "/api/m13/ledger"): "#/components/schemas/OilLedgerResponse",
        ("get", "/api/m13/ledger/openings"): "#/components/schemas/OilOpeningsResponse",
        ("get", "/api/m13/reconciliation"): "#/components/schemas/OilReconciliationResponse",
    }

    for (method, path), expected_ref in expected_refs.items():
        actual_ref = (
            spec["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        )
        assert actual_ref == expected_ref

    for schema_cls in (
        NoticeListResponse,
        NoticeAmountActionResponse,
        JcListResponse,
        MechScreenResponse,
        OilReconciliationResponse,
    ):
        comp = spec["components"]["schemas"][schema_cls.__name__]
        assert comp["additionalProperties"] is True

    repo_root = Path(__file__).resolve().parents[2]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from tools.dev.export_openapi import export_openapi

    out1 = export_openapi(tmp_path / "openapi1.json")
    out2 = export_openapi(tmp_path / "openapi2.json")
    assert out1.read_bytes() == out2.read_bytes()

    committed_snapshot = repo_root / "apps" / "frontend" / "openapi.json"
    assert out1.read_bytes() == committed_snapshot.read_bytes(), (
        "apps/frontend/openapi.json 与实时 FastAPI OpenAPI 导出漂移，请重跑 "
        "tools/dev/export_openapi.py 与 pnpm --dir apps/frontend openapi:types"
    )


def test_mech_screen_effective_values_enforces_nullable_money_str() -> None:
    parsed = MechScreenResponse.model_validate(
        {
            "mech": {"W1": {"2026-12": [None, 12.5]}},
            "count": 1,
            "columns": ["mech_0", "mech_1"],
            "sections": {},
            "sources": {},
            "effective_signatures": {},
            "detail_signatures": {},
            "effective_values": {"W1": {"2026-12": {"mech_0": None, "mech_1": "12.50"}}},
            "mech_0_source": {},
            "manual_months": {},
        }
    )
    assert parsed.effective_values["W1"]["2026-12"]["mech_0"] is None
    assert parsed.effective_values["W1"]["2026-12"]["mech_1"] == "12.50"

    with pytest.raises(ValidationError):
        MechScreenResponse.model_validate(
            {
                "mech": {},
                "count": 0,
                "columns": [],
                "sections": {},
                "sources": {},
                "effective_signatures": {},
                "detail_signatures": {},
                "effective_values": {"W1": {"2026-12": {"mech_1": 12.5}}},
                "mech_0_source": {},
                "manual_months": {},
            }
        )


def test_dict_endpoints_preserve_decimal_precision_in_extra_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.mod03_notice import notice_api_router as m03_api
    from app.mod11_jc import api as jc_api

    dict_routes = {
        ("POST", "/api/m03/actions/category"),
        ("POST", "/api/m03/actions/amount"),
        ("POST", "/api/m03/actions/stat"),
        ("POST", "/api/m03/actions/batch-pay"),
        ("GET", "/api/m03/payment-preview"),
        ("POST", "/api/m06/material"),
        ("POST", "/api/m06/mech-cell"),
        ("GET", "/api/m11/list"),
        ("GET", "/api/m11/detail"),
        ("GET", "/api/m13/ledger"),
        ("GET", "/api/m13/ledger/openings"),
    }
    def _walk_routes(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                yield route
            nested = getattr(route, "routes", None)
            if nested:
                yield from _walk_routes(nested)
            orig = getattr(route, "original_router", None)
            if orig is not None:
                yield from _walk_routes(orig.routes)

    found: set[tuple[str, str]] = set()
    for route in _walk_routes(app.routes):
        for method in route.methods:
            key = (method, route.path)
            if key in dict_routes:
                found.add(key)
                assert route.response_model is dict, f"{key} 必须声明 response_model=dict 以保留 Decimal 精度"
    assert found == dict_routes

    big_dec = Decimal("9999999999999999.99")

    monkeypatch.setattr(jc_api, "session_scope", lambda: nullcontext(object()))
    monkeypatch.setattr(
        jc_api.SV,
        "build_list",
        lambda *_a, **_kw: {
            "rows": [],
            "count": 0,
            "totals": {},
            "columns": [{"key": "extra", "extra_dec": big_dec}],
            "sum_keys": [],
            "projects": [],
        },
    )
    monkeypatch.setattr(jc_api.FS, "default_since", lambda _s: "2026-01-01")

    monkeypatch.setattr(m03_api, "build_page_data", lambda *_a, **_kw: {"rows": [{"extra": big_dec}]})
    monkeypatch.setattr(m03_api, "_api_item", lambda rec: {"extra_dec": rec["extra"]})
    app.dependency_overrides[m03_api.get_session] = lambda: object()
    try:
        client = TestClient(app)
        jc_resp = client.get("/api/m11/list")
        assert jc_resp.status_code == 200
        assert '"extra_dec":"9999999999999999.99"' in jc_resp.text
        assert "1e+16" not in jc_resp.text

        preview_resp = client.get("/api/m03/payment-preview")
        assert preview_resp.status_code == 200
        assert '"extra_dec":"9999999999999999.99"' in preview_resp.text
        assert "1e+16" not in preview_resp.text
    finally:
        app.dependency_overrides.pop(m03_api.get_session, None)

    encode = make_response_encoder(NoticeListResponse)
    raw = encode({"extra_dec": big_dec}).decode("utf-8")
    assert '"extra_dec":"9999999999999999.99"' in raw
    assert "1e+16" not in raw
