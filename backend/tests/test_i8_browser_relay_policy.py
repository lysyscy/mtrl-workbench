"""Non-DB behavioral pin for mod02_i8 browser relay reply handling and equipment_sync policy."""

from __future__ import annotations

import base64
import json
import threading
from urllib.parse import urlencode

import httpx
import pytest

from app.core import session as session_module
from app.mod02_i8 import browser_broker, equipment_relay
from app.mod02_i8.browser_broker import BrowserBroker
from app.mod02_i8.browser_relay import BrowserRelayTransport
from app.mod02_i8.browser_session import (
    StrictRedirectStopped,
    StrictSessionEnded,
    StrictSessionUnavailable,
    StrictTargetMismatch,
)
from app.mod02_i8.router import browser_complete
from app.mod02_i8.schemas import BrowserCompleteRequest

BASE = "https://i8.example.test"
OWNER = "relay-policy-tester"
DEVICE = "dev-policy-01"


@pytest.fixture
def broker(monkeypatch):
    fresh = BrowserBroker()
    monkeypatch.setattr(browser_broker, "_BROKER", fresh)
    monkeypatch.setattr(session_module, "current_name", lambda: OWNER)
    return fresh


def _valid_start_flow_body() -> bytes:
    return json.dumps([
        {"id": "3700000000000999", "isContinue": "0", "impSchemeId": equipment_relay.SCHEME},
    ]).encode("utf-8")


def _valid_workflow_headers() -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "env": "java",
        "gatewayauthparams": f"ldzcdb|{equipment_relay.ORG}|3700000000001823|ldzcdb|",
    }


def _valid_save_body() -> bytes:
    payload = {
        "p_form_sbzx_m": {
            "form": {
                "key": "phid",
                "newRow": {
                    "u_device_code": "DEV-001",
                    "phid_org": equipment_relay.ORG,
                },
            }
        }
    }
    return urlencode({
        "customBusCode": "sbzx",
        "data": json.dumps(payload),
        "billNoStatus": "1",
        "isContinue": json.dumps({"warn": "0", "validateWarn": "0", "checkProjOrgWarn": "0"}),
    }).encode("utf-8")


# --------------------------------------------------------------- reply path & integrity


@pytest.mark.parametrize("payload,content_type", [
    (b"PK\x03\x04" + bytes(range(256)) * 2, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    (b'{"Success":true,"Record":[]}', "application/json"),
])
def test_browser_complete_to_transport_avoids_redundant_b64encode(broker, monkeypatch, payload, content_type):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker)
    wire_b64 = base64.b64encode(payload).decode("ascii")
    encode_calls = 0
    real_b64encode = base64.b64encode

    def spy_b64encode(data, *args, **kwargs):
        nonlocal encode_calls
        encode_calls += 1
        return real_b64encode(data, *args, **kwargs)

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        monkeypatch.setattr(base64, "b64encode", spy_b64encode)
        result = browser_complete(BrowserCompleteRequest(
            device_id=DEVICE,
            ticket=pending.ticket,
            generation=pending.generation,
            status=200,
            headers={"content-type": content_type, "Set-Cookie": "sid=leak", "X-Custom": "ok"},
            body_b64=wire_b64,
            declared_length=len(payload),
        ))
        assert result.accepted is True

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        response = client.post("/reportcenter/reportExport/export", content=b"{}")
    finally:
        client.close()
        thread.join(timeout=3.0)

    assert response.status_code == 200
    assert response.content == payload
    assert response.headers.get("content-type") == content_type
    assert response.headers.get("x-custom") == "ok"
    assert "set-cookie" not in {k.lower() for k in response.headers}
    assert encode_calls == 0


@pytest.mark.parametrize("body,declared_length", [
    (b"short", 100),
    (b"longer-than-declared", 5),
])
def test_reply_declared_length_mismatch_raises_unavailable(broker, body, declared_length):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker)

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        broker.complete(
            OWNER, DEVICE, pending.ticket,
            status=200, headers={"content-type": "application/json"},
            body=body, declared_length=declared_length, generation=pending.generation,
        )

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        with pytest.raises(StrictSessionUnavailable, match="长度对不上"):
            client.get("/SUP/RichHelp/GetCommonUseList")
    finally:
        client.close()
        thread.join(timeout=3.0)


