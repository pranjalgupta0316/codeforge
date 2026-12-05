"""Pull requests, review sessions, findings, inline comments and decisions."""

import enum
from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.common.db import Base, TimestampMixin, utcnow


class Severity(str, enum.Enum):
    info = "info"
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class FindingCategory(str, enum.Enum):
    correctness = "correctness"
    security = "security"
    performance = "performance"
    maintainability = "maintainability"
    reliability = "reliability"
    compatibility = "compatibility"


class FindingSource(str, enum.Enum):
    static = "static"  # deterministic rule; evidence is the matched code
    semgrep = "semgrep"
    ai = "ai"  # model suggestion; always carries a confidence and is never "verified"


class FindingStatus(str, enum.Enum):
    open = "open"
    accepted = "accepted"
    rejected = "rejected"
    dismissed = "dismissed"


class ReviewVerdict(str, enum.Enum):
    approve = "approve"
    request_changes = "request_changes"
    comment = "comment"


class PullRequest(TimestampMixin, Base):
    __tablename__ = "pull_requests"
    __table_args__ = (UniqueConstraint("repository_id", "number", name="uq_pr_repo_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(400))
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_login: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str] = mapped_column(String(20), default="open")
    base_ref: Mapped[str] = mapped_column(String(200))
    head_ref: Mapped[str] = mapped_column(String(200))
    base_sha: Mapped[str] = mapped_column(String(64))
    head_sha: Mapped[str] = mapped_column(String(64))
    html_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    github_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    files: Mapped[list["PullRequestFile"]] = relationship(
        back_populates="pull_request", cascade="all, delete-orphan", order_by="PullRequestFile.path"
    )
    reviews: Mapped[list["ReviewSession"]] = relationship(
        back_populates="pull_request", cascade="all, delete-orphan", order_by="ReviewSession.id.desc()"
    )


class PullRequestFile(Base):
    __tablename__ = "pull_request_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    pull_request_id: Mapped[int] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(1000))
    previous_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    status: Mapped[str] = mapped_column(String(20))  # added | modified | removed | renamed
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)
    patch: Mapped[str | None] = mapped_column(Text, nullable=True)  # unified diff hunk text from GitHub

    pull_request: Mapped[PullRequest] = relationship(back_populates="files")


class ReviewSession(TimestampMixin, Base):
    __tablename__ = "review_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    pull_request_id: Mapped[int] = mapped_column(ForeignKey("pull_requests.id", ondelete="CASCADE"), index=True)
    head_sha: Mapped[str] = mapped_column(String(64))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|succeeded|failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzers: Mapped[list] = mapped_column(JSON, default=list)  # which analyzers actually ran
    verdict: Mapped[ReviewVerdict | None] = mapped_column(Enum(ReviewVerdict, native_enum=False, length=20), nullable=True)
    verdict_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verdict_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verdict_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    pull_request: Mapped[PullRequest] = relationship(back_populates="reviews")
    findings: Mapped[list["ReviewFinding"]] = relationship(
        back_populates="review", cascade="all, delete-orphan", order_by="ReviewFinding.id"
    )
    comments: Mapped[list["ReviewComment"]] = relationship(
        back_populates="review", cascade="all, delete-orphan", order_by="ReviewComment.id"
    )


class ReviewFinding(Base):
    __tablename__ = "review_findings"
    __table_args__ = (UniqueConstraint("review_id", "fingerprint", name="uq_finding_review_fingerprint"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("review_sessions.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    fingerprint: Mapped[str] = mapped_column(String(64))  # dedupe key: rule + file + normalized code
    source: Mapped[FindingSource] = mapped_column(Enum(FindingSource, native_enum=False, length=20))
    rule_id: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[FindingCategory] = mapped_column(Enum(FindingCategory, native_enum=False, length=20), index=True)
    severity: Mapped[Severity] = mapped_column(Enum(Severity, native_enum=False, length=20), index=True)
    file_path: Mapped[str] = mapped_column(String(1000))
    line_start: Mapped[int] = mapped_column(Integer)
    line_end: Mapped[int] = mapped_column(Integer)
    explanation: Mapped[str] = mapped_column(Text)
    impact: Mapped[str] = mapped_column(Text)
    reproduction: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggestion: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)  # required for AI findings
    status: Mapped[FindingStatus] = mapped_column(Enum(FindingStatus, native_enum=False, length=20), default=FindingStatus.open, index=True)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    review: Mapped[ReviewSession] = relationship(back_populates="findings")


class ReviewComment(Base):
    __tablename__ = "review_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("review_sessions.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    file_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finding_id: Mapped[int | None] = mapped_column(ForeignKey("review_findings.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text)

    review: Mapped[ReviewSession] = relationship(back_populates="comments")
