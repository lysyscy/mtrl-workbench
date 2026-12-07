"""Typed change details recorded with a saved notice fetch."""

from typing import Literal

from pydantic import BaseModel, Field

ChangeGroup = Literal["created", "updated", "excluded"]


class FieldChange(BaseModel):
    kind: Literal["text", "amount"]
    field: str
    label: str
    before: str | None
    after: str | None


class MergeAlert(BaseModel):
    code: Literal["stat_above_approved"] = "stat_above_approved"
    field: str
    label: str
    retained_amount: str
    approved_amount: str
    message: str


class NoticeChangeItem(BaseModel):
    notice_id: int
    bill_no: str
    doc_date: str
    bill_name: str
    project_name: str
    payee: str


class CreatedNoticeItem(NoticeChangeItem):
    amount_approved: str
    approve_status: str
    excluded: bool


class UpdatedNoticeItem(NoticeChangeItem):
    changes: list[FieldChange]
    alerts: list[MergeAlert]


class ExcludedNoticeItem(NoticeChangeItem):
    amount_approved: str
    rule_kind: str
    rule_label: str
    matched_values: tuple[str, ...]


class NoticeFetchChanges(BaseModel):
    created: list[CreatedNoticeItem] = Field(default_factory=list)
    updated: list[UpdatedNoticeItem] = Field(default_factory=list)
    excluded: list[ExcludedNoticeItem] = Field(default_factory=list)


class NoticeFetchChangePage(BaseModel):
    job_id: int
    group: ChangeGroup
    total: int
    offset: int
    limit: int
    has_more: bool
    items: list[CreatedNoticeItem | UpdatedNoticeItem | ExcludedNoticeItem]