@pytest.mark.parametrize("bad_status", [0, 99, 600])
def test_reply_invalid_status_raises_unavailable(broker, bad_status):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker)

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        broker.complete(
            OWNER, DEVICE, pending.ticket,
            status=bad_status, headers={}, body=b"{}",
            declared_length=2, generation=pending.generation,
        )

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        with pytest.raises(StrictSessionUnavailable, match="状态码不成形"):
            client.get("/SUP/RichHelp/GetCommonUseList")
    finally:
        client.close()
        thread.join(timeout=3.0)


@pytest.mark.parametrize("redirect_status", [301, 302, 303, 307, 308])
def test_reply_redirect_status_raises_redirect_stopped(broker, redirect_status):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker)

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        broker.complete(
            OWNER, DEVICE, pending.ticket,
            status=redirect_status, headers={"location": "https://other.invalid/login"},
            body=b"", declared_length=0, generation=pending.generation,
        )

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        with pytest.raises(StrictRedirectStopped):
            client.get("/SUP/RichHelp/GetCommonUseList")
    finally:
        client.close()
        thread.join(timeout=3.0)


@pytest.mark.parametrize("reason,expected_exc,phrase", [
    ("session-ended", StrictSessionEnded, "会话已失效"),
    ("timeout", StrictSessionEnded, "超时"),
    ("redirect", StrictRedirectStopped, "不透明"),
    ("target", StrictTargetMismatch, "不一致"),
    ("network", StrictSessionUnavailable, "网络"),
    ("unavailable", StrictSessionUnavailable, "暂不可用"),
    ("malformed", StrictSessionUnavailable, "无法核对"),
])
def test_reply_relay_failure_enum_maps_to_strict_exceptions(broker, reason, expected_exc, phrase):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker)

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        result = browser_complete(BrowserCompleteRequest(
            device_id=DEVICE,
            ticket=pending.ticket,
            generation=pending.generation,
            status=599,
            headers={},
            body_b64="",
            declared_length=0,
            relay_failure=reason,
        ))
        assert result.accepted is True

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        with pytest.raises(expected_exc, match=phrase):
            client.get("/SUP/RichHelp/GetCommonUseList")
    finally:
        client.close()
        thread.join(timeout=3.0)


def test_http_boundary_rejects_invalid_base64_without_completing_pending(broker):
    broker.connect(OWNER, DEVICE, BASE)
    pending = broker.enqueue(
        OWNER, DEVICE,
        method="GET", url=BASE + "/SUP/RichHelp/GetCommonUseList",
        headers={}, body=b"",
    )
    assert broker.take_pending(OWNER, DEVICE, timeout=0.0) is pending
    result = browser_complete(BrowserCompleteRequest(
        device_id=DEVICE,
        ticket=pending.ticket,
        generation=pending.generation,
        status=200,
        headers={},
        body_b64="***invalid-base64***",
    ))
    assert result.accepted is False
    assert "无法读取" in result.message
    assert pending.done.is_set() is False


# --------------------------------------------------------------- equipment_sync defense-in-depth


@pytest.mark.parametrize("path", sorted(equipment_relay.EQUIPMENT_PATHS))
def test_readonly_transport_rejects_all_equipment_paths(broker, path):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker, equipment_sync=False)
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        with pytest.raises(StrictTargetMismatch):
            client.post(path, content=b"{}")
    finally:
        client.close()
    assert broker.take_pending(OWNER, DEVICE, timeout=0.0) is None


def test_equipment_sync_transport_still_enforces_readonly_on_non_equipment_writes(broker):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker, equipment_sync=True)
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        with pytest.raises(StrictTargetMismatch):
            client.post("/FC/FM/PaymentBill/save", content=b"x=1")
    finally:
        client.close()
    assert broker.take_pending(OWNER, DEVICE, timeout=0.0) is None


