"""Debugging investigations.

An investigation keeps three things strictly apart:
- observed failures (facts copied from test results),
- suspected causes (ranked hypotheses with the evidence that produced them),
- a confirmed cause (only set by a human, and only with written evidence).
"""

import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.common.db import Base, TimestampMixin


class InvestigationStatus(str, enum.Enum):
    open = "open"
    root_cause_confirmed = "root_cause_confirmed"
    closed = "closed"


class Investigation(TimestampMixin, Base):
    __tablename__ = "investigations"

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    test_run_id: Mapped[int | None] = mapped_column(ForeignKey("test_runs.id", ondelete="SET NULL"), nullable=True)
    regression_report_id: Mapped[int | None] = mapped_column(ForeignKey("regression_reports.id", ondelete="SET NULL"), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(300))
    status: Mapped[InvestigationStatus] = mapped_column(
        Enum(InvestigationStatus, native_enum=False, length=30), default=InvestigationStatus.open
    )
    failure_groups: Mapped[list] = mapped_column(JSON, default=list)  # observed
    suspected_causes: Mapped[list] = mapped_column(JSON, default=list)  # hypotheses + evidence
    debugging_steps: Mapped[list] = mapped_column(JSON, default=list)
    confirmed_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmation_evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[list] = mapped_column(JSON, default=list)  # [{author_id, at, text}]
