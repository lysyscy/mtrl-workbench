"""Exercise the notice period and pagination contracts without connecting to i8."""

import json
from types import SimpleNamespace

import pytest

from app.core.errors import ExternalServiceError, MustReportError
from app.mod02_i8 import notice_source as source
from app.mod03_notice.fetch_period import parse_notice_fetch_period


@pytest.mark.parametrize(("value", "expected"), [
    ("2028-02", ("month", "2028-02-01", "2028-02-29")),
    ("2026-01~2026-12", ("span", "2026-01-01", "2026-12-31")),
    ("2026-03~2026-03", ("span", "2026-03-01", "2026-03-31")),
    ("2026", ("year", "2026-01-01", "2026-12-31")),
    ("全部", ("all", None, None)),
])
def test_period_preserves_scope_and_closed_bounds(value, expected):
    period = parse_notice_fetch_period(value)
    assert period.value == value
    assert (period.mode, period.start_date, period.end_date) == expected


@pytest.mark.parametrize("value", ["", "2026-00", "2026-13", "2025-12~2026-01", "2026-06~2026-03", "0000", "2026-1"])
def test_invalid_notice_scope(value):
    with pytest.raises(MustReportError):
        parse_notice_fetch_period(value)


class FakeSource:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def post_json(self, path, *, data, **kwargs):
        self.requests.append((data, kwargs))
        return next(self.responses)


@pytest.fixture(autouse=True)
def small_pages(monkeypatch):
    monkeypatch.setattr(source, "LIST_LIMIT", 2)
    monkeypatch.setattr(source.time, "sleep", lambda _: None)
    monkeypatch.setattr(source, "get_settings", lambda: SimpleNamespace(i8_base_url="https://i8.invalid"))


def page(*ids, **meta):
    return {"Record": [{"PhId": ph_id, "BillName": "例"} for ph_id in ids], **meta}


def test_all_history_empty_confirmation_and_pagination():
    client = FakeSource(page(totalRows="0"), page("A", "B", totalRows="3"), page("C", Total="3"))
    rows = source.NoticeFetcher(client).fetch_period(None, None)
    assert [row["ph_id"] for row in rows] == ["A", "B", "C"]
    assert [(form["page"], form["start"], form["limit"]) for form, _ in client.requests] == [
        ("0", "0", "2"), ("0", "0", "2"), ("1", "2", "2"),
    ]
    for form, options in client.requests:
        assert json.loads(form["queryfilter"]) == {"queryFilter": "{}"}
        assert form["phidOrgList"] == source.LIST_FORM["phidOrgList"]
        assert options["timeout"] == 200.0


def test_unknown_total_reads_until_short_page_and_keeps_date_filter():
    client = FakeSource(page("A", "B", totalRows="unknown"), page("C", total=None))
    rows = source.NoticeFetcher(client).fetch_period("2026-01-01", "2026-02-28")
    assert [row["ph_id"] for row in rows] == ["A", "B", "C"]
    for form, options in client.requests:
        assert json.loads(json.loads(form["queryfilter"])["queryFilter"]) == {
            "BillDt*date*ge*1": "2026-01-01", "BillDt*date*le*1": "2026-02-28",
        }
        assert options["timeout"] == 200.0


def test_validate_session_period_uses_single_day_probe():
    client = FakeSource(page())
    source.NoticeFetcher(client).validate_session_period(None, None)
    form, options = client.requests[0]
    inner = json.loads(json.loads(form["queryfilter"])["queryFilter"])
    assert form["limit"] == "1"
    assert inner["BillDt*date*ge*1"] == inner["BillDt*date*le*1"]
    assert "timeout" not in options


@pytest.mark.parametrize("responses", [
    [page("A", "B", totalRows="3"), page(totalRows="3")],
    [page("A", "B", totalRows="3"), page("C", totalRows="4")],
    [page("A", "B", totalRows=3), page("A", totalRows=3)],
    [page("A", "B", totalRows=3), page("", totalRows=3)],
    [page("A", "B", totalRows="1")],
    [page("A", "B"), page("C", "D")],
    [page("A", "B", totalRows=5), page("C", "D", totalRows=5)],
    [page(Success=False)],
])
def test_incomplete_source_fails_instead_of_returning_partial_rows(monkeypatch, responses):
    monkeypatch.setattr(source, "MAX_PAGES", 2)
    with pytest.raises(ExternalServiceError):
        source.NoticeFetcher(FakeSource(*responses)).fetch_period(None, None)
