"""Test executions, per-test results and regression reports."""

import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.common.db import Base, TimestampMixin


class RunSource(str, enum.Enum):
    sandbox = "sandbox"  # executed by CodeForge in an isolated container
    upload = "upload"  # JUnit XML produced elsewhere (e.g. CI) and uploaded


class RunStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    completed = "completed"  # tests executed (some may have failed)
    error = "error"  # infrastructure/setup failure: no reliable results


class CaseStatus(str, enum.Enum):
    passed = "passed"
    failed = "failed"
    error = "error"
    skipped = "skipped"


class TestRun(TimestampMixin, Base):
    __tablename__ = "test_runs"
    __test__ = False  # not a pytest class

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    triggered_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[RunSource] = mapped_column(Enum(RunSource, native_enum=False, length=20))
    status: Mapped[RunStatus] = mapped_column(Enum(RunStatus, native_enum=False, length=20), default=RunStatus.queued)
    ref: Mapped[str] = mapped_column(String(200))
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    pull_request_id: Mapped[int | None] = mapped_column(ForeignKey("pull_requests.id", ondelete="SET NULL"), nullable=True, index=True)
    framework: Mapped[str | None] = mapped_column(String(40), nullable=True)
    command: Mapped[str | None] = mapped_column(String(500), nullable=True)
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    coverage_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    log: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    environment: Mapped[dict] = mapped_column(JSON, default=dict)  # image, limits, versions: reproducibility
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    cases: Mapped[list["TestCaseResult"]] = relationship(back_populates="run", cascade="all, delete-orphan", order_by="TestCaseResult.id")


class TestCaseResult(Base):
    __tablename__ = "test_case_results"
    __test__ = False

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("test_runs.id", ondelete="CASCADE"), index=True)
    test_id: Mapped[str] = mapped_column(String(1000), index=True)  # classname::name, stable across runs
    name: Mapped[str] = mapped_column(String(500))
    classname: Mapped[str | None] = mapped_column(String(500), nullable=True)
    file: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[CaseStatus] = mapped_column(Enum(CaseStatus, native_enum=False, length=20))
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)  # traceback / stdout

    run: Mapped[TestRun] = relationship(back_populates="cases")


class RegressionReport(TimestampMixin, Base):
    __tablename__ = "regression_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    base_run_id: Mapped[int] = mapped_column(ForeignKey("test_runs.id", ondelete="CASCADE"))
    head_run_id: Mapped[int] = mapped_column(ForeignKey("test_runs.id", ondelete="CASCADE"))
    pull_request_id: Mapped[int | None] = mapped_column(ForeignKey("pull_requests.id", ondelete="SET NULL"), nullable=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Lists of test ids, plus the PR files possibly related to each new failure.
    newly_failing: Mapped[list] = mapped_column(JSON, default=list)
    still_failing: Mapped[list] = mapped_column(JSON, default=list)
    fixed: Mapped[list] = mapped_column(JSON, default=list)
    added_tests: Mapped[list] = mapped_column(JSON, default=list)
    removed_tests: Mapped[list] = mapped_column(JSON, default=list)
    related_changes: Mapped[dict] = mapped_column(JSON, default=dict)
    verdict: Mapped[str] = mapped_column(String(40))  # regressions_found | no_regressions_detected | inconclusive
    notes: Mapped[list] = mapped_column(JSON, default=list)