def test_equipment_sync_transport_strips_workflow_headers_on_non_equipment_paths(broker):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker, equipment_sync=True)
    seen_headers: dict[str, str] = {}

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        seen_headers.update(pending.headers)
        broker.complete(
            OWNER, DEVICE, pending.ticket,
            status=200, headers={"content-type": "application/json"},
            body=b'{"data":[],"total":0}', declared_length=21, generation=pending.generation,
        )

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        response = client.post(
            "/sup/customServer/getList",
            content=b"customBusCode=sbzx",
            headers={**_valid_workflow_headers(), "Cookie": "sid=secret"},
        )
    finally:
        client.close()
        thread.join(timeout=3.0)

    assert response.status_code == 200
    lowered = {k.lower() for k in seen_headers}
    assert "env" not in lowered
    assert "gatewayauthparams" not in lowered
    assert "cookie" not in lowered
    assert "content-type" in lowered


def test_equipment_sync_transport_forwards_workflow_headers_on_equipment_paths(broker):
    broker.connect(OWNER, DEVICE, BASE)
    transport = BrowserRelayTransport(owner=OWNER, device=DEVICE, origin=BASE, broker=broker, equipment_sync=True)
    seen_headers: dict[str, str] = {}

    def complete_reply():
        pending = broker.take_pending(OWNER, DEVICE, timeout=3.0)
        assert pending is not None
        seen_headers.update(pending.headers)
        broker.complete(
            OWNER, DEVICE, pending.ticket,
            status=200, headers={"content-type": "application/json"},
            body=b'{"status":"success"}', declared_length=20, generation=pending.generation,
        )

    thread = threading.Thread(target=complete_reply, daemon=True)
    thread.start()
    client = httpx.Client(transport=transport, base_url=BASE)
    try:
        response = client.post(
            f"{equipment_relay.START_FLOW}?customBusCode=ldzcdb",
            content=_valid_start_flow_body(),
            headers={**_valid_workflow_headers(), "Cookie": "sid=secret", "Authorization": "Bearer x"},
        )
    finally:
        client.close()
        thread.join(timeout=3.0)

    assert response.status_code == 200
    lowered = {k.lower() for k in seen_headers}
    assert "env" in lowered
    assert "gatewayauthparams" in lowered
    assert "cookie" not in lowered
    assert "authorization" not in lowered


@pytest.mark.parametrize("case,kwargs", [
    (
        "malformed_url_without_equipment_sync",
        {
            "url": "http://[bad/sup/customServer/save",
            "headers": {"content-type": "application/x-www-form-urlencoded"},
            "body": _valid_save_body(),
            "expected_generation": 1,
            "equipment_sync": False,
        },
    ),
    (
        "missing_equipment_sync_flag",
        {
            "url": BASE + equipment_relay.SAVE,
            "headers": {"content-type": "application/x-www-form-urlencoded"},
            "body": _valid_save_body(),
            "expected_generation": 1,
            "equipment_sync": False,
        },
    ),
    (
        "missing_expected_generation",
        {
            "url": BASE + equipment_relay.SAVE,
            "headers": {"content-type": "application/x-www-form-urlencoded"},
            "body": _valid_save_body(),
            "expected_generation": None,
            "equipment_sync": True,
        },
    ),
    (
        "cross_origin_url",
        {
            "url": "https://evil.example.test" + equipment_relay.SAVE,
            "headers": {"content-type": "application/x-www-form-urlencoded"},
            "body": _valid_save_body(),
            "expected_generation": 1,
            "equipment_sync": True,
        },
    ),
    (
        "invalid_equipment_payload",
        {
            "url": BASE + equipment_relay.SAVE,
            "headers": {"content-type": "application/x-www-form-urlencoded"},
            "body": b"customBusCode=payment",
            "expected_generation": 1,
            "equipment_sync": True,
        },
    ),
])
def test_direct_broker_enqueue_enforces_equipment_gate_independently(broker, case, kwargs):
    connection = broker.connect(OWNER, DEVICE, BASE)
    call_kwargs = dict(kwargs)
    if call_kwargs["expected_generation"] == 1:
        call_kwargs["expected_generation"] = connection.generation
    with pytest.raises(StrictTargetMismatch):
        broker.enqueue(OWNER, DEVICE, method="POST", **call_kwargs)
    assert broker.take_pending(OWNER, DEVICE, timeout=0.0) is None
