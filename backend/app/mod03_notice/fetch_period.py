"""Period accepted by the payment notice fetch job."""

from dataclasses import dataclass
from typing import Literal

from app.core.errors import MustReportError
from app.core.period import MODE_MONTH, MODE_SPAN, MODE_YEAR, parse_period
from app.mod02_i8.notice_source import month_range


@dataclass(frozen=True)
class NoticeFetchPeriod:
    value: str
    mode: Literal["month", "span", "year", "all"]
    start_date: str | None
    end_date: str | None


def parse_notice_fetch_period(value: str) -> NoticeFetchPeriod:
    if value == "全部":
        return NoticeFetchPeriod(value, "all", None, None)
    if value and value.isascii() and value == value.strip():
        mode, _ = parse_period(value)
        if mode == MODE_YEAR and int(value) > 0:
            return NoticeFetchPeriod(value, "year", f"{value}-01-01", f"{value}-12-31")
        if mode in (MODE_MONTH, MODE_SPAN):
            first, _, last = value.partition("~")
            last = last or first
            if (first[:4] == last[:4] and int(first[:4]) > 0 and first <= last
                    and all(1 <= int(month[5:]) <= 12 for month in (first, last))):
                start, end = month_range(first)[0], month_range(last)[1]
                return NoticeFetchPeriod(value, "span" if mode == MODE_SPAN else "month", start, end)
    raise MustReportError(f"付款通知书抓取范围无效：「{value}」。请选择单月、同年跨月、整年或全部。")
