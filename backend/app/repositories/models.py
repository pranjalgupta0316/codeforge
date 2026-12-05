"""Connected repositories and their analysis snapshots."""

import enum
from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.common.db import Base, TimestampMixin, utcnow


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class Repository(TimestampMixin, Base):
    __tablename__ = "repositories"
    __table_args__ = (UniqueConstraint("organization_id", "full_name", name="uq_repo_org_full_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    connected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    github_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200))  # owner/name
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_branch: Mapped[str] = mapped_column(String(200), default="main")
    is_private: Mapped[bool] = mapped_column(default=False)
    primary_language: Mapped[str | None] = mapped_column(String(60), nullable=True)
    stars: Mapped[int] = mapped_column(Integer, default=0)
    html_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # GitHub webhook: the signing secret is derived from the server key and this nonce,
    # so it is never stored. NULL means webhooks are off; rotating replaces the nonce.
    webhook_nonce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    webhook_last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    webhook_last_event: Mapped[str | None] = mapped_column(String(200), nullable=True)

    snapshots: Mapped[list["RepositorySnapshot"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan", order_by="RepositorySnapshot.id.desc()"
    )


class RepositorySnapshot(TimestampMixin, Base):
    """The result of statically analyzing a repository at one commit."""

    __tablename__ = "repository_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    ref: Mapped[str] = mapped_column(String(200))
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus, native_enum=False, length=20), default=JobStatus.queued)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Aggregates: languages, frameworks, entry points, stats, concerns, architecture summary, tree.
    summary: Mapped[dict] = mapped_column(JSON, default=dict)

    repository: Mapped[Repository] = relationship(back_populates="snapshots")
    files: Mapped[list["SourceFile"]] = relationship(back_populates="snapshot", cascade="all, delete-orphan")


class SourceFile(Base):
    __tablename__ = "source_files"
    __table_args__ = (UniqueConstraint("snapshot_id", "path", name="uq_source_file_snapshot_path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(1000))
    language: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    line_count: Mapped[int] = mapped_column(Integer, default=0)
    is_test: Mapped[bool] = mapped_column(default=False)
    # Module-level docstring / header comment (truncated), used for generated documentation.
    doc: Mapped[str | None] = mapped_column(Text, nullable=True)
    imports: Mapped[list] = mapped_column(JSON, default=list)  # raw import specifiers
    internal_deps: Mapped[list] = mapped_column(JSON, default=list)  # resolved repo paths

    snapshot: Mapped[RepositorySnapshot] = relationship(back_populates="files")
    symbols: Mapped[list["CodeSymbol"]] = relationship(back_populates="file", cascade="all, delete-orphan")


class CodeSymbol(Base):
    __tablename__ = "code_symbols"

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("source_files.id", ondelete="CASCADE"), index=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(300), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # class | function | method
    parent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    line_start: Mapped[int] = mapped_column(Integer)
    line_end: Mapped[int] = mapped_column(Integer)
    signature: Mapped[str | None] = mapped_column(String(500), nullable=True)
    doc: Mapped[str | None] = mapped_column(Text, nullable=True)
    complexity: Mapped[int] = mapped_column(Integer, default=1)

    file: Mapped[SourceFile] = relationship(back_populates="symbols")


class RepositoryToken(Base):
    """Upload-only credential for CI: can add test runs to one repository and nothing else.

    Only a SHA-256 hash is stored; the token is shown once at creation.
    """

    __tablename__ = "repository_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(16))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeploymentStatus(str, enum.Enum):
    success = "success"
    failure = "failure"


class Deployment(Base):
    """A deployment reported by CI. ``failure`` means it caused an incident, rollback or hotfix (DORA)."""

    __tablename__ = "deployments"

    id: Mapped[int] = mapped_column(primary_key=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    environment: Mapped[str] = mapped_column(String(60), default="production")
    status: Mapped[DeploymentStatus] = mapped_column(Enum(DeploymentStatus, native_enum=False, length=20))
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    deployed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    reported_with: Mapped[str] = mapped_column(String(120))
    reported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
