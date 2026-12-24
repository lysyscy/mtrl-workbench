"""机械费工作稿、来源事实及确认预览；有效金额仍只有 ProcMechManual。"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSON_DOC


class MechanicalWorkbenchRecord(Base):
    __tablename__ = "mechanical_workbench_record"

    key: Mapped[str] = mapped_column(String(512), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload: Mapped[dict] = mapped_column(JSON_DOC, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class MechanicalWorkbenchPreview(Base):
    __tablename__ = "mechanical_workbench_preview"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON_DOC, nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON_DOC, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class MechanicalNoticeMatch(Base):
    __tablename__ = "mechanical_notice_match"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"), index=True)
    selection: Mapped[list[str] | dict] = mapped_column("report_keys", JSON_DOC)
    notice_ids: Mapped[list[int]] = mapped_column(JSON_DOC)
    note: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def report_keys(self) -> list[str]:
        return self.selection if isinstance(self.selection, list) else list(self.selection['reports'])



class MechanicalMonthOffset(Base):
    __tablename__ = "mechanical_month_offset"
    __table_args__ = (
        CheckConstraint("relation IN ('report', 'internal')", name="ck_mechanical_month_offset_relation"),
        CheckConstraint("negative_ym <> positive_ym", name="ck_mechanical_month_offset_months"),
        CheckConstraint("amount > 0", name="ck_mechanical_month_offset_amount"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"), index=True)
    relation: Mapped[str] = mapped_column(String(8))
    negative_ym: Mapped[str] = mapped_column(String(7))
    positive_ym: Mapped[str] = mapped_column(String(7))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
